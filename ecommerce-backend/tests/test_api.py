"""API-level tests: health, customers, products, orders, payments, stats."""

from decimal import Decimal

from sqlalchemy import func, select

from app.models import OutboxEvent, Product


def _events(db, entity_id=None):
    stmt = select(OutboxEvent).order_by(OutboxEvent.sequence_no)
    if entity_id:
        stmt = stmt.where(OutboxEvent.entity_id == str(entity_id))
    return list(db.scalars(stmt))


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.json()["database"] == "ok"
    assert resp.headers["x-request-id"]


def test_swagger_and_openapi_available(client):
    assert client.get("/docs").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    for path in [
        "/health", "/api/v1/customers", "/api/v1/products", "/api/v1/orders", "/api/v1/orders/{order_id}",
        "/api/v1/payments", "/api/v1/simulate/orders", "/api/v1/stats",
    ]:
        assert path in paths


def test_create_and_list_customers(client, db, customer):
    assert customer["country"] == "India"
    events = _events(db, customer["customer_id"])
    assert [e.event_type for e in events] == ["customer_created"]
    assert "email" not in events[0].payload and "phone" not in events[0].payload

    dup = client.post("/api/v1/customers", json={**{k: customer[k] for k in
                      ("first_name", "last_name", "email", "phone", "city")}})
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "customer_email_exists"

    client.post("/api/v1/customers", json={"first_name": "Rohan", "last_name": "Das", "email": "rohan@example.org",
                                           "phone": "+919000000001", "city": "Kolkata"})
    page = client.get("/api/v1/customers", params={"limit": 1}).json()
    assert page["total"] == 2 and len(page["items"]) == 1
    filtered = client.get("/api/v1/customers", params={"city": "kolkata"}).json()
    assert filtered["total"] == 1 and filtered["items"][0]["first_name"] == "Rohan"


def test_customer_validation(client):
    resp = client.post("/api/v1/customers", json={"first_name": "A", "last_name": "B", "email": "not-an-email",
                                                  "phone": "123", "city": "X"})
    assert resp.status_code == 422


def test_create_and_list_products(client, seeded, product):
    assert product["price"] == "750.00" and product["currency"] == "INR"
    all_products = client.get("/api/v1/products", params={"limit": 200}).json()
    assert all_products["total"] == seeded + 1
    books = client.get("/api/v1/products", params={"category": "Books"}).json()
    assert books["total"] >= 1 and all(p["category"] == "Books" for p in books["items"])
    cheap = client.get("/api/v1/products", params={"max_price": "300"}).json()
    assert all(Decimal(p["price"]) <= 300 for p in cheap["items"])
    assert client.post("/api/v1/products", json={"sku": "TST-0001", "name": "x", "category": "c",
                                                 "price": "1.00", "stock_quantity": 1}).status_code == 409
    assert client.post("/api/v1/products", json={"name": "x", "category": "c", "price": "0",
                                                 "stock_quantity": 1}).status_code == 422


def test_order_creation_totals_stock_and_events(client, db, customer, product):
    resp = client.post("/api/v1/orders", json={
        "customer_id": customer["customer_id"],
        "items": [{"product_id": product["product_id"], "quantity": 3}],
        "discount_amount": "250.00",
    })
    assert resp.status_code == 201, resp.text
    order = resp.json()
    assert order["status"] == "pending"
    assert order["subtotal"] == "2250.00"
    assert order["discount"] == "250.00"
    assert order["tax"] == "360.00"  # 18% of 2000
    assert order["total_amount"] == "2360.00"
    assert order["items"][0]["item_total"] == "2250.00"
    assert order["items"][0]["product_name"] == "Steel Lunch Box"
    assert order["customer"]["customer_id"] == customer["customer_id"]

    db.expire_all()
    assert db.get(Product, product["product_id"]).stock_quantity == 7
    events = _events(db, order["order_id"])
    assert [e.event_type for e in events] == ["order_created"]
    assert events[0].correlation_id == order["correlation_id"]
    assert events[0].schema_version == "1.0"

    fetched = client.get(f"/api/v1/orders/{order['order_id']}").json()
    assert fetched["order_id"] == order["order_id"]
    listed = client.get("/api/v1/orders", params={"status": "pending",
                                                  "customer_id": customer["customer_id"]}).json()
    assert listed["total"] == 1


def test_order_rejections_leave_no_side_effects(client, db, customer, product):
    before_events = db.scalar(select(func.count()).select_from(OutboxEvent))
    too_many = client.post("/api/v1/orders", json={"customer_id": customer["customer_id"],
                                                   "items": [{"product_id": product["product_id"], "quantity": 11}]})
    assert too_many.status_code == 409 and too_many.json()["error"]["code"] == "insufficient_stock"
    unknown = client.post("/api/v1/orders", json={"customer_id": customer["customer_id"],
                                                  "items": [{"product_id": "00000000-0000-4000-8000-000000000000",
                                                             "quantity": 1}]})
    assert unknown.status_code == 404
    dup = client.post("/api/v1/orders", json={"customer_id": customer["customer_id"],
                                              "items": [{"product_id": product["product_id"], "quantity": 1}] * 2})
    assert dup.status_code == 422
    assert client.get("/api/v1/orders/00000000-0000-4000-8000-000000000000").status_code == 404

    db.expire_all()
    assert db.scalar(select(func.count()).select_from(OutboxEvent)) == before_events  # outbox is transactional
    assert db.get(Product, product["product_id"]).stock_quantity == 10


def test_payment_failure_then_success(client, db, customer, product):
    order = client.post("/api/v1/orders", json={"customer_id": customer["customer_id"],
                                                "items": [{"product_id": product["product_id"], "quantity": 1}]}).json()

    failed = client.post("/api/v1/payments", json={"order_id": order["order_id"], "payment_method": "credit_card",
                                                   "outcome": "failure"})
    assert failed.status_code == 201, failed.text
    assert failed.json()["payment"]["payment_status"] == "failed"
    assert failed.json()["payment"]["failure_reason"]
    assert failed.json()["order_status"] == "pending"

    ok = client.post("/api/v1/payments", json={"order_id": order["order_id"], "payment_method": "upi",
                                               "outcome": "success"})
    assert ok.status_code == 201
    payment = ok.json()["payment"]
    assert payment["payment_status"] == "succeeded"
    assert payment["amount"] == order["total_amount"]
    assert payment["transaction_reference"].startswith("TXN")
    assert ok.json()["order_status"] == "confirmed"

    again = client.post("/api/v1/payments", json={"order_id": order["order_id"], "outcome": "success"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "order_not_payable"

    detail = client.get(f"/api/v1/orders/{order['order_id']}").json()
    assert [p["payment_status"] for p in detail["payments"]] == ["failed", "succeeded"]
    types = [e.event_type for e in _events(db)]
    assert types.count("payment_failed") == 1
    assert types.count("payment_succeeded") == 1
    assert types.count("order_confirmed") == 1


def test_stats(client, customer, product):
    stats = client.get("/api/v1/stats").json()
    assert stats["counts"]["customers"] == 1
    assert stats["counts"]["products"] == 1
    assert stats["counts"]["events"] == 2
    assert stats["currency"] == "INR"
