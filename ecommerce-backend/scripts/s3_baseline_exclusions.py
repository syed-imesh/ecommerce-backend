"""One-off S3 cut-over step: exclude pre-existing API test records from API-activity export batches.

Lists every customer / order / payment / outbox event that an api_activity batch would pick up
right now, classified as:
  * product_seed_event      - product_created events from the catalogue seed (products go to S3
                              through the separate catalogue snapshot instead);
  * pre_s3_api_test_record  - records created through the API while testing, before S3 export.
Nothing is deleted or modified; exclusions are recorded in export_exclusions.

Usage:
  python -m scripts.s3_baseline_exclusions            # dry run: print what would be excluded
  python -m scripts.s3_baseline_exclusions --apply    # record the exclusions
"""

import argparse
import json
from collections import Counter

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.database.session import SessionLocal
from app.services.exports import apply_baseline_exclusions, baseline_exclusion_candidates


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="record the exclusions (default: dry run)")
    parser.add_argument("--note", default="excluded at S3 cut-over: pre-existing record, not uploaded")
    args = parser.parse_args()
    setup_logging(get_settings().log_level)

    with SessionLocal() as db:
        rows = baseline_exclusion_candidates(db)
        summary = Counter((r["entity_type"], r["reason"]) for r in rows)
        print(json.dumps({
            "mode": "apply" if args.apply else "dry-run",
            "total": len(rows),
            "by_type_and_reason": {f"{t}/{r}": n for (t, r), n in sorted(summary.items())},
            "records": rows,
        }, indent=2))
        if args.apply:
            apply_baseline_exclusions(db, rows, args.note)
            db.commit()
            print(f"recorded {len(rows)} exclusions")


if __name__ == "__main__":
    main()
