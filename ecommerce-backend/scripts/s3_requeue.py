"""Put manifest rows back in the upload queue (e.g. after fixing credentials, or to deliberately
upload a batch that was exported while S3 export was disabled).

Usage:
  python -m scripts.s3_requeue --status failed                     # dry run
  python -m scripts.s3_requeue --status failed --apply
  python -m scripts.s3_requeue --batch-id 3f9a1c2b4d5e --status excluded --apply
"""

import argparse

from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.database.session import SessionLocal
from app.models import ExportFile, ExportStatus


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--status", choices=[ExportStatus.FAILED.value, ExportStatus.EXCLUDED.value], required=True)
    parser.add_argument("--batch-id", help="limit to one export batch")
    parser.add_argument("--apply", action="store_true", help="re-queue (default: dry run)")
    args = parser.parse_args()
    setup_logging(get_settings().log_level)

    with SessionLocal() as db:
        stmt = select(ExportFile).where(ExportFile.status == args.status)
        if args.batch_id:
            stmt = stmt.where(ExportFile.batch_id == args.batch_id)
        rows = list(db.scalars(stmt.order_by(ExportFile.batch_id, ExportFile.s3_key)))
        for row in rows:
            print(f"{row.batch_id}  {row.status:<8}  {row.s3_key}  {row.last_error or row.note or ''}"[:200])
        if args.apply:
            for row in rows:
                row.status = ExportStatus.PENDING.value
                row.attempts = 0
                row.next_attempt_at = None
                row.note = f"re-queued from {args.status}"
            db.commit()
        print(f"{'re-queued' if args.apply else 'would re-queue'} {len(rows)} file(s)")


if __name__ == "__main__":
    main()
