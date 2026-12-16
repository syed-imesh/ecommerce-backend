"""Synthetic order simulation.

One simulation call = one batch = one database transaction. Every business change and its
outbox events commit together; local files are exported only after a successful commit.
"""

from __future__ import annotations

import bisect
import logging
import random
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ConflictError
from app.core.logging import BatchLogCollector, batch_id_ctx, correlation_id_ctx
from app.core.utils import OpContext, utcnow
from app.generators.synthetic import SyntheticDataGenerator
from app.models import (
    BatchStatus,
    BatchType,
    Customer,
    ExclusionEntity,
    Order,
    OrderItem,
    OrderStatus,
    OutboxEvent,
    Payment,
    Product,
    SimulationBatch,
)
from app.services import customers as customer_service
from app.services import exports as export_service
from app.services import orders as order_service
from app.services import payments as payment_service
from app.services import products as product_service

logger = logging.getLogger(__name__)

NEW_CUSTOMER_RATIO = 0.35
CUSTOMER_POOL_LIMIT = 5000


@dataclass
class _CustomerPool:
    """Customers sorted by registration time, so we only pick ones registered before an order."""

    registered: list[datetime] = field(default_factory=list)
    ids: list[uuid.UUID] = field(default_factory=list)

    def add(self, customer_id: uuid.UUID, registered_at: datetime) -> None:
        pos = bisect.bisect_right(self.registered, registered_at)
        self.registered.insert(pos, registered_at)
        self.ids.insert(pos, customer_id)

    def eligible_count(self, at: datetime) -> int:
        return bisect.bisect_right(self.registered, at)


@dataclass
class SimulationResult:
    batch_id: str
    seed: int
    status: str
    started_at: datetime
    duration_seconds: float
    summary: dict[str, Any]
    files: list[str]


class _Simulator:
    def __init__(self, db: Session, batch_id: str, rng: random.Random, now: datetime, days_back: int) -> None:
        self.db = db
        self.batch_id = batch_id
        self.gen = SyntheticDataGenerator(rng)
        self.now = now
        self.days_back = days_back
        self.pool = _CustomerPool()
        self.products: list[Product] = []
        self.customers: dict[uuid.UUID, Customer] = {}

    def load_reference_data(self) -> None:
        # Lock the catalogue once for the whole batch (stock is reserved/restocked throughout),
        # and keep products + recent customers in the session so per-order lookups need no SQL.
        self.products = list(self.db.scalars(select(Product).order_by(Product.sku).with_for_update()))
        if not self.products:
            raise ConflictError("no_products", "The product catalogue is empty; run the seed script first")
        customers = self.db.scalars(
            select(Customer)
            .where(export_service.not_excluded(ExclusionEntity.CUSTOMER, Customer.customer_id))  # never reuse excluded test records
            .order_by(Customer.registered_at.desc(), Customer.customer_id)
            .limit(CUSTOMER_POOL_LIMIT)
        ).all()
        for customer in customers:
            self._remember(customer)

    def _remember(self, customer: Customer) -> None:
        # Strong reference: the session's identity map is weak, and we want db.get() to hit it.
        self.customers[customer.customer_id] = customer
        self.pool.add(customer.customer_id, customer.registered_at)

    def order_timestamps(self, count: int) -> list[datetime]:
        window = self.days_back * 86400
        return sorted(self.now - timedelta(seconds=self.gen.seconds(0, window)) for _ in range(count))

    def _customer_for(self, order_ts: datetime, ctx: OpContext) -> uuid.UUID:
        eligible = self.pool.eligible_count(order_ts)
        if eligible and not self.gen.is_new_customer(NEW_CUSTOMER_RATIO):
            return self.pool.ids[self.gen.pick_existing_customer_index(eligible)]
        registered_at = order_ts - timedelta(minutes=self.gen.registration_lead_minutes())
        customer = customer_service.create_customer(
            self.db, **self.gen.customer_profile(), ctx=ctx, registered_at=registered_at, check_email=False
        )
        self._remember(customer)
        return customer.customer_id

    def simulate_order(self, order_ts: datetime) -> None:
        ctx = OpContext(correlation_id=str(uuid.uuid4()), batch_id=self.batch_id)
        token = correlation_id_ctx.set(ctx.correlation_id)
        try:
            self._simulate_order(order_ts, ctx)
        finally:
            correlation_id_ctx.reset(token)

    def _simulate_order(self, order_ts: datetime, ctx: OpContext) -> None:
        gen, db = self.gen, self.db
        customer_id = self._customer_for(order_ts, ctx)

        lines = [(p, gen.quantity_for(p.price)) for p in gen.pick_products(self.products, gen.line_count())]
        for product, qty in lines:
            if product.stock_quantity < qty:
                product_service.restock_product(
                    db, product, gen.restock_quantity(), ctx=ctx, at=order_ts - timedelta(minutes=5)
                )

        order = order_service.create_order(
            db,
            customer_id=customer_id,
            items=[(p.product_id, qty) for p, qty in lines],
            ctx=ctx,
            discount_percent=gen.discount_percent(),
            order_ts=order_ts,
            lock_products=False,  # locked in load_reference_data
        )

        if gen.abandons_checkout():
            logger.info("checkout abandoned, order left pending", extra={"entity_id": str(order.order_id)})
            return

        # ---- payment (with an optional retry after a failure) ----
        pay_at = order_ts + timedelta(seconds=gen.seconds(20, 600))
        method = gen.payment_method()
        succeeded = not gen.payment_fails(method)
        payment_service.process_payment(
            db, order=order, method=method, succeed=succeeded, ctx=ctx, at=pay_at,
            failure_reason=None if succeeded else gen.failure_reason(method),
        )
        if not succeeded and gen.retries_payment():
            pay_at += timedelta(seconds=gen.seconds(60, 900))
            method = gen.retry_method(method)
            succeeded = not gen.retry_fails()
            payment_service.process_payment(
                db, order=order, method=method, succeed=succeeded, ctx=ctx, at=pay_at,
                failure_reason=None if succeeded else gen.failure_reason(method),
            )
        if not succeeded:
            payment_service.cancel_order(db, order, ctx=ctx, at=pay_at + timedelta(minutes=30), reason="payment_failed",
                                         products_locked=True)
            return

        # ---- fulfilment: only steps whose time has already passed are applied ----
        if gen.customer_cancels():
            cancel_at = pay_at + timedelta(seconds=gen.seconds(3600, 86400))
            if cancel_at <= self.now:
                payment_service.cancel_order(db, order, ctx=ctx, at=cancel_at, reason="customer_request",
                                             products_locked=True)
                return
        ship_at = pay_at + timedelta(seconds=gen.seconds(6 * 3600, 48 * 3600))
        if ship_at > self.now:
            return
        order_service.transition_order(db, order, OrderStatus.SHIPPED, ctx=ctx, at=ship_at)
        deliver_at = ship_at + timedelta(seconds=gen.seconds(24 * 3600, 6 * 86400))
        if deliver_at > self.now:
            return
        order_service.transition_order(db, order, OrderStatus.DELIVERED, ctx=ctx, at=deliver_at)


def _batch_summary(db: Session, batch_id: str) -> dict[str, Any]:
    def grouped(column, *where) -> dict[str, int]:
        rows = db.execute(select(column, func.count()).where(*where).group_by(column).order_by(column)).all()
        return {str(k): int(v) for k, v in rows}

    in_batch_orders = select(Order.order_id).where(Order.batch_id == batch_id)
    orders_by_status = grouped(Order.status, Order.batch_id == batch_id)
    payments_by_status = grouped(Payment.payment_status, Payment.batch_id == batch_id)
    events_by_type = grouped(OutboxEvent.event_type, OutboxEvent.batch_id == batch_id)
    gross = db.scalar(
        select(func.coalesce(func.sum(Order.total_amount), 0)).where(
            Order.batch_id == batch_id,
            Order.status.in_([s.value for s in (OrderStatus.CONFIRMED, OrderStatus.SHIPPED, OrderStatus.DELIVERED)]),
        )
    )
    return {
        "customers_created": db.scalar(select(func.count()).where(Customer.batch_id == batch_id)),
        "orders_created": sum(orders_by_status.values()),
        "order_items_created": db.scalar(
            select(func.count()).select_from(OrderItem).where(OrderItem.order_id.in_(in_batch_orders))
        ),
        "payments_created": sum(payments_by_status.values()),
        "events_generated": sum(events_by_type.values()),
        "distinct_customers_ordering": db.scalar(
            select(func.count(func.distinct(Order.customer_id))).where(Order.batch_id == batch_id)
        ),
        "orders_by_status": orders_by_status,
        "payments_by_status": payments_by_status,
        "events_by_type": events_by_type,
        "net_revenue": str(gross),
        "currency": get_settings().default_currency,
    }


def run_simulation(db: Session, *, count: int, seed: int | None = None, days_back: int = 30) -> SimulationResult:
    started_at = utcnow()
    t0 = time.perf_counter()
    batch_id = uuid.uuid4().hex[:12]
    effective_seed = seed if seed is not None else secrets.randbits(31)
    rng = random.Random(effective_seed)

    collector = BatchLogCollector(batch_id)
    root = logging.getLogger()
    root.addHandler(collector)
    batch_token = batch_id_ctx.set(batch_id)
    try:
        logger.info(
            "simulation batch started",
            extra={"requested_count": count, "seed": effective_seed, "days_back": days_back},
        )
        try:
            db.add(
                SimulationBatch(
                    batch_id=batch_id,
                    batch_type=BatchType.SIMULATION.value,
                    status=BatchStatus.RUNNING.value,
                    requested_count=count,
                    seed=effective_seed,
                    days_back=days_back,
                    started_at=started_at,
                )
            )
            db.flush()
            sim = _Simulator(db, batch_id, rng, started_at, days_back)
            sim.load_reference_data()
            for order_ts in sim.order_timestamps(count):
                sim.simulate_order(order_ts)
            db.flush()
            summary = _batch_summary(db, batch_id)
            db.get(SimulationBatch, batch_id).summary = summary
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("simulation batch failed; transaction rolled back")
            raise
        logger.info(
            "simulation batch committed",
            extra={k: v for k, v in summary.items() if isinstance(v, int)},
        )

        # Export after commit so files only ever contain committed data.
        try:
            files = export_service.export_batch(db, batch_id, log_lines=collector.lines)
            batch = db.get(SimulationBatch, batch_id)
            batch.status = BatchStatus.COMPLETED.value
            batch.completed_at = utcnow()
            batch.output_files = {"files": files}
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception("batch export failed")
            batch = db.get(SimulationBatch, batch_id)
            batch.status = BatchStatus.EXPORT_FAILED.value
            batch.error = str(exc)[:2000]
            db.commit()
            raise

        duration = round(time.perf_counter() - t0, 3)
        logger.info("simulation batch completed", extra={"duration_seconds": duration, "files_written": len(files)})
        return SimulationResult(
            batch_id=batch_id,
            seed=effective_seed,
            status=BatchStatus.COMPLETED.value,
            started_at=started_at,
            duration_seconds=duration,
            summary={**summary, "invoices_generated": sum(1 for f in files if "/invoices/" in f)},
            files=files,
        )
    finally:
        batch_id_ctx.reset(batch_token)
        root.removeHandler(collector)
