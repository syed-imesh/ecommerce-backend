"""Payment simulation, refunds and fulfilment steps that depend on payments."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.core.utils import OpContext, utcnow
from app.models import EventType, Order, OrderStatus, Payment, PaymentMethod, PaymentStatus
from app.services.events import record_event
from app.services.orders import transition_order

logger = logging.getLogger(__name__)


def _transaction_reference(at: datetime) -> str:
    # Synthetic gateway reference, never a card number or bank credential.
    return f"TXN{at:%Y%m%d}{uuid.uuid4().hex[:16].upper()}"


def _payment_payload(payment: Payment) -> dict:
    return {
        "payment_id": payment.payment_id,
        "order_id": payment.order_id,
        "payment_method": payment.payment_method,
        "payment_status": payment.payment_status,
        "amount": payment.amount,
        "currency": payment.currency,
        "transaction_reference": payment.transaction_reference,
        "failure_reason": payment.failure_reason,
    }


def process_payment(
    db: Session,
    *,
    order: Order,
    method: PaymentMethod,
    succeed: bool,
    ctx: OpContext,
    at: datetime | None = None,
    failure_reason: str | None = None,
) -> Payment:
    """Record one payment attempt. A successful attempt confirms the order."""
    if order.status != OrderStatus.PENDING:
        raise ConflictError(
            "order_not_payable", f"Order {order.order_id} is {order.status}; only pending orders accept payments"
        )
    at = at or utcnow()
    payment = Payment(
        payment_id=uuid.uuid4(),
        order_id=order.order_id,  # set explicitly so the event payload has it before any flush
        payment_method=method.value,
        payment_status=(PaymentStatus.SUCCEEDED if succeed else PaymentStatus.FAILED).value,
        amount=order.total_amount,
        currency=order.currency,
        transaction_reference=_transaction_reference(at),
        failure_reason=None if succeed else (failure_reason or "payment_declined"),
        payment_ts=at,
        batch_id=ctx.batch_id,  # None for API calls: picked up later by an api_activity export batch
    )
    order.payments.append(payment)
    event_type = EventType.PAYMENT_SUCCEEDED if succeed else EventType.PAYMENT_FAILED
    record_event(
        db,
        event_type=event_type,
        aggregate_type="payment",
        entity_id=payment.payment_id,
        payload=_payment_payload(payment),
        ctx=ctx,
        occurred_at=at,
    )
    (logger.info if succeed else logger.warning)(
        "payment succeeded" if succeed else "payment failed",
        extra={
            "event_type": event_type.value,
            "entity_id": str(payment.payment_id),
            "order_id": str(order.order_id),
            "payment_method": payment.payment_method,
            "amount": str(payment.amount),
            "failure_reason": payment.failure_reason,
        },
    )
    if succeed:
        transition_order(db, order, OrderStatus.CONFIRMED, ctx=ctx, at=at, reason="payment_succeeded")
    return payment


def refund_payment(db: Session, payment: Payment, *, ctx: OpContext, at: datetime | None = None, reason: str) -> Payment:
    if payment.payment_status != PaymentStatus.SUCCEEDED:
        raise ConflictError("payment_not_refundable", f"Payment {payment.payment_id} is {payment.payment_status}")
    payment.payment_status = PaymentStatus.REFUNDED.value
    record_event(
        db,
        event_type=EventType.PAYMENT_REFUNDED,
        aggregate_type="payment",
        entity_id=payment.payment_id,
        payload={**_payment_payload(payment), "refund_reason": reason},
        ctx=ctx,
        occurred_at=at,
    )
    logger.info(
        "payment refunded",
        extra={
            "event_type": EventType.PAYMENT_REFUNDED.value,
            "entity_id": str(payment.payment_id),
            "order_id": str(payment.order_id),
            "amount": str(payment.amount),
            "reason": reason,
        },
    )
    return payment


def cancel_order(
    db: Session,
    order: Order,
    *,
    ctx: OpContext,
    at: datetime | None = None,
    reason: str,
    products_locked: bool = False,
) -> Order:
    """Cancel an order, refunding any successful payment first."""
    for payment in order.payments:
        if payment.payment_status == PaymentStatus.SUCCEEDED:
            refund_payment(db, payment, ctx=ctx, at=at, reason=reason)
    return transition_order(
        db, order, OrderStatus.CANCELLED, ctx=ctx, at=at, reason=reason, products_locked=products_locked
    )
