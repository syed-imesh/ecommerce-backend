"""Order creation, status lifecycle and queries."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.errors import BusinessRuleError, ConflictError, NotFoundError
from app.core.utils import OpContext, money, utcnow
from app.models import Customer, EventType, Order, OrderItem, OrderStatus, Product
from app.services.events import record_event
from app.services.pagination import paginate

logger = logging.getLogger(__name__)

ALLOWED_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED},
    OrderStatus.CONFIRMED: {OrderStatus.SHIPPED, OrderStatus.CANCELLED},
    OrderStatus.SHIPPED: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
}

STATUS_EVENTS: dict[OrderStatus, EventType] = {
    OrderStatus.CONFIRMED: EventType.ORDER_CONFIRMED,
    OrderStatus.SHIPPED: EventType.ORDER_SHIPPED,
    OrderStatus.DELIVERED: EventType.ORDER_DELIVERED,
    OrderStatus.CANCELLED: EventType.ORDER_CANCELLED,
}


def create_order(
    db: Session,
    *,
    customer_id: uuid.UUID,
    items: Sequence[tuple[uuid.UUID, int]],
    ctx: OpContext,
    discount_amount: Decimal | None = None,
    discount_percent: int | None = None,
    currency: str | None = None,
    order_ts: datetime | None = None,
    lock_products: bool = True,
) -> Order:
    """Create a pending order and reserve stock.

    `lock_products=False` is for callers that already hold row locks on the catalogue in this
    transaction (the simulator); products are then read from the session's identity map.
    """
    settings = get_settings()
    currency = (currency or settings.default_currency).upper()

    if not items:
        raise BusinessRuleError("order_empty", "An order needs at least one item")
    product_ids = [pid for pid, _ in items]
    if len(set(product_ids)) != len(product_ids):
        raise BusinessRuleError("duplicate_product", "Each product may appear only once per order")
    if any(qty <= 0 for _, qty in items):
        raise BusinessRuleError("invalid_quantity", "Quantities must be positive")

    customer = db.get(Customer, customer_id)
    if customer is None:
        raise NotFoundError("customer_not_found", f"Customer {customer_id} not found")

    if lock_products:
        # Lock the product rows so concurrent orders cannot oversell stock.
        products = {
            p.product_id: p
            for p in db.scalars(select(Product).where(Product.product_id.in_(product_ids)).with_for_update())
        }
    else:
        products = {pid: p for pid in product_ids if (p := db.get(Product, pid)) is not None}
    missing = [str(pid) for pid in product_ids if pid not in products]
    if missing:
        raise NotFoundError("product_not_found", f"Products not found: {', '.join(missing)}")

    lines: list[tuple[Product, int, Decimal]] = []
    subtotal = Decimal("0.00")
    for pid, qty in items:
        product = products[pid]
        if product.currency != currency:
            raise BusinessRuleError(
                "currency_mismatch", f"Product {product.sku} is priced in {product.currency}, order is {currency}"
            )
        if product.stock_quantity < qty:
            raise ConflictError(
                "insufficient_stock",
                f"Insufficient stock for {product.sku}: requested {qty}, available {product.stock_quantity}",
            )
        item_total = money(product.price * qty)
        subtotal += item_total
        lines.append((product, qty, item_total))
    subtotal = money(subtotal)

    if discount_percent is not None:
        discount = money(subtotal * Decimal(discount_percent) / Decimal(100))
    else:
        discount = money(discount_amount or 0)
    if discount < 0 or discount > subtotal:
        raise BusinessRuleError("invalid_discount", "Discount must be between 0 and the order subtotal")
    tax = money((subtotal - discount) * settings.tax_rate)
    total = subtotal - discount + tax

    order = Order(
        order_id=uuid.uuid4(),
        customer_id=customer.customer_id,
        order_ts=order_ts or utcnow(),
        status=OrderStatus.PENDING.value,
        subtotal=subtotal,
        discount=discount,
        tax=tax,
        total_amount=total,
        currency=currency,
        correlation_id=ctx.correlation_id,
        batch_id=ctx.batch_id,
    )
    for line_number, (product, qty, item_total) in enumerate(lines, start=1):
        product.stock_quantity -= qty
        order.items.append(
            OrderItem(
                order_item_id=uuid.uuid4(),
                product_id=product.product_id,
                product=product,
                line_number=line_number,
                quantity=qty,
                unit_price=product.price,
                item_total=item_total,
            )
        )
    db.add(order)

    record_event(
        db,
        event_type=EventType.ORDER_CREATED,
        aggregate_type="order",
        entity_id=order.order_id,
        payload={
            "order_id": order.order_id,
            "customer_id": order.customer_id,
            "status": order.status,
            "items": [
                {
                    "product_id": i.product_id,
                    "quantity": i.quantity,
                    "unit_price": i.unit_price,
                    "item_total": i.item_total,
                }
                for i in order.items
            ],
            "subtotal": subtotal,
            "discount": discount,
            "tax": tax,
            "total_amount": total,
            "currency": currency,
        },
        ctx=ctx,
        occurred_at=order.order_ts,
    )
    logger.info(
        "order created",
        extra={
            "event_type": EventType.ORDER_CREATED.value,
            "entity_id": str(order.order_id),
            "customer_id": str(order.customer_id),
            "item_count": len(order.items),
            "total_amount": str(total),
            "currency": currency,
        },
    )
    return order


def transition_order(
    db: Session,
    order: Order,
    new_status: OrderStatus,
    *,
    ctx: OpContext,
    at: datetime | None = None,
    reason: str | None = None,
    products_locked: bool = False,
) -> Order:
    current = OrderStatus(order.status)
    if new_status not in ALLOWED_TRANSITIONS[current]:
        raise ConflictError(
            "invalid_status_transition", f"Order {order.order_id} cannot move from {current} to {new_status}"
        )
    if new_status == OrderStatus.CANCELLED:
        # Release reserved stock (row-locked unless the caller already holds the catalogue locks).
        for item in order.items:
            if products_locked:
                product = item.product
            else:
                product = db.get(Product, item.product_id, with_for_update=True)
            product.stock_quantity += item.quantity
    order.status = new_status.value
    event_type = STATUS_EVENTS[new_status]
    record_event(
        db,
        event_type=event_type,
        aggregate_type="order",
        entity_id=order.order_id,
        payload={
            "order_id": order.order_id,
            "customer_id": order.customer_id,
            "previous_status": current.value,
            "status": new_status.value,
            "reason": reason,
            "total_amount": order.total_amount,
            "currency": order.currency,
        },
        ctx=ctx,
        occurred_at=at,
    )
    log = logger.warning if new_status == OrderStatus.CANCELLED else logger.info
    log(
        f"order {new_status.value}",
        extra={
            "event_type": event_type.value,
            "entity_id": str(order.order_id),
            "previous_status": current.value,
            "status": new_status.value,
            "reason": reason,
        },
    )
    return order


def get_order(db: Session, order_id: uuid.UUID) -> Order:
    order = db.scalar(
        select(Order)
        .where(Order.order_id == order_id)
        .options(
            selectinload(Order.items).selectinload(OrderItem.product),
            selectinload(Order.payments),
            selectinload(Order.customer),
        )
    )
    if order is None:
        raise NotFoundError("order_not_found", f"Order {order_id} not found")
    return order


def list_orders(
    db: Session,
    *,
    limit: int,
    offset: int,
    status: OrderStatus | None = None,
    customer_id: uuid.UUID | None = None,
    batch_id: str | None = None,
    from_ts: datetime | None = None,
    to_ts: datetime | None = None,
) -> tuple[list[Order], int]:
    stmt = select(Order).options(selectinload(Order.items))
    if status:
        stmt = stmt.where(Order.status == status.value)
    if customer_id:
        stmt = stmt.where(Order.customer_id == customer_id)
    if batch_id:
        stmt = stmt.where(Order.batch_id == batch_id)
    if from_ts:
        stmt = stmt.where(Order.order_ts >= from_ts)
    if to_ts:
        stmt = stmt.where(Order.order_ts < to_ts)
    return paginate(db, stmt, [Order.order_ts.desc(), Order.order_id], limit, offset)
