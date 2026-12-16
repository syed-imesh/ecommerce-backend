"""Unit tests for the local file exporter, landing-zone keys and lakehouse format contracts (no database)."""

import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.core.logging import ContextFilter, JsonFormatter
from app.exporters.landing_zone import LANDING, REGISTRY_PATTERNS, landing_key, validate_key
from app.exporters.local_exporter import LocalFileExporter
from app.exporters.models import BatchExport, InvoiceDocument, InvoiceLine
from tests.lakehouse_contract import (
    EXISTING_FLOWS,
    EXISTING_REGISTRY,
    extract_txt_document,
    glob_match,
    like_match,
    parse_json_log_line,
)

TS = datetime(2026, 11, 9, 10, 15, 30, tzinfo=timezone.utc)
BATCH = "abc123def456"


def _invoice() -> InvoiceDocument:
    return InvoiceDocument(
        invoice_number="INV-20261109-ABCDEF1234", issued_at=TS, order_id="o-1", order_ts=TS, order_status="delivered",
        customer_id="c-1", customer_name="Test Person", city="Pune", country="India", currency="INR",
        subtotal=Decimal("1000.00"), discount=Decimal("100.00"), tax=Decimal("162.00"), tax_rate=Decimal("0.18"),
        total_amount=Decimal("1062.00"), payment_method="upi", payment_status="succeeded",
        transaction_reference="TXN1", payment_ts=TS,
        lines=[InvoiceLine(1, "SKU-1", "Thing, with comma", 2, Decimal("500.00"), Decimal("1000.00"))],
    )


def _batch(batch_id=BATCH) -> BatchExport:
    return BatchExport(
        batch_id=batch_id, started_at=TS,
        customers=[{"customer_id": "c-1", "first_name": "Test", "last_name": "Person, Jr", "batch_id": batch_id}],
        orders=[{"order_id": "o-1", "customer_id": "c-1", "total_amount": Decimal("1062.00"), "batch_id": batch_id}],
        events=[{"event_id": "e-1", "event_type": "order_created", "payload": {"a": 1}}],
        log_lines=['{"message": "x"}'],
        invoices=[_invoice()],
    )


def test_export_layout_names_keys_and_content(tmp_path):
    exporter = LocalFileExporter(tmp_path)
    files = {f.dataset: f for f in exporter.export(_batch())}
    assert {d: f.relative_path for d, f in files.items()} == {
        "customers": "structured/ecommerce/customers/customers_20261109T101530Z_abc123def456.csv",
        "orders": "structured/ecommerce/orders/orders_20261109T101530Z_abc123def456.csv",
        "order_events": "semi_structured/ecommerce/order_events/order_events_20261109T101530Z_abc123def456.jsonl",
        "application_logs": "semi_structured/ecommerce/application_logs/application_20261109T101530Z_abc123def456.log",
        "invoices": "unstructured/ecommerce/invoices/invoice_INV-20261109-ABCDEF1234_20261109T101530Z_abc123def456.txt",
    }
    assert {d: f.s3_key for d, f in files.items()} == {
        "customers": "structured/ecom-backend-customers-20261109T101530Z-abc123def456.csv",
        "orders": "structured/ecom-backend-orders-20261109T101530Z-abc123def456.csv",
        "order_events": "semi_structured/ecom-backend-order-events-20261109T101530Z-abc123def456.jsonl",
        "application_logs": "semi_structured/ecom-backend-app-logs-20261109T101530Z-abc123def456.log",
        "invoices": "unstructured/ecom-backend-invoice-20261109T101530Z-abc123def456-INV-20261109-ABCDEF1234.txt",
    }
    for f in files.values():  # manifest metadata matches the bytes on disk
        data = f.path.read_bytes()
        assert len(data) == f.size_bytes
        import hashlib
        assert hashlib.sha256(data).hexdigest() == f.sha256

    assert (tmp_path / "structured/ecommerce/payments").is_dir()  # full layout even when empty
    customers_csv = files["customers"].path.read_text()
    assert customers_csv.startswith("customer_id,first_name,last_name,email,phone,city,country,registered_at,batch_id\n")
    assert '"Person, Jr"' in customers_csv
    invoice = files["invoices"].path.read_text()
    assert "1,062.00" in invoice and "GST @ 18%" in invoice and "TOTAL" in invoice


def test_export_never_overwrites(tmp_path):
    exporter = LocalFileExporter(tmp_path)
    exporter.export(_batch())
    with pytest.raises(FileExistsError):
        exporter.export(_batch())
    assert exporter.export(_batch("ffffffffffff"))


# ---- landing-zone keys vs the existing Databricks pipeline --------------------------------------
def _sample_keys():
    keys = [landing_key(d, "20261109T101530Z", BATCH) for d in LANDING if d != "invoices"]
    keys.append(landing_key("invoices", "20261109T101530Z", BATCH, "INV-20261109-ABCDEF1234"))
    return keys


def test_keys_are_flat_in_existing_prefixes_and_never_mal():
    for key in _sample_keys():
        prefix, name = key.split("/", 1)
        assert prefix in {"structured", "semi_structured", "unstructured"}
        assert "/" not in name and "_" not in name and name.startswith("ecom-backend-")
    for bad in ["mal/ecom-backend-orders-20261109T101530Z-abc123def456.csv",
                "structured/ecommerce/orders/orders_x.csv",
                "structured/ecom-backend-orders-20261109T101530Z-abc123def456.csv/../x"]:
        with pytest.raises(ValueError):
            validate_key(bad)


def test_keys_do_not_match_existing_flows_except_logs_via_generic_log():
    for key in _sample_keys():
        prefix, name = key.split("/", 1)
        matching = [g for p, g in EXISTING_FLOWS if p == f"{prefix}/" and glob_match(name, g)]
        if name.endswith(".log"):
            assert matching == ["*.log"]  # Option A: existing generic log flow ingests app logs
        else:
            assert matching == [], f"{name} would be ingested by existing flow {matching}"


def test_new_registry_patterns_are_unambiguous_among_themselves():
    for key in _sample_keys():
        prefix, name = key.split("/", 1)
        new_matches = [d for d, pat in REGISTRY_PATTERNS.items()
                       if LANDING[d].s3_prefix == prefix and like_match(name, pat)]
        assert len(new_matches) == 1, (name, new_matches)
        existing = [pat for p, pat in EXISTING_REGISTRY if p == f"{prefix}/" and like_match(name, pat)]
        if name.endswith(".log"):
            assert existing == ["*.log"]
        elif name.endswith(".txt"):
            assert existing == ["*.txt"]  # runbook_text row is generic -> invoices AMBIGUOUS unless narrowed
        else:
            assert existing == []


# ---- formats the lakehouse parsers must understand -----------------------------------------------
def test_invoice_header_is_extracted_by_lakehouse_txt_parser():
    from app.exporters.invoice_renderer import render_invoice

    _, status, _, title, attrs = extract_txt_document(render_invoice(_invoice()).encode("utf-8"))
    assert status == "EXTRACTED" and title == "TAX INVOICE"
    assert attrs["Invoice Number"] == "INV-20261109-ABCDEF1234"
    assert attrs["Order ID"] == "o-1" and attrs["Customer ID"] == "c-1"
    assert attrs["Total Amount"] == "1062.00" and attrs["Currency"] == "INR"
    assert attrs["Invoice Date"] == "2026-11-09T10:15:30Z"
    assert attrs["Payment Status"] == "succeeded"


def test_log_lines_are_parsed_by_lakehouse_generic_log_parser():
    import logging

    record = logging.LogRecord("app.services.payments", logging.WARNING, __file__, 1, "payment failed", None, None)
    record.event_type = "payment_failed"
    record.entity_id = "p-1"
    ContextFilter().filter(record)  # as the real handlers do: sets unset context fields to None
    line = JsonFormatter().format(record)
    fmt, quality, ts, severity, message, attrs = parse_json_log_line(line)
    assert (fmt, quality, severity, message) == ("JSON", "PARSED", "WARN", "payment failed")
    assert ts.endswith("Z")
    assert "null" not in attrs.values(), "unset context fields must be omitted, not written as null"
    assert attrs["event_type"] == "payment_failed"
    json.loads(line)
