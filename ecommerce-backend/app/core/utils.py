"""Small shared helpers: money rounding, UTC time and JSON-safe conversion."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Any

_CENT = Decimal("0.01")


def money(value: Decimal | int | str) -> Decimal:
    """Round to 2 decimal places using commercial (half-up) rounding."""
    return Decimal(value).quantize(_CENT, rounding=ROUND_HALF_UP)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def to_jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return iso_utc(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


@dataclass(frozen=True)
class OpContext:
    """Context propagated through a business operation (and stamped onto its events)."""

    correlation_id: str
    batch_id: str | None = None

    @classmethod
    def new(cls, batch_id: str | None = None) -> "OpContext":
        return cls(correlation_id=str(uuid.uuid4()), batch_id=batch_id)
