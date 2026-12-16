"""Export the full product catalogue once, as its own catalog_snapshot batch.

Writes structured/ecommerce/products/products_<ts>_<batch>.csv locally and a manifest row
(pending when S3 export is enabled). Refuses to run twice unless --force.

Usage:  python -m scripts.s3_catalog_snapshot [--force]
"""

import argparse
import json

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.database.session import SessionLocal
from app.services.exports import run_catalog_snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="create another snapshot even if one exists")
    args = parser.parse_args()
    settings = get_settings()
    setup_logging(settings.log_level)
    if not settings.s3_export_enabled:
        parser.error("S3_EXPORT_ENABLED is false: the snapshot would be recorded as excluded. Enable it first.")
    with SessionLocal() as db:
        print(json.dumps(run_catalog_snapshot(db, force=args.force), indent=2))


if __name__ == "__main__":
    main()
