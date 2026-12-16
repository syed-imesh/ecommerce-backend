"""End-to-end flow:
seed products -> simulate (customers, orders, payments, events) -> export files -> verify DB and file contents.
"""

import csv
import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select, text

from app.models import Customer, Order, OrderItem, OutboxEvent, Payment, Product, SimulationBatch

DIRS = {
    "customers": "structured/ecommerce/customers",
    "products": "structured/ecommerce/products",
    "orders": "structured/ecommerce/orders",
    "order_items": "structured/ecommerce/order_items",
    "payments": "structured/ecommerce/payments",
    "events": "semi_structured/ecommerce/order_events",
    "logs": "semi_structured/ecommerce/application_logs",
    "invoices": "unstructured/ecommerce/invoices",
}
REQUIRED_EVENT_KEYS = {"event_id", "event_type", "entity_id", "event_timestamp", "payload", "schema_version",
                       "correlation_id", "batch_id"}


def _simulate(client, count, seed=None):
    body = {"count": count}
    if seed is not None:
        body["seed"] = seed
    resp = client.post("/api/v1/simulate/orders", json=body, headers={"X-Request-ID": f"test-sim-{count}-{seed}"})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _files(output_dir: Path, key: str, batch_id: str) -> list[Path]:
    return sorted(p for p in (output_dir / DIRS[key]).iterdir() if batch_id in p.name)


def _csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_full_flow_database_and_files(client, db, seeded, output_dir):
    result = _simulate(client, 120, seed=42)
    batch_id, summary = result["batch_id"], result["summary"]

    # ---- summary matches the request and the database ----
    assert result["status"] == "completed"
    assert summary["orders_created"] == 120
    assert summary["customers_created"] > 0
    assert summary["distinct_customers_ordering"] < 120, "expected repeat customers"
    assert summary["payments_created"] >= 117
    assert summary["events_generated"] > 0
    assert db.scalar(select(func.count()).select_from(Order).where(Order.batch_id == batch_id)) == 120
    assert db.scalar(select(func.count()).select_from(Customer).where(Customer.batch_id == batch_id)) == summary[
        "customers_created"]

    # variety of outcomes
    assert summary["payments_by_status"].get("succeeded", 0) > 0
    assert summary["payments_by_status"].get("failed", 0) > 0
    assert summary["orders_by_status"].get("delivered", 0) > 0
    assert summary["orders_by_status"].get("cancelled", 0) > 0
    for event_type in ["customer_created", "order_created", "order_confirmed", "payment_succeeded",
                       "payment_failed", "order_shipped", "order_delivered", "order_cancelled"]:
        assert summary["events_by_type"].get(event_type, 0) > 0, event_type

    # ---- relational integrity ----
    orphan_checks = {
        "orders without customer": "SELECT count(*) FROM orders o LEFT JOIN customers c USING (customer_id) "
                                   "WHERE c.customer_id IS NULL",
        "items without order/product": "SELECT count(*) FROM order_items i LEFT JOIN orders o USING (order_id) "
                                       "LEFT JOIN products p USING (product_id) "
                                       "WHERE o.order_id IS NULL OR p.product_id IS NULL",
        "payments without order": "SELECT count(*) FROM payments p LEFT JOIN orders o USING (order_id) "
                                  "WHERE o.order_id IS NULL",
        "orders without items": "SELECT count(*) FROM orders o WHERE NOT EXISTS "
                                "(SELECT 1 FROM order_items i WHERE i.order_id = o.order_id)",
        "subtotal mismatch": "SELECT count(*) FROM orders o WHERE o.subtotal <> "
                             "(SELECT sum(item_total) FROM order_items i WHERE i.order_id = o.order_id)",
        "order placed before registration": "SELECT count(*) FROM orders o JOIN customers c USING (customer_id) "
                                            "WHERE o.order_ts < c.registered_at",
        "confirmed+ order without successful payment": "SELECT count(*) FROM orders o WHERE o.status IN "
            "('confirmed','shipped','delivered') AND NOT EXISTS (SELECT 1 FROM payments p "
            "WHERE p.order_id = o.order_id AND p.payment_status = 'succeeded')",
        "payment amount differs from order total": "SELECT count(*) FROM payments p JOIN orders o USING (order_id) "
                                                   "WHERE p.amount <> o.total_amount",
        "more than one successful payment": "SELECT count(*) FROM (SELECT order_id FROM payments WHERE "
            "payment_status IN ('succeeded','refunded') GROUP BY order_id HAVING count(*) > 1) x",
        "negative stock": "SELECT count(*) FROM products WHERE stock_quantity < 0",
    }
    for name, sql in orphan_checks.items():
        assert db.execute(text(sql)).scalar() == 0, name

    item_counts = db.execute(
        select(func.count(OrderItem.order_item_id)).join(Order).where(Order.batch_id == batch_id)
        .group_by(OrderItem.order_id)
    ).scalars().all()
    assert min(item_counts) >= 1 and max(item_counts) <= 5
    assert len(set(item_counts)) > 1

    # every event of the batch has the required envelope
    events = list(db.scalars(select(OutboxEvent).where(OutboxEvent.batch_id == batch_id)))
    assert all(e.published_at is not None for e in events)
    assert all(e.correlation_id and e.schema_version == "1.0" and e.event_ts.tzinfo for e in events)

    # ---- files ----
    files = {k: _files(output_dir, k, batch_id) for k in DIRS}
    for key in ("customers", "products", "orders", "order_items", "payments", "events", "logs"):
        assert len(files[key]) == 1, f"expected one {key} file, got {files[key]}"
    for f in result["files"]:
        assert (output_dir / f).is_file()

    orders_csv = _csv(files["orders"][0])
    assert len(orders_csv) == 120
    assert {r["batch_id"] for r in orders_csv} == {batch_id}
    db_order_ids = {str(o) for o in db.scalars(select(Order.order_id).where(Order.batch_id == batch_id))}
    assert {r["order_id"] for r in orders_csv} == db_order_ids
    for row in orders_csv:
        assert Decimal(row["total_amount"]) == (Decimal(row["subtotal"]) - Decimal(row["discount"])
                                                + Decimal(row["tax"]))
        assert row["order_ts"].endswith("Z")

    assert len(_csv(files["customers"][0])) == summary["customers_created"]
    assert len(_csv(files["order_items"][0])) == summary["order_items_created"]
    assert len(_csv(files["payments"][0])) == summary["payments_created"]
    assert len(_csv(files["products"][0])) == seeded
    assert {r["order_id"] for r in _csv(files["order_items"][0])} <= db_order_ids

    event_lines = files["events"][0].read_text(encoding="utf-8").splitlines()
    assert len(event_lines) == summary["events_generated"]
    parsed = [json.loads(line) for line in event_lines]
    assert all(REQUIRED_EVENT_KEYS <= set(e) for e in parsed)
    assert len({e["event_id"] for e in parsed}) == len(parsed)
    assert Counter(e["event_type"] for e in parsed) == Counter(summary["events_by_type"])
    assert [e["event_timestamp"] for e in parsed] == sorted(e["event_timestamp"] for e in parsed)

    log_lines = files["logs"][0].read_text(encoding="utf-8").splitlines()
    logs = [json.loads(line) for line in log_lines]
    assert len(logs) > 120
    assert all({"timestamp", "level", "message", "request_id", "batch_id"} <= set(r) for r in logs)
    assert {r["batch_id"] for r in logs} == {batch_id}
    assert {r["request_id"] for r in logs} == {"test-sim-120-42"}
    assert {"INFO", "WARNING"} <= {r["level"] for r in logs}
    assert any(r.get("event_type") == "payment_failed" and r.get("entity_id") for r in logs)
    joined = "\n".join(log_lines)
    assert "@example." not in joined, "logs must not contain customer emails"

    paid_orders = db.scalar(
        select(func.count(func.distinct(Payment.order_id))).join(Order)
        .where(Order.batch_id == batch_id, Payment.payment_status.in_(["succeeded", "refunded"]))
    )
    assert len(files["invoices"]) == paid_orders == summary["invoices_generated"]
    invoice = files["invoices"][0].read_text(encoding="utf-8")
    assert "TAX INVOICE" in invoice and "TOTAL" in invoice and "INR" in invoice and "synthetic" in invoice

    batch = db.get(SimulationBatch, batch_id)
    assert batch.status == "completed" and batch.seed == 42


def test_second_batch_is_separate_and_does_not_overwrite(client, db, seeded, output_dir):
    first = _simulate(client, 30)
    snapshot = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in output_dir.rglob("*") if p.is_file()}
    assert snapshot

    second = _simulate(client, 45)
    assert second["batch_id"] != first["batch_id"]
    assert second["summary"]["orders_created"] == 45
    for path, digest in snapshot.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, f"{path} was modified"
    assert not set(first["files"]) & set(second["files"])

    # catalogue already exported with batch 1 -> no duplicate products file
    assert not _files(output_dir, "products", second["batch_id"])
    second_orders = _csv(_files(output_dir, "orders", second["batch_id"])[0])
    assert len(second_orders) == 45 and {r["batch_id"] for r in second_orders} == {second["batch_id"]}

    # second batch reuses customers from the first one...
    assert db.scalar(select(func.count(func.distinct(Order.customer_id))).join(Customer)
                     .where(Order.batch_id == second["batch_id"], Customer.batch_id == first["batch_id"])) > 0
    # ...and its customers file still contains every customer its orders reference (self-contained batch)
    second_customers = {r["customer_id"] for r in _csv(_files(output_dir, "customers", second["batch_id"])[0])}
    assert {r["customer_id"] for r in second_orders} <= second_customers
    assert len(second_customers) == len({r["customer_id"] for r in second_orders} | {
        str(c) for c in db.scalars(select(Customer.customer_id).where(Customer.batch_id == second["batch_id"]))})

    stats = client.get("/api/v1/stats").json()
    assert stats["counts"]["orders"] == 75
    assert stats["counts"]["simulation_batches"] == 2
    # every batch event was exported; only the non-batch catalogue-seed events remain in the outbox
    assert stats["counts"]["unpublished_events"] == seeded
    assert db.scalar(select(func.count()).select_from(OutboxEvent)
                     .where(OutboxEvent.batch_id.is_not(None), OutboxEvent.published_at.is_(None))) == 0


def test_seed_makes_simulation_reproducible(client, db, seeded):
    def fingerprint(batch_id):
        rows = db.execute(text(
            "SELECT o.status, o.subtotal, o.discount, "
            "(SELECT string_agg(p.sku || 'x' || i.quantity, ',' ORDER BY i.line_number) "
            " FROM order_items i JOIN products p USING (product_id) WHERE i.order_id = o.order_id) "
            "FROM orders o WHERE o.batch_id = :b ORDER BY o.order_ts"), {"b": batch_id}).all()
        db.rollback()  # end the read transaction so it does not hold locks against TRUNCATE
        return [tuple(r) for r in rows]

    a = _simulate(client, 40, seed=7)
    fp_a = fingerprint(a["batch_id"])
    with db.bind.begin() as conn:  # reset to the same starting state (empty customers, fresh catalogue)
        conn.execute(text("TRUNCATE outbox_events, payments, order_items, orders, customers, products, "
                          "simulation_batches CASCADE"))
    from app.services.products import seed_catalog
    seed_catalog(db)
    db.commit()
    b = _simulate(client, 40, seed=7)
    assert fingerprint(b["batch_id"]) == fp_a
    assert a["summary"]["orders_by_status"] == b["summary"]["orders_by_status"]


def test_simulation_validation(client, db):
    assert client.post("/api/v1/simulate/orders", json={"count": 0}).status_code == 422
    assert client.post("/api/v1/simulate/orders", json={"count": 10**6}).status_code == 422
    empty = client.post("/api/v1/simulate/orders", json={"count": 5})  # no products seeded
    assert empty.status_code == 409 and empty.json()["error"]["code"] == "no_products"
    assert db.scalar(select(func.count()).select_from(SimulationBatch)) == 0  # rolled back


def test_restock_when_stock_runs_out(client, db, seeded):
    db.execute(text("UPDATE products SET stock_quantity = 0"))
    db.commit()
    result = _simulate(client, 10, seed=3)
    assert result["summary"]["events_by_type"]["product_restocked"] > 0
    db.expire_all()
    assert db.scalar(select(func.min(Product.stock_quantity))) >= 0
