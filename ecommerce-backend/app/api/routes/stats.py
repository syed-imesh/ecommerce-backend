from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.services.stats import get_stats

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("", summary="Application statistics")
def stats(db: Session = Depends(get_db)) -> dict:
    return get_stats(db)
