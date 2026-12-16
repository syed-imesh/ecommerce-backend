from __future__ import annotations

import logging
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.core.utils import OpContext, utcnow
from app.models import Customer, EventType
from app.services.events import record_event
from app.services.pagination import paginate

logger = logging.getLogger(__name__)


def create_customer(
    db: Session,
    *,
    first_name: str,
    last_name: str,
    email: str,
    phone: str,
    city: str,
    country: str,
    ctx: OpContext,
    registered_at: datetime | None = None,
    check_email: bool = True,
) -> Customer:
    """Create a customer. `check_email=False` skips the friendly pre-check (the unique constraint still applies)."""
    email = email.strip().lower()
    if check_email and db.scalar(select(Customer.customer_id).where(Customer.email == email)) is not None:
        raise ConflictError("customer_email_exists", "A customer with this email already exists")

    customer = Customer(
        customer_id=uuid.uuid4(),
        first_name=first_name.strip(),
        last_name=last_name.strip(),
        email=email,
        phone=phone.strip(),
        city=city.strip(),
        country=country.strip(),
        registered_at=registered_at or utcnow(),
        batch_id=ctx.batch_id,
    )
    db.add(customer)
    # Event payload deliberately omits contact details (email/phone).
    record_event(
        db,
        event_type=EventType.CUSTOMER_CREATED,
        aggregate_type="customer",
        entity_id=customer.customer_id,
        payload={
            "customer_id": customer.customer_id,
            "city": customer.city,
            "country": customer.country,
            "registered_at": customer.registered_at,
        },
        ctx=ctx,
        occurred_at=customer.registered_at,
    )
    logger.info(
        "customer registered",
        extra={"event_type": EventType.CUSTOMER_CREATED.value, "entity_id": str(customer.customer_id), "city": customer.city},
    )
    return customer


def list_customers(
    db: Session,
    *,
    limit: int,
    offset: int,
    country: str | None = None,
    city: str | None = None,
    email: str | None = None,
    batch_id: str | None = None,
) -> tuple[list[Customer], int]:
    stmt = select(Customer)
    if country:
        stmt = stmt.where(Customer.country.ilike(country))
    if city:
        stmt = stmt.where(Customer.city.ilike(city))
    if email:
        stmt = stmt.where(Customer.email == email.strip().lower())
    if batch_id:
        stmt = stmt.where(Customer.batch_id == batch_id)
    return paginate(db, stmt, [Customer.registered_at.desc(), Customer.customer_id], limit, offset)
