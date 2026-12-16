"""Run a simulation batch from the command line (same code path as POST /api/v1/simulate/orders).

Usage:  python -m scripts.simulate --count 200 --seed 42 --days-back 30
"""

import argparse
import json

from app.core.config import get_settings
from app.core.logging import request_id_ctx, setup_logging
from app.database.session import SessionLocal
from app.services.simulation import run_simulation


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--days-back", type=int, default=30)
    args = parser.parse_args()

    settings = get_settings()
    setup_logging(settings.log_level)
    if not 1 <= args.count <= settings.max_simulation_count:
        parser.error(f"--count must be between 1 and {settings.max_simulation_count}")
    request_id_ctx.set("cli-simulate")
    with SessionLocal() as db:
        result = run_simulation(db, count=args.count, seed=args.seed, days_back=args.days_back)
    print(json.dumps({**result.__dict__, "started_at": result.started_at.isoformat()}, indent=2))


if __name__ == "__main__":
    main()
