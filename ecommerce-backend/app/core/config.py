"""Application settings loaded from environment variables (and an optional .env file)."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

APP_VERSION = "1.0.0"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "ecommerce-data-generator"
    environment: str = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://ecommerce:ecommerce@localhost:5433/ecommerce"
    db_pool_size: int = 5
    db_max_overflow: int = 10

    generated_data_dir: Path = Path("data/generated")

    default_currency: str = "INR"
    tax_rate: Decimal = Decimal("0.18")  # GST
    api_payment_failure_rate: float = 0.12  # used when POST /payments asks for a "random" outcome

    max_simulation_count: int = 5000

    # ---- S3 landing-zone export (used by the s3-exporter worker; the API never talks to S3) ----
    # When disabled, newly exported batches are recorded in the manifest as "excluded" and never uploaded.
    s3_export_enabled: bool = False
    s3_dry_run: bool = True  # log what would be uploaded; make no S3 calls
    s3_bucket: str = "syeddemodataset"
    s3_region: str = "us-east-1"
    s3_poll_seconds: float = 10.0
    s3_upload_limit_per_cycle: int = 500
    s3_max_attempts: int = 8
    s3_retry_base_seconds: float = 30.0
    s3_retry_max_seconds: float = 1800.0
    # Optional comma-separated IAM ARNs the worker must refuse to upload as (empty = none).
    s3_denied_principal_arns: str = ""
    activity_export_interval_seconds: float = 300.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
