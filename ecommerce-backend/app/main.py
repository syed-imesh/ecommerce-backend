import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.errors import register_exception_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.router import api_router
from app.api.routes import health
from app.core.config import APP_VERSION, get_settings
from app.core.logging import setup_logging
from app.database.session import engine
from app.services.exports import get_exporter

settings = get_settings()
setup_logging(settings.log_level)
logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_exporter().ensure_layout()
    logger.info(
        "application started",
        extra={"version": APP_VERSION, "environment": settings.environment,
               "generated_data_dir": str(settings.generated_data_dir)},
    )
    yield
    engine.dispose()
    logger.info("application stopped")


app = FastAPI(
    title="E-commerce Synthetic Data Backend",
    version=APP_VERSION,
    description=(
        "A small e-commerce backend that behaves like a real online store and generates synthetic "
        "business data (CSV, JSONL events, logs, TXT invoices) for a Databricks Lakehouse prototype. "
        "All data is synthetic."
    ),
    lifespan=lifespan,
)
app.add_middleware(RequestContextMiddleware)
register_exception_handlers(app)
app.include_router(health.router)
app.include_router(api_router, prefix="/api/v1")
