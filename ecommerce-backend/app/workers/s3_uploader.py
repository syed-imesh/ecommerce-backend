"""Uploads manifest rows (export_files) to the S3 landing zone.

Guarantees:
  * only rows in the manifest are uploaded (files written before the manifest existed never are);
  * only well-formed ``ecom-backend-`` keys under structured/, semi_structured/, unstructured/;
  * never overwrites: PutObject with ``If-None-Match: *``. If the key already exists (e.g. the
    worker crashed after uploading but before recording success) the object's SHA-256 is compared:
    same content -> recorded as uploaded; different content -> failed, nothing overwritten;
  * the local file must still match the SHA-256 recorded when it was written;
  * transient errors are retried with exponential backoff up to ``s3_max_attempts``.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.utils import utcnow
from app.exporters.landing_zone import LANDING, validate_key
from app.models import ExportFile, ExportStatus

logger = logging.getLogger(__name__)

_CONFLICT_CODES = {"PreconditionFailed", "412"}


@dataclass
class UploadOutcome:
    uploaded: int = 0
    already_present: int = 0
    retry_scheduled: int = 0
    failed: int = 0
    dry_run: int = 0

    def total(self) -> int:
        return self.uploaded + self.already_present + self.retry_scheduled + self.failed + self.dry_run


class _PermanentError(Exception):
    """An error that retrying cannot fix (conflicting object, local file changed or missing)."""


class S3Uploader:
    def __init__(self, settings: Settings, s3_client: Any | None, session_factory: Callable[[], Session]) -> None:
        self.settings = settings
        self.s3 = s3_client
        self.session_factory = session_factory
        self.base_dir = Path(settings.generated_data_dir)
        self._dry_run_logged: set[str] = set()

    # ---- public --------------------------------------------------------------------------------
    def run_once(self) -> UploadOutcome:
        """Process due pending rows, one transaction per file, structured -> semi -> unstructured."""
        outcome = UploadOutcome()
        if self.settings.s3_dry_run:
            return self._dry_run(outcome)
        for _ in range(self.settings.s3_upload_limit_per_cycle):
            with self.session_factory() as db:
                row = self._claim_next(db)
                if row is None:
                    break
                self._process(db, row, outcome)
                db.commit()
        if outcome.total():
            logger.info("upload cycle finished", extra=outcome.__dict__)
        return outcome

    # ---- internals -----------------------------------------------------------------------------
    def _due_pending(self):
        return select(ExportFile).where(
            ExportFile.status == ExportStatus.PENDING.value,
            or_(ExportFile.next_attempt_at.is_(None), ExportFile.next_attempt_at <= utcnow()),
        ).order_by(ExportFile.upload_order, ExportFile.created_at, ExportFile.s3_key)

    def _claim_next(self, db: Session) -> ExportFile | None:
        return db.scalars(self._due_pending().limit(1).with_for_update(skip_locked=True)).first()

    def _dry_run(self, outcome: UploadOutcome) -> UploadOutcome:
        with self.session_factory() as db:
            rows = db.scalars(self._due_pending().limit(self.settings.s3_upload_limit_per_cycle)).all()
            for row in rows:
                outcome.dry_run += 1
                if row.s3_key not in self._dry_run_logged:
                    self._dry_run_logged.add(row.s3_key)
                    logger.info(
                        "dry run: would upload",
                        extra={"s3_uri": f"s3://{self.settings.s3_bucket}/{row.s3_key}", "local_path": row.local_path,
                               "size_bytes": row.size_bytes, "export_batch_id": row.batch_id},
                    )
        return outcome

    def _process(self, db: Session, row: ExportFile, outcome: UploadOutcome) -> None:
        row.attempts += 1
        try:
            data = self._read_verified(row)
            already = self._put(row, data)
        except _PermanentError as exc:
            self._fail(row, str(exc), outcome)
            return
        except (ClientError, BotoCoreError, OSError) as exc:
            self._retry_or_fail(row, exc, outcome)
            return
        row.status = ExportStatus.UPLOADED.value
        row.uploaded_at = utcnow()
        row.last_error = None
        row.next_attempt_at = None
        if already:
            row.note = "object already present with identical SHA-256; not re-uploaded"
            outcome.already_present += 1
        else:
            outcome.uploaded += 1
        logger.info(
            "file uploaded" if not already else "file already present in S3",
            extra={"s3_uri": f"s3://{self.settings.s3_bucket}/{row.s3_key}", "export_batch_id": row.batch_id,
                   "dataset": row.dataset, "size_bytes": row.size_bytes, "attempt": row.attempts},
        )

    def _read_verified(self, row: ExportFile) -> bytes:
        validate_key(row.s3_key)
        path = (self.base_dir / row.local_path).resolve()
        if self.base_dir.resolve() not in path.parents:
            raise _PermanentError(f"local path escapes the generated-data directory: {row.local_path}")
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise _PermanentError(f"local file is missing: {row.local_path}") from None
        digest = hashlib.sha256(data).hexdigest()
        if len(data) != row.size_bytes or digest != row.sha256:
            raise _PermanentError(f"local file changed since export (sha256 {digest} != {row.sha256})")
        return data

    def _put(self, row: ExportFile, data: bytes) -> bool:
        """Upload; returns True when an identical object was already there."""
        checksum = base64.b64encode(bytes.fromhex(row.sha256)).decode()
        try:
            resp = self.s3.put_object(
                Bucket=self.settings.s3_bucket,
                Key=row.s3_key,
                Body=data,
                ContentType=LANDING[row.dataset].content_type,
                ChecksumSHA256=checksum,
                IfNoneMatch="*",
                Metadata={"export-batch-id": row.batch_id, "dataset": row.dataset, "sha256": row.sha256},
            )
            row.etag = (resp.get("ETag") or "").strip('"') or None
            return False
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code not in _CONFLICT_CODES and status != 412:
                raise
        # The key exists: idempotent success if it holds exactly our bytes, otherwise never overwrite.
        head = self.s3.head_object(Bucket=self.settings.s3_bucket, Key=row.s3_key, ChecksumMode="ENABLED")
        if head.get("Metadata", {}).get("sha256") == row.sha256 or head.get("ChecksumSHA256") == checksum:
            row.etag = (head.get("ETag") or "").strip('"') or None
            return True
        raise _PermanentError("a different object already exists at this key; it was not overwritten")

    def _retry_or_fail(self, row: ExportFile, exc: Exception, outcome: UploadOutcome) -> None:
        message = f"{type(exc).__name__}: {exc}"[:2000]
        if row.attempts >= self.settings.s3_max_attempts:
            self._fail(row, f"giving up after {row.attempts} attempts; last error: {message}", outcome)
            return
        delay = min(self.settings.s3_retry_base_seconds * (2 ** (row.attempts - 1)), self.settings.s3_retry_max_seconds)
        row.next_attempt_at = utcnow() + timedelta(seconds=delay)
        row.last_error = message
        outcome.retry_scheduled += 1
        logger.warning(
            "upload failed; retry scheduled",
            extra={"s3_key": row.s3_key, "attempt": row.attempts, "retry_in_seconds": delay, "error": message[:300]},
        )

    def _fail(self, row: ExportFile, message: str, outcome: UploadOutcome) -> None:
        row.status = ExportStatus.FAILED.value
        row.last_error = message[:2000]
        row.next_attempt_at = None
        outcome.failed += 1
        logger.error("upload failed permanently", extra={"s3_key": row.s3_key, "attempt": row.attempts,
                                                         "error": message[:300]})
