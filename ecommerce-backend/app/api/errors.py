import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.core.errors import DomainError
from app.core.logging import request_id_ctx

logger = logging.getLogger(__name__)


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}, "request_id": request_id_ctx.get()},
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def domain_error_handler(_: Request, exc: DomainError) -> JSONResponse:
        logger.info("request rejected", extra={"error_code": exc.code, "status_code": exc.status_code})
        return _error(exc.status_code, exc.code, exc.message)

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(_: Request, exc: IntegrityError) -> JSONResponse:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        logger.warning("database constraint violated", extra={"constraint": constraint})
        return _error(409, "constraint_violation", f"Database constraint violated: {constraint or 'unknown'}")
