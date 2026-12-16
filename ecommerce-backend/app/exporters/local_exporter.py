"""Writes one simulation batch to the local landing-zone directory layout.

    <base>/structured/ecommerce/{customers,products,orders,order_items,payments}/*.csv
    <base>/semi_structured/ecommerce/order_events/*.jsonl
    <base>/semi_structured/ecommerce/application_logs/*.log
    <base>/unstructured/ecommerce/invoices/*.txt

File names embed the batch start time (UTC) and the batch id, e.g.
``orders_20261109T101530Z_3f9a1c2b4d5e.csv``. Existing files are never overwritten.
This module has no database or API dependencies.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app.exporters.invoice_renderer import render_invoice
from app.exporters.landing_zone import landing_key
from app.exporters.models import BatchExport, ExportedFile

logger = logging.getLogger(__name__)

WRITE_WORKERS = 16

DATASET_DIRS: dict[str, tuple[str, ...]] = {
    "customers": ("structured", "ecommerce", "customers"),
    "products": ("structured", "ecommerce", "products"),
    "orders": ("structured", "ecommerce", "orders"),
    "order_items": ("structured", "ecommerce", "order_items"),
    "payments": ("structured", "ecommerce", "payments"),
    "order_events": ("semi_structured", "ecommerce", "order_events"),
    "application_logs": ("semi_structured", "ecommerce", "application_logs"),
    "invoices": ("unstructured", "ecommerce", "invoices"),
}

CSV_COLUMNS: dict[str, list[str]] = {
    "customers": [
        "customer_id", "first_name", "last_name", "email", "phone", "city", "country", "registered_at", "batch_id",
    ],
    "products": [
        "product_id", "sku", "name", "category", "description", "price", "currency", "stock_quantity",
        "created_at", "batch_id",
    ],
    "orders": [
        "order_id", "customer_id", "order_ts", "status", "subtotal", "discount", "tax", "total_amount",
        "currency", "correlation_id", "batch_id",
    ],
    "order_items": [
        "order_item_id", "order_id", "line_number", "product_id", "quantity", "unit_price", "item_total", "batch_id",
    ],
    "payments": [
        "payment_id", "order_id", "payment_method", "payment_status", "amount", "currency",
        "transaction_reference", "failure_reason", "payment_ts", "batch_id",
    ],
}


class LocalFileExporter:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)

    def ensure_layout(self) -> None:
        for parts in DATASET_DIRS.values():
            self.base_dir.joinpath(*parts).mkdir(parents=True, exist_ok=True)

    def export(self, batch: BatchExport) -> list[ExportedFile]:
        """Write all files for the batch. On any failure, files already written are removed."""
        self.ensure_layout()
        stamp = f"{batch.started_at:%Y%m%dT%H%M%SZ}"
        suffix = f"{stamp}_{batch.batch_id}"

        # Render everything in memory first, then write: (dataset, local filename, s3 key, content)
        jobs: list[tuple[str, str, str, str]] = []
        for dataset in CSV_COLUMNS:
            rows = getattr(batch, dataset)
            if rows:
                jobs.append((dataset, f"{dataset}_{suffix}.csv", landing_key(dataset, stamp, batch.batch_id),
                             _csv_text(dataset, rows)))
        if batch.events:
            content = "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in batch.events)
            jobs.append(("order_events", f"order_events_{suffix}.jsonl",
                         landing_key("order_events", stamp, batch.batch_id), content))
        if batch.log_lines:
            jobs.append(("application_logs", f"application_{suffix}.log",
                         landing_key("application_logs", stamp, batch.batch_id), "\n".join(batch.log_lines) + "\n"))
        for invoice in batch.invoices:
            jobs.append(("invoices", f"invoice_{invoice.invoice_number}_{suffix}.txt",
                         landing_key("invoices", stamp, batch.batch_id, invoice.invoice_number),
                         render_invoice(invoice)))

        for dataset, filename, _, _ in jobs:
            target = self._target(dataset, filename)
            if target.exists():
                raise FileExistsError(f"Refusing to overwrite existing export file: {target}")

        # File creation is latency-bound (notably on Docker Desktop bind mounts), so write in parallel.
        written: list[ExportedFile] = []
        errors: list[BaseException] = []
        with ThreadPoolExecutor(max_workers=WRITE_WORKERS) as pool:
            futures = [pool.submit(self._write_job, *job) for job in jobs]
            for future in futures:
                try:
                    written.append(future.result())
                except BaseException as exc:  # collect, clean up below
                    errors.append(exc)
        if errors:
            for exported in written:
                exported.path.unlink(missing_ok=True)
            raise errors[0]
        logger.info("batch files written", extra={"files_written": len(written), "output_dir": str(self.base_dir)})
        return written

    def _write_job(self, dataset: str, filename: str, s3_key: str, content: str) -> ExportedFile:
        data = content.encode("utf-8")
        path = self._write(dataset, filename, content)
        return ExportedFile(
            dataset=dataset,
            path=path,
            relative_path=self.relative(path),
            s3_key=s3_key,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
        )

    def relative(self, path: Path) -> str:
        return path.relative_to(self.base_dir).as_posix()

    # ---- internals ---------------------------------------------------------------------
    def _target(self, dataset: str, filename: str) -> Path:
        return self.base_dir.joinpath(*DATASET_DIRS[dataset], filename)

    def _write(self, dataset: str, filename: str, content: str) -> Path:
        # Mode "x" = O_CREAT|O_EXCL: atomically refuses to overwrite an existing file. A single
        # create is ~3x cheaper than temp-file + rename on Docker Desktop bind mounts.
        target = self._target(dataset, filename)
        try:
            with open(target, "x", encoding="utf-8", newline="") as fh:  # same bytes as hashed
                fh.write(content)
        except FileExistsError:
            raise FileExistsError(f"Refusing to overwrite existing export file: {target}") from None
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return target


def _csv_text(dataset: str, rows: Iterable[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS[dataset], extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
    return buf.getvalue()
