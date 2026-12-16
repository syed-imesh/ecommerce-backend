"""Plain data containers handed to the exporters (no ORM objects cross this boundary)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class InvoiceLine:
    line_number: int
    sku: str
    product_name: str
    quantity: int
    unit_price: Decimal
    item_total: Decimal


@dataclass(frozen=True)
class InvoiceDocument:
    invoice_number: str
    issued_at: datetime
    order_id: str
    order_ts: datetime
    order_status: str
    customer_id: str
    customer_name: str
    city: str
    country: str
    currency: str
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    tax_rate: Decimal
    total_amount: Decimal
    payment_method: str
    payment_status: str
    transaction_reference: str
    payment_ts: datetime
    lines: list[InvoiceLine]


@dataclass
class BatchExport:
    batch_id: str
    started_at: datetime
    customers: list[dict[str, Any]] = field(default_factory=list)
    products: list[dict[str, Any]] = field(default_factory=list)
    orders: list[dict[str, Any]] = field(default_factory=list)
    order_items: list[dict[str, Any]] = field(default_factory=list)
    payments: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    log_lines: list[str] = field(default_factory=list)
    invoices: list[InvoiceDocument] = field(default_factory=list)


@dataclass(frozen=True)
class ExportedFile:
    """A file written by the exporter, with what the S3 manifest needs to know about it."""

    dataset: str
    path: Path
    relative_path: str  # relative to the generated-data directory, POSIX separators
    s3_key: str
    size_bytes: int
    sha256: str
