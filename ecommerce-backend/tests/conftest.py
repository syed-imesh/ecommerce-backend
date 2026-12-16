"""Test configuration.

Tests run against a dedicated PostgreSQL database (TEST_DATABASE_URL, default `ecommerce_test`)
and a temporary output directory, so they never touch application data or data/generated/.
"""

import os
import shutil
import tempfile
from pathlib import Path

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://ecommerce:ecommerce@localhost:5433/ecommerce_test"
)
_OUTPUT_DIR = Path(tempfile.mkdtemp(prefix="generated-test-"))
os.environ["GENERATED_DATA_DIR"] = str(_OUTPUT_DIR)
os.environ.setdefault("LOG_LEVEL", "INFO")

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import make_url, text  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.database.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services.products import seed_catalog  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TABLES = ("export_files, export_exclusions, outbox_events, payments, order_items, orders, customers, products, "
          "simulation_batches")


@pytest.fixture(scope="session", autouse=True)
def migrated_database():
    db_name = make_url(get_settings().database_url).database or ""
    assert db_name.endswith("_test"), f"Refusing to run tests against non-test database {db_name!r}"
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    command.upgrade(cfg, "head")
    yield
    engine.dispose()
    shutil.rmtree(_OUTPUT_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_state():
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    shutil.rmtree(_OUTPUT_DIR, ignore_errors=True)
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    yield


@pytest.fixture
def output_dir() -> Path:
    return _OUTPUT_DIR


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def seeded(db) -> int:
    inserted = seed_catalog(db)
    db.commit()
    return inserted


@pytest.fixture
def customer(client) -> dict:
    resp = client.post(
        "/api/v1/customers",
        json={
            "first_name": "Ananya",
            "last_name": "Iyer",
            "email": "ananya.iyer@example.com",
            "phone": "+919876543210",
            "city": "Bengaluru",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture
def product(client) -> dict:
    resp = client.post(
        "/api/v1/products",
        json={
            "sku": "TST-0001",
            "name": "Steel Lunch Box",
            "category": "Home & Kitchen",
            "description": "Three-tier lunch box",
            "price": "750.00",
            "stock_quantity": 10,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()
