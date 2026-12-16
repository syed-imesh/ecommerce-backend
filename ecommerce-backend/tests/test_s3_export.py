"""S3 export: manifest, uploader (mocked S3 via moto), API-activity batches, exclusions, catalogue snapshot."""

import csv
import hashlib

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws
from sqlalchemy import func, select, text, update

from app.core.config import get_settings
from app.core.errors import ConflictError
from app.database.session import SessionLocal
from app.exporters.landing_zone import validate_key
from app.models import Customer, ExportExclusion, ExportFile, Order, OutboxEvent, Payment, SimulationBatch
from app.services.exports import (
    REASON_PRE_S3_API_TEST,
    REASON_PRODUCT_SEED,
    apply_baseline_exclusions,
    baseline_exclusion_candidates,
    pending_activity_counts,
    run_activity_export,
    run_catalog_snapshot,
)
from app.workers.s3_uploader import S3Uploader

BUCKET = "test-landing-zone"


@pytest.fixture
def s3_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "s3_export_enabled", True)
    monkeypatch.setattr(settings, "s3_dry_run", False)
    monkeypatch.setattr(settings, "s3_bucket", BUCKET)
    monkeypatch.setattr(settings, "s3_max_attempts", 3)
    return settings


@pytest.fixture
def s3(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_SESSION_TOKEN": "testing",
                 "AWS_DEFAULT_REGION": "us-east-1"}.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def _uploader(settings, client):
    return S3Uploader(settings, client, SessionLocal)


def _objects(client) -> dict[str, bytes]:
    out = {}
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=BUCKET):
        for obj in page.get("Contents", []):
            out[obj["Key"]] = client.get_object(Bucket=BUCKET, Key=obj["Key"])["Body"].read()
    return out


def _rows(db, **where) -> list[ExportFile]:
    db.expire_all()
    stmt = select(ExportFile)
    for k, v in where.items():
        stmt = stmt.where(getattr(ExportFile, k) == v)
    return list(db.scalars(stmt.order_by(ExportFile.s3_key)))


def _simulate(client, count, seed=1):
    resp = client.post("/api/v1/simulate/orders", json={"count": count, "seed": seed})
    assert resp.status_code == 201, resp.text
    return resp.json()


class FlakyS3:
    """Delegates to a real (mocked) client, failing the first `failures` PutObject calls."""

    def __init__(self, real, failures):
        self.real, self.failures, self.put_calls = real, failures, 0

    def put_object(self, **kw):
        self.put_calls += 1
        if self.failures > 0:
            self.failures -= 1
            raise ClientError({"Error": {"Code": "InternalError", "Message": "boom"},
                               "ResponseMetadata": {"HTTPStatusCode": 500}}, "PutObject")
        return self.real.put_object(**kw)

    def head_object(self, **kw):
        return self.real.head_object(**kw)


# ---- simulation batches -> manifest -> S3 --------------------------------------------------------
def test_simulation_batch_is_uploaded_once_with_landing_zone_keys(client, db, seeded, s3_settings, s3, output_dir):
    result = _simulate(client, 20)
    rows = _rows(db, batch_id=result["batch_id"])
    assert len(rows) == len(result["files"]) and {r.status for r in rows} == {"pending"}

    outcome = _uploader(s3_settings, s3).run_once()
    assert outcome.uploaded == len(rows) and outcome.failed == 0
    objects = _objects(s3)
    assert set(objects) == {r.s3_key for r in rows}
    for row in _rows(db):
        assert row.status == "uploaded" and row.uploaded_at and row.attempts == 1
        assert objects[row.s3_key] == (output_dir / row.local_path).read_bytes()
        validate_key(row.s3_key)
        head = s3.head_object(Bucket=BUCKET, Key=row.s3_key)
        assert head["Metadata"]["export-batch-id"] == result["batch_id"]
    assert not any(k.startswith("mal/") for k in objects)
    assert {k.split("/")[0] for k in objects} == {"structured", "semi_structured", "unstructured"}

    # idempotent: a second cycle uploads nothing
    assert _uploader(s3_settings, s3).run_once().total() == 0
    assert len(_objects(s3)) == len(rows)


def test_batches_exported_while_disabled_are_excluded_not_uploaded(client, db, seeded, s3_settings, s3, monkeypatch):
    monkeypatch.setattr(s3_settings, "s3_export_enabled", False)
    result = _simulate(client, 5)
    rows = _rows(db, batch_id=result["batch_id"])
    assert rows and {r.status for r in rows} == {"excluded"}
    assert _uploader(s3_settings, s3).run_once().total() == 0
    assert _objects(s3) == {}


def test_files_without_manifest_rows_are_never_uploaded(db, s3_settings, s3, output_dir):
    stray = output_dir / "structured/ecommerce/orders/orders_20261001T000000Z_aaaaaaaaaaaa.csv"
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_text("order_id\nold-test-batch\n")  # like the 7 pre-S3 local test batches
    assert _uploader(s3_settings, s3).run_once().total() == 0
    assert _objects(s3) == {}


# ---- idempotency, conflicts and retries -----------------------------------------------------------
def test_crash_after_upload_is_recovered_without_reupload(client, db, seeded, s3_settings, s3, output_dir):
    _simulate(client, 3)
    row = _rows(db)[0]
    data = (output_dir / row.local_path).read_bytes()
    s3.put_object(Bucket=BUCKET, Key=row.s3_key, Body=data, Metadata={"sha256": row.sha256})  # uploaded, not recorded

    outcome = _uploader(s3_settings, s3).run_once()
    assert outcome.already_present == 1 and outcome.failed == 0
    row = _rows(db, s3_key=row.s3_key)[0]
    assert row.status == "uploaded" and "already present" in row.note


def test_different_object_at_key_is_never_overwritten(client, db, seeded, s3_settings, s3):
    _simulate(client, 3)
    row = _rows(db)[0]
    s3.put_object(Bucket=BUCKET, Key=row.s3_key, Body=b"someone else's object")

    _uploader(s3_settings, s3).run_once()
    row = _rows(db, s3_key=row.s3_key)[0]
    assert row.status == "failed" and "not overwritten" in row.last_error
    assert _objects(s3)[row.s3_key] == b"someone else's object"


def test_transient_errors_are_retried_with_backoff(client, db, seeded, s3_settings, s3):
    _simulate(client, 2)
    total = len(_rows(db))
    flaky = FlakyS3(s3, failures=1)
    first = _uploader(s3_settings, flaky).run_once()
    assert first.retry_scheduled == 1 and first.uploaded == total - 1
    retried = [r for r in _rows(db) if r.status == "pending"]
    assert len(retried) == 1 and retried[0].attempts == 1 and retried[0].next_attempt_at is not None
    assert "InternalError" in retried[0].last_error

    # not due yet -> untouched
    assert _uploader(s3_settings, flaky).run_once().total() == 0
    db.execute(update(ExportFile).values(next_attempt_at=None))
    db.commit()
    assert _uploader(s3_settings, flaky).run_once().uploaded == 1
    assert {r.status for r in _rows(db)} == {"uploaded"}


def test_gives_up_after_max_attempts(client, db, seeded, s3_settings, s3):
    _simulate(client, 1)
    flaky = FlakyS3(s3, failures=10**6)
    for _ in range(s3_settings.s3_max_attempts):
        _uploader(s3_settings, flaky).run_once()
        db.execute(update(ExportFile).values(next_attempt_at=None))
        db.commit()
    rows = _rows(db)
    assert {r.status for r in rows} == {"failed"}
    assert all(r.attempts == s3_settings.s3_max_attempts and "giving up" in r.last_error for r in rows)
    assert _objects(s3) == {}


def test_changed_local_file_is_not_uploaded(client, db, seeded, s3_settings, s3, output_dir):
    _simulate(client, 2)
    row = _rows(db)[0]
    with open(output_dir / row.local_path, "a", encoding="utf-8") as fh:
        fh.write("tampered\n")
    _uploader(s3_settings, s3).run_once()
    row = _rows(db, s3_key=row.s3_key)[0]
    assert row.status == "failed" and "changed since export" in row.last_error
    assert row.s3_key not in _objects(s3)


def test_dry_run_makes_no_aws_calls(client, db, seeded, s3_settings, monkeypatch):
    monkeypatch.setattr(s3_settings, "s3_dry_run", True)
    _simulate(client, 2)
    outcome = S3Uploader(s3_settings, None, SessionLocal).run_once()  # no client at all
    assert outcome.dry_run == len(_rows(db)) > 0
    assert {r.status for r in _rows(db)} == {"pending"}


# ---- API activity batches, exclusions, catalogue snapshot -----------------------------------------
def _api_order(client, email):
    cust = client.post("/api/v1/customers", json={"first_name": "Api", "last_name": "User", "email": email,
                                                  "phone": "+919800000000", "city": "Pune"}).json()
    product = client.get("/api/v1/products", params={"limit": 1}).json()["items"][0]
    order = client.post("/api/v1/orders", json={"customer_id": cust["customer_id"],
                                                "items": [{"product_id": product["product_id"], "quantity": 1}]}).json()
    return cust, order


def test_baseline_exclusions_classify_seed_events_and_api_test_records(client, db, seeded):
    cust, order = _api_order(client, "old.test@example.com")
    client.post("/api/v1/payments", json={"order_id": order["order_id"], "outcome": "success"})

    candidates = baseline_exclusion_candidates(db)
    by_reason = {}
    for c in candidates:
        by_reason.setdefault((c["entity_type"], c["reason"]), []).append(c)
    assert len(by_reason[("event", REASON_PRODUCT_SEED)]) == seeded
    assert {c["event_type"] for c in by_reason[("event", REASON_PRE_S3_API_TEST)]} == {
        "customer_created", "order_created", "payment_succeeded", "order_confirmed"}
    assert [c["entity_id"] for c in by_reason[("customer", REASON_PRE_S3_API_TEST)]] == [cust["customer_id"]]
    assert [c["entity_id"] for c in by_reason[("order", REASON_PRE_S3_API_TEST)]] == [order["order_id"]]
    assert len(by_reason[("payment", REASON_PRE_S3_API_TEST)]) == 1

    apply_baseline_exclusions(db, candidates, "test cut-over")
    db.commit()
    assert baseline_exclusion_candidates(db) == []
    pending = pending_activity_counts(db)  # products go out via the catalogue snapshot instead
    assert {k: v for k, v in pending.items() if k != "products"} == {"customers": 0, "orders": 0, "payments": 0,
                                                                    "events": 0}
    # records are preserved, untouched
    assert db.get(Customer, cust["customer_id"]).batch_id is None
    assert db.scalar(select(func.count()).select_from(OutboxEvent).where(OutboxEvent.published_at.is_(None))) == (
        seeded + 4)
    assert db.scalar(select(func.count()).select_from(ExportExclusion)) == len(candidates)


def test_activity_export_batches_new_api_records(client, db, seeded, s3_settings, s3, output_dir):
    # real cut-over order: exclude pre-existing records, then the one-off catalogue snapshot
    apply_baseline_exclusions(db, baseline_exclusion_candidates(db), "cut-over")  # the 35 seed events
    db.commit()
    run_catalog_snapshot(db)

    cust, order = _api_order(client, "new.api@example.com")
    first = run_activity_export(db)
    assert first["customers"] == 1 and first["orders"] == 1 and first["payments"] == 0
    assert first["events"] == 2  # customer_created, order_created
    batch = db.get(SimulationBatch, first["batch_id"])
    assert batch.batch_type == "api_activity" and batch.status == "completed"
    datasets = {r.dataset for r in _rows(db, batch_id=first["batch_id"])}
    assert datasets == {"customers", "orders", "order_items", "order_events"}  # unpaid -> no invoice yet

    # paying later goes into the NEXT activity batch, with its invoice
    client.post("/api/v1/payments", json={"order_id": order["order_id"], "payment_method": "upi", "outcome": "failure"})
    client.post("/api/v1/payments", json={"order_id": order["order_id"], "payment_method": "upi", "outcome": "success"})
    second = run_activity_export(db)
    assert second["customers"] == 0 and second["orders"] == 0 and second["payments"] == 2
    assert second["events"] == 3  # payment_failed, payment_succeeded, order_confirmed
    rows = {r.dataset: r for r in _rows(db, batch_id=second["batch_id"])}
    assert set(rows) == {"payments", "order_events", "invoices"}
    payments_csv = list(csv.DictReader(open(output_dir / rows["payments"].local_path, encoding="utf-8")))
    assert [p["payment_status"] for p in payments_csv] == ["failed", "succeeded"]
    assert {p["order_id"] for p in payments_csv} == {order["order_id"]}

    assert run_activity_export(db) is None  # nothing new
    assert _uploader(s3_settings, s3).run_once().failed == 0
    assert all(r.status == "uploaded" for r in _rows(db))


def test_activity_export_failure_rolls_back_assignment(client, db, seeded, monkeypatch, s3_settings):
    apply_baseline_exclusions(db, baseline_exclusion_candidates(db), "cut-over")
    db.commit()
    run_catalog_snapshot(db)
    cust, _ = _api_order(client, "rollback@example.com")

    from app.exporters import local_exporter

    def boom(self, batch):
        raise OSError("disk full")
    monkeypatch.setattr(local_exporter.LocalFileExporter, "export", boom)
    with pytest.raises(OSError):
        run_activity_export(db)
    db.expire_all()
    assert db.get(Customer, cust["customer_id"]).batch_id is None  # will be retried next run
    assert db.scalar(select(func.count()).select_from(SimulationBatch)
                     .where(SimulationBatch.batch_type == "api_activity")) == 0


def test_catalog_snapshot_exports_all_products_once(client, db, seeded, s3_settings, output_dir):
    _simulate(client, 3)  # products already marked exported by this batch
    snap = run_catalog_snapshot(db)
    assert snap["products"] == seeded
    rows = _rows(db, batch_id=snap["batch_id"])
    assert [r.dataset for r in rows] == ["products"] and rows[0].status == "pending"
    assert rows[0].s3_key.startswith("structured/ecom-backend-products-")
    products_csv = list(csv.DictReader(open(output_dir / rows[0].local_path, encoding="utf-8")))
    assert len(products_csv) == seeded and {p["batch_id"] for p in products_csv} == {snap["batch_id"]}
    with pytest.raises(ConflictError):
        run_catalog_snapshot(db)


def test_simulation_never_reuses_excluded_customers(client, db, seeded):
    cust, _ = _api_order(client, "excluded.customer@example.com")
    apply_baseline_exclusions(db, baseline_exclusion_candidates(db), "cut-over")
    db.commit()
    _simulate(client, 60, seed=5)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Order).where(
        Order.customer_id == cust["customer_id"], Order.batch_id.is_not(None))) == 0


def test_payments_batch_id_follows_simulation_batch(client, db, seeded):
    result = _simulate(client, 10)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Payment).where(Payment.batch_id == result["batch_id"])) == (
        result["summary"]["payments_created"])
    assert db.execute(text("SELECT count(*) FROM payments p JOIN orders o USING (order_id) "
                           "WHERE p.batch_id IS DISTINCT FROM o.batch_id")).scalar() == 0
    assert db.scalar(select(func.count()).select_from(Order).where(Order.batch_id.is_(None))) == 0


def test_default_configuration_accepts_the_existing_iam_user(monkeypatch, s3):
    """Uploads run as the existing user `syed`: nothing in the shipped defaults may deny it."""
    from pathlib import Path

    from app.core.config import Settings
    from app.workers import s3_exporter

    syed = "arn:aws:iam::015896286334:user/syed"
    assert Settings().s3_denied_principal_arns == ""
    root = Path(__file__).resolve().parents[1]
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "S3_DENIED_PRINCIPAL_ARNS: ${S3_DENIED_PRINCIPAL_ARNS:-}" in compose
    assert syed not in compose and syed not in (root / ".env.example").read_text(encoding="utf-8")

    class _Sts:  # stand-in for STS returning the real user's identity
        def get_caller_identity(self):
            return {"Arn": syed}

    monkeypatch.setattr("boto3.client", lambda service, **kw: _Sts())
    settings = Settings()
    assert s3_exporter.check_identity(settings) == syed


def test_worker_refuses_denied_principal(monkeypatch, s3):
    from app.workers.s3_exporter import check_identity

    settings = get_settings()
    arn = boto3.client("sts", region_name="us-east-1").get_caller_identity()["Arn"]
    monkeypatch.setattr(settings, "s3_denied_principal_arns", f"arn:aws:iam::1:user/other, {arn}")
    with pytest.raises(SystemExit):
        check_identity(settings)
    monkeypatch.setattr(settings, "s3_denied_principal_arns", "arn:aws:iam::1:user/other")
    assert check_identity(settings) == arn
