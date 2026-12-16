from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Customer,
    ExportExclusion,
    ExportFile,
    Order,
    OrderItem,
    OrderStatus,
    OutboxEvent,
    Payment,
    Product,
    SimulationBatch,
)

REVENUE_STATUSES = [OrderStatus.CONFIRMED.value, OrderStatus.SHIPPED.value, OrderStatus.DELIVERED.value]


def _count(db: Session, model) -> int:
    return db.scalar(select(func.count()).select_from(model)) or 0


def _grouped(db: Session, column) -> dict[str, int]:
    return {str(k): int(v) for k, v in db.execute(select(column, func.count()).group_by(column).order_by(column))}


def get_stats(db: Session) -> dict[str, Any]:
    revenue, avg_value = db.execute(
        select(func.coalesce(func.sum(Order.total_amount), 0), func.coalesce(func.avg(Order.total_amount), 0)).where(
            Order.status.in_(REVENUE_STATUSES)
        )
    ).one()
    repeat_customers = db.scalar(
        select(func.count()).select_from(
            select(Order.customer_id).group_by(Order.customer_id).having(func.count() > 1).subquery()
        )
    )
    batches = db.scalars(select(SimulationBatch).order_by(SimulationBatch.started_at.desc()).limit(5))
    return {
        "counts": {
            "customers": _count(db, Customer),
            "products": _count(db, Product),
            "orders": _count(db, Order),
            "order_items": _count(db, OrderItem),
            "payments": _count(db, Payment),
            "events": _count(db, OutboxEvent),
            "unpublished_events": db.scalar(
                select(func.count()).select_from(OutboxEvent).where(OutboxEvent.published_at.is_(None))
            ),
            "simulation_batches": _count(db, SimulationBatch),
        },
        "orders_by_status": _grouped(db, Order.status),
        "payments_by_status": _grouped(db, Payment.payment_status),
        "payments_by_method": _grouped(db, Payment.payment_method),
        "events_by_type": _grouped(db, OutboxEvent.event_type),
        "products_by_category": _grouped(db, Product.category),
        "repeat_customers": repeat_customers or 0,
        "net_revenue": str(round(revenue, 2)),
        "average_order_value": str(round(avg_value, 2)),
        "currency": get_settings().default_currency,
        "s3_export": {
            "enabled": get_settings().s3_export_enabled,
            "files_by_status": _grouped(db, ExportFile.status),
            "exclusions_by_reason": _grouped(db, ExportExclusion.reason),
        },
        "recent_batches": [
            {
                "batch_id": b.batch_id,
                "batch_type": b.batch_type,
                "status": b.status,
                "requested_count": b.requested_count,
                "seed": b.seed,
                "started_at": b.started_at,
                "completed_at": b.completed_at,
                "files_written": len((b.output_files or {}).get("files", [])),
            }
            for b in batches
        ],
    }
