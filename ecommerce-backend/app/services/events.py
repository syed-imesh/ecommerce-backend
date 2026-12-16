"""Transactional outbox: events are added to the caller's session and commit with the business change."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.utils import OpContext, iso_utc, to_jsonable, utcnow
from app.models import EventType, OutboxEvent

EVENT_SCHEMA_VERSION = "1.0"

logger = logging.getLogger(__name__)


def record_event(
    db: Session,
    *,
    event_type: EventType,
    aggregate_type: str,
    entity_id: uuid.UUID | str,
    payload: dict[str, Any],
    ctx: OpContext,
    occurred_at: datetime | None = None,
) -> OutboxEvent:
    event = OutboxEvent(
        event_id=uuid.uuid4(),
        event_type=event_type.value,
        aggregate_type=aggregate_type,
        entity_id=str(entity_id),
        event_ts=occurred_at or utcnow(),
        payload=to_jsonable(payload),
        schema_version=EVENT_SCHEMA_VERSION,
        correlation_id=ctx.correlation_id,
        batch_id=ctx.batch_id,
    )
    db.add(event)
    logger.debug(
        "outbox event recorded",
        extra={
            "event_type": event.event_type,
            "entity_id": event.entity_id,
            "event_id": str(event.event_id),
            "event_timestamp": iso_utc(event.event_ts),
            "correlation_id": ctx.correlation_id,
        },
    )
    return event
