"""S3 landing-zone object keys for exported files.

Verified against the Databricks pipeline (lakehouse_auto_pipeline.py) and source registry:
  * every Auto Loader flow reads a prefix ROOT with a file-NAME glob (pathGlobFilter), and the
    file-detection inventory reads each volume root and matches file names with SQL LIKE;
  * so files are placed flat at the root of the existing prefixes, with hyphenated names
    (``_`` is a LIKE wildcard) and a distinct ``ecom-backend-`` prefix that no existing
    pattern matches (``server-metrics*``, ``http-access-*``, ``ecommerce-orders-*``, ``broken-*``).

    structured/ecom-backend-customers-<YYYYMMDDTHHMMSSZ>-<batch_id>.csv
    structured/ecom-backend-products-<ts>-<batch_id>.csv
    structured/ecom-backend-orders-<ts>-<batch_id>.csv
    structured/ecom-backend-order-items-<ts>-<batch_id>.csv
    structured/ecom-backend-payments-<ts>-<batch_id>.csv
    semi_structured/ecom-backend-order-events-<ts>-<batch_id>.jsonl
    semi_structured/ecom-backend-app-logs-<ts>-<batch_id>.log     (existing generic *.log flow)
    unstructured/ecom-backend-invoice-<ts>-<batch_id>-<invoice_no>.txt

The malformed-data prefix (mal/) is never a valid destination.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FILE_PREFIX = "ecom-backend-"


@dataclass(frozen=True)
class LandingSpec:
    s3_prefix: str  # existing landing-zone prefix
    name: str  # dataset part of the object name
    extension: str
    content_type: str
    upload_order: int  # lower uploads first within a batch (tables before events/logs/documents)


LANDING: dict[str, LandingSpec] = {
    "customers": LandingSpec("structured", "customers", "csv", "text/csv; charset=utf-8", 1),
    "products": LandingSpec("structured", "products", "csv", "text/csv; charset=utf-8", 1),
    "orders": LandingSpec("structured", "orders", "csv", "text/csv; charset=utf-8", 1),
    "order_items": LandingSpec("structured", "order-items", "csv", "text/csv; charset=utf-8", 1),
    "payments": LandingSpec("structured", "payments", "csv", "text/csv; charset=utf-8", 1),
    "order_events": LandingSpec("semi_structured", "order-events", "jsonl", "application/x-ndjson; charset=utf-8", 2),
    "application_logs": LandingSpec("semi_structured", "app-logs", "log", "text/plain; charset=utf-8", 2),
    "invoices": LandingSpec("unstructured", "invoice", "txt", "text/plain; charset=utf-8", 3),
}

# Databricks-side patterns (pathGlobFilter / source_registry.filename_pattern) for each dataset.
REGISTRY_PATTERNS: dict[str, str] = {
    dataset: f"{FILE_PREFIX}{spec.name}-*.{spec.extension}" for dataset, spec in LANDING.items()
}

_KEY_RE = re.compile(
    r"^(structured|semi_structured|unstructured)/"
    r"ecom-backend-(customers|products|orders|order-items|payments|order-events|app-logs|invoice)"
    r"-\d{8}T\d{6}Z-[0-9a-f]{12}(-INV-\d{8}-[0-9A-F]{10})?\.(csv|jsonl|log|txt)$"
)


def landing_key(dataset: str, stamp: str, batch_id: str, invoice_number: str | None = None) -> str:
    spec = LANDING[dataset]
    name = f"{FILE_PREFIX}{spec.name}-{stamp}-{batch_id}"
    if dataset == "invoices":
        if not invoice_number:
            raise ValueError("invoice files need an invoice number")
        name += f"-{invoice_number}"
    key = f"{spec.s3_prefix}/{name}.{spec.extension}"
    validate_key(key)
    return key


def validate_key(key: str) -> str:
    """Guard rail used by both the exporter and the uploader: only well-formed backend keys."""
    if not _KEY_RE.match(key):
        raise ValueError(f"not a valid ecom-backend landing-zone key: {key!r}")
    return key
