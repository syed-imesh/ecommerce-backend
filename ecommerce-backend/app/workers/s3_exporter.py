"""s3-exporter worker process (separate container; the API never talks to S3).

Loop:
  1. every ACTIVITY_EXPORT_INTERVAL_SECONDS: batch records created through individual API calls
     into an api_activity export batch (local files + manifest rows);
  2. every S3_POLL_SECONDS: upload due manifest rows (or log them, in dry-run mode).

Usage:  python -m app.workers.s3_exporter            (normally started by docker compose --profile s3)
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import time
from pathlib import Path

from app.core.config import Settings, get_settings
from app.core.logging import request_id_ctx, setup_logging
from app.database.session import SessionLocal
from app.services.exports import run_activity_export
from app.workers.s3_uploader import S3Uploader

logger = logging.getLogger("app.workers.s3_exporter")
HEARTBEAT_FILE = Path("/tmp/s3_exporter.heartbeat")


def build_s3_client(settings: Settings):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        region_name=settings.s3_region,
        config=Config(retries={"mode": "standard", "max_attempts": 3}, connect_timeout=10, read_timeout=60),
    )


def check_identity(settings: Settings) -> str:
    """Log which IAM principal is uploading; refuse principals on the optional deny list."""
    import boto3

    arn = boto3.client("sts", region_name=settings.s3_region).get_caller_identity()["Arn"]
    denied = {a.strip() for a in settings.s3_denied_principal_arns.split(",") if a.strip()}
    if arn in denied:
        raise SystemExit(f"refusing to upload as denied IAM principal {arn}; remove it from S3_DENIED_PRINCIPAL_ARNS or use other credentials")
    return arn


def main() -> int:
    settings = get_settings()
    setup_logging(settings.log_level)
    request_id_ctx.set("s3-exporter")
    if not settings.s3_export_enabled:
        logger.error("S3_EXPORT_ENABLED is false; the s3-exporter has nothing to do. Exiting.")
        return 2

    s3_client = None
    if settings.s3_dry_run:
        logger.warning("DRY RUN: no AWS calls will be made; pending files are only logged")
    else:
        arn = check_identity(settings)
        logger.info("uploading as IAM principal", extra={"principal_arn": arn, "bucket": settings.s3_bucket})
        s3_client = build_s3_client(settings)

    uploader = S3Uploader(settings, s3_client, SessionLocal)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    logger.info(
        "s3-exporter started",
        extra={"bucket": settings.s3_bucket, "region": settings.s3_region, "dry_run": settings.s3_dry_run,
               "activity_interval_seconds": settings.activity_export_interval_seconds,
               "poll_seconds": settings.s3_poll_seconds},
    )
    next_activity = time.monotonic()  # run an activity export straight away
    while not stop.is_set():
        try:
            if time.monotonic() >= next_activity:
                with SessionLocal() as db:
                    run_activity_export(db)
                next_activity = time.monotonic() + settings.activity_export_interval_seconds
            uploader.run_once()
            HEARTBEAT_FILE.write_text(str(time.time()))
        except Exception:
            logger.exception("s3-exporter cycle failed; will retry next cycle")
        stop.wait(settings.s3_poll_seconds)
    logger.info("s3-exporter stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
