"""Seed the initial product catalogue (idempotent).

Usage:  python -m scripts.seed_products
"""

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.database.session import SessionLocal
from app.services.products import seed_catalog


def main() -> None:
    setup_logging(get_settings().log_level)
    with SessionLocal() as db:
        seed_catalog(db)
        db.commit()


if __name__ == "__main__":
    main()
