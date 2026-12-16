import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import APP_VERSION, get_settings
from app.database.session import get_db

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


@router.get("/health", summary="Application health")
def health(db: Session = Depends(get_db)) -> JSONResponse:
    settings = get_settings()
    body = {"status": "ok", "service": settings.app_name, "version": APP_VERSION, "database": "ok"}
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("health check: database unavailable")
        body.update(status="degraded", database="unavailable")
        return JSONResponse(body, status_code=503)
    return JSONResponse(body)
