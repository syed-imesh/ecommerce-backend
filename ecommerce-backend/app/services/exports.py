"""Collects an export batch's records from PostgreSQL, writes local files and records the upload manifest.

Batch membership:
  * customers / orders / payments / outbox events carry the batch_id they were exported with
    (simulation rows get it when created; API-created rows get it when an api_activity batch
    picks them up);
  * order items belong to the batch of their order; the customers file also repeats every
    customer referenced by the batch's orders;
  * products are catalogue data: each product goes out once, in the first batch after it was
    created (products.exported_batch_id), plus a one-off full catalogue_snapshot batch;
  * an invoice is issued for every successful (or later refunded) payment in the batch.
Exported outbox events are marked published (published_at), as an outbox relay would do.

Every file written is recorded in export_files in the same transaction that completes the
batch; the S3 uploader works only from that manifest.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import String, cast, exists, false, func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.errors import ConflictError
from app.core.logging import batch_id_ctx
from app.core.utils import iso_utc, to_jsonable, utcnow
from app.exporters.landing_zone import LANDING
from app.exporters.local_exporter import LocalFileExporter
from app.exporters.models import BatchExport, ExportedFile, InvoiceDocument, InvoiceLine
from app.models import (
    BatchStatus,
    BatchType,
    Customer,
    EventType,
    ExclusionEntity,
    ExportExclusion,
    ExportFile,
    ExportStatus,
    Order,
    OrderItem,
    OutboxEvent,
    Payment,
    PaymentStatus,
    Product,
    SimulationBatch,
)

logger = logging.getLogger(__name__)

INVOICE_PAYMENT_STATUSES = (PaymentStatus.SUCCEEDED.value, PaymentStatus.REFUNDED.value)
PRODUCTS_UNEXPORTED, PRODUCTS_ALL, PRODUCTS_NONE = "unexported", "all", "none"


def get_exporter() -> LocalFileExporter:
    return LocalFileExporter(get_settings().generated_data_dir)


# ---- collection ----------------------------------------------------------------------------
def _invoice_for(payment: Payment) -> InvoiceDocument:
    order = payment.order
    return InvoiceDocument(
        invoice_number=f"INV-{payment.payment_ts:%Y%m%d}-{order.order_id.hex[:10].upper()}",
        issued_at=payment.payment_ts,
        order_id=str(order.order_id),
        order_ts=order.order_ts,
        order_status=order.status,
        customer_id=str(order.customer_id),
        customer_name=order.customer.full_name,
        city=order.customer.city,
        country=order.customer.country,
        currency=order.currency,
        subtotal=order.subtotal,
        discount=order.discount,
        tax=order.tax,
        tax_rate=get_settings().tax_rate,
        total_amount=order.total_amount,
        payment_method=payment.payment_method,
        payment_status=payment.payment_status,
        transaction_reference=payment.transaction_reference,
        payment_ts=payment.payment_ts,
        lines=[
            InvoiceLine(
                line_number=i.line_number,
                sku=i.product.sku,
                product_name=i.product.name,
                quantity=i.quantity,
                unit_price=i.unit_price,
                item_total=i.item_total,
            )
            for i in order.items
        ],
    )


def collect_batch(
    db: Session, batch_id: str, log_lines: list[str], *, products_mode: str = PRODUCTS_UNEXPORTED
) -> tuple[BatchExport, list[Product], list[OutboxEvent]]:
    batch = db.get(SimulationBatch, batch_id)
    if batch is None:
        raise ValueError(f"Unknown batch {batch_id}")

    # Customers created in this batch AND every customer its orders reference, so each exported
    # batch is self-contained for the lakehouse (customer rows never change, so repeats are identical).
    referenced = select(Order.customer_id).where(Order.batch_id == batch_id)
    customers = list(
        db.scalars(
            select(Customer)
            .where(or_(Customer.batch_id == batch_id, Customer.customer_id.in_(referenced)))
            .order_by(Customer.registered_at, Customer.customer_id)
        )
    )
    if products_mode == PRODUCTS_ALL:
        products_stmt = select(Product)
    elif products_mode == PRODUCTS_UNEXPORTED:
        products_stmt = select(Product).where(Product.exported_batch_id.is_(None))
    else:
        products_stmt = select(Product).where(false())
    products = list(db.scalars(products_stmt.order_by(Product.sku).with_for_update()))
    orders = list(
        db.scalars(
            select(Order)
            .where(Order.batch_id == batch_id)
            .options(selectinload(Order.items))
            .order_by(Order.order_ts, Order.order_id)
        )
    )
    payments = list(
        db.scalars(
            select(Payment)
            .where(Payment.batch_id == batch_id)
            .options(
                selectinload(Payment.order).selectinload(Order.items).selectinload(OrderItem.product),
                selectinload(Payment.order).selectinload(Order.customer),
            )
            .order_by(Payment.payment_ts, Payment.payment_id)
        )
    )
    events = list(
        db.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.batch_id == batch_id)
            .order_by(OutboxEvent.event_ts, OutboxEvent.sequence_no)
        )
    )

    export = BatchExport(batch_id=batch_id, started_at=batch.started_at, log_lines=list(log_lines))
    export.customers = [
        {
            "customer_id": c.customer_id, "first_name": c.first_name, "last_name": c.last_name, "email": c.email,
            "phone": c.phone, "city": c.city, "country": c.country, "registered_at": iso_utc(c.registered_at),
            "batch_id": batch_id,
        }
        for c in customers
    ]
    export.products = [
        {
            "product_id": p.product_id, "sku": p.sku, "name": p.name, "category": p.category,
            "description": p.description, "price": p.price, "currency": p.currency,
            "stock_quantity": p.stock_quantity, "created_at": iso_utc(p.created_at), "batch_id": batch_id,
        }
        for p in products
    ]
    for o in orders:
        export.orders.append(
            {
                "order_id": o.order_id, "customer_id": o.customer_id, "order_ts": iso_utc(o.order_ts),
                "status": o.status, "subtotal": o.subtotal, "discount": o.discount, "tax": o.tax,
                "total_amount": o.total_amount, "currency": o.currency, "correlation_id": o.correlation_id,
                "batch_id": batch_id,
            }
        )
        export.order_items += [
            {
                "order_item_id": i.order_item_id, "order_id": o.order_id, "line_number": i.line_number,
                "product_id": i.product_id, "quantity": i.quantity, "unit_price": i.unit_price,
                "item_total": i.item_total, "batch_id": batch_id,
            }
            for i in o.items
        ]
    export.payments = [
        {
            "payment_id": p.payment_id, "order_id": p.order_id, "payment_method": p.payment_method,
            "payment_status": p.payment_status, "amount": p.amount, "currency": p.currency,
            "transaction_reference": p.transaction_reference, "failure_reason": p.failure_reason,
            "payment_ts": iso_utc(p.payment_ts), "batch_id": batch_id,
        }
        for p in payments
    ]
    export.invoices = [_invoice_for(p) for p in payments if p.payment_status in INVOICE_PAYMENT_STATUSES]
    export.events = [
        {
            "event_id": str(e.event_id),
            "event_type": e.event_type,
            "schema_version": e.schema_version,
            "aggregate_type": e.aggregate_type,
            "entity_id": e.entity_id,
            "event_timestamp": iso_utc(e.event_ts),
            "correlation_id": e.correlation_id,
            "batch_id": e.batch_id,
            "sequence_no": e.sequence_no,
            "payload": to_jsonable(e.payload),
        }
        for e in events
    ]
    return export, products, events


# ---- manifest ------------------------------------------------------------------------------
def record_manifest(db: Session, batch_id: str, files: list[ExportedFile]) -> int:
    """Add one export_files row per file. Pending only if S3 export is enabled right now."""
    enabled = get_settings().s3_export_enabled
    for f in files:
        db.add(
            ExportFile(
                file_id=uuid.uuid4(),
                batch_id=batch_id,
                dataset=f.dataset,
                local_path=f.relative_path,
                s3_key=f.s3_key,
                upload_order=LANDING[f.dataset].upload_order,
                size_bytes=f.size_bytes,
                sha256=f.sha256,
                status=(ExportStatus.PENDING if enabled else ExportStatus.EXCLUDED).value,
                attempts=0,
                note=None if enabled else "S3 export was disabled when this batch was exported",
            )
        )
    return len(files)


def export_batch(
    db: Session, batch_id: str, *, log_lines: list[str], products_mode: str = PRODUCTS_UNEXPORTED
) -> list[str]:
    """Write the batch's files, record the manifest and mark products/events exported. Caller commits."""
    export, products, events = collect_batch(db, batch_id, log_lines, products_mode=products_mode)
    exporter = get_exporter()
    files = exporter.export(export)
    try:
        now = utcnow()
        for product in products:
            if product.exported_batch_id is None:
                product.exported_batch_id = batch_id
        for event in events:
            event.published_at = now
        record_manifest(db, batch_id, files)
        db.flush()
    except Exception:
        for f in files:  # keep disk and manifest consistent
            f.path.unlink(missing_ok=True)
        raise
    return [f.relative_path for f in files]


# ---- API activity batches -------------------------------------------------------------------
def not_excluded(entity_type: ExclusionEntity, id_column) -> Any:
    return ~exists().where(
        ExportExclusion.entity_type == entity_type.value,
        ExportExclusion.entity_id == cast(id_column, String),
    )


def pending_activity_counts(db: Session) -> dict[str, int]:
    def count(model, *where) -> int:
        return db.scalar(select(func.count()).select_from(model).where(*where)) or 0

    return {
        "customers": count(Customer, Customer.batch_id.is_(None),
                           not_excluded(ExclusionEntity.CUSTOMER, Customer.customer_id)),
        "orders": count(Order, Order.batch_id.is_(None), not_excluded(ExclusionEntity.ORDER, Order.order_id)),
        "payments": count(Payment, Payment.batch_id.is_(None),
                          not_excluded(ExclusionEntity.PAYMENT, Payment.payment_id)),
        "events": count(OutboxEvent, OutboxEvent.batch_id.is_(None), OutboxEvent.published_at.is_(None),
                        not_excluded(ExclusionEntity.EVENT, OutboxEvent.event_id)),
        "products": count(Product, Product.exported_batch_id.is_(None)),
    }


def run_activity_export(db: Session) -> dict[str, Any] | None:
    """Batch records created through individual API calls into one export batch.

    Assignment, file writing and the manifest happen in ONE transaction: if anything fails the
    assignment rolls back and the records are picked up by the next run.
    Returns a summary, or None when there was nothing to export.
    """
    pending = pending_activity_counts(db)
    if not any(pending.values()):
        db.rollback()
        return None

    batch_id = uuid.uuid4().hex[:12]
    token = batch_id_ctx.set(batch_id)
    try:
        started_at = utcnow()
        db.add(
            SimulationBatch(
                batch_id=batch_id,
                batch_type=BatchType.API_ACTIVITY.value,
                status=BatchStatus.RUNNING.value,
                requested_count=0,
                started_at=started_at,
            )
        )
        db.flush()
        assigned = {
            "customers": db.execute(
                update(Customer)
                .where(Customer.batch_id.is_(None), not_excluded(ExclusionEntity.CUSTOMER, Customer.customer_id))
                .values(batch_id=batch_id)
                .execution_options(synchronize_session=False)
            ).rowcount,
            "orders": db.execute(
                update(Order)
                .where(Order.batch_id.is_(None), not_excluded(ExclusionEntity.ORDER, Order.order_id))
                .values(batch_id=batch_id)
                .execution_options(synchronize_session=False)
            ).rowcount,
            "payments": db.execute(
                update(Payment)
                .where(Payment.batch_id.is_(None), not_excluded(ExclusionEntity.PAYMENT, Payment.payment_id))
                .values(batch_id=batch_id)
                .execution_options(synchronize_session=False)
            ).rowcount,
            "events": db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.batch_id.is_(None),
                    OutboxEvent.published_at.is_(None),
                    not_excluded(ExclusionEntity.EVENT, OutboxEvent.event_id),
                )
                .values(batch_id=batch_id)
                .execution_options(synchronize_session=False)
            ).rowcount,
        }
        db.expire_all()
        files = export_batch(db, batch_id, log_lines=[], products_mode=PRODUCTS_UNEXPORTED)
        summary = {**assigned, "files": len(files)}
        batch = db.get(SimulationBatch, batch_id)
        batch.requested_count = assigned["orders"]
        batch.summary = summary
        batch.output_files = {"files": files}
        batch.status = BatchStatus.COMPLETED.value
        batch.completed_at = utcnow()
        db.commit()
        logger.info("api activity batch exported", extra=dict(summary))
        return {"batch_id": batch_id, **summary}
    except Exception:
        db.rollback()
        logger.exception("api activity export failed; assignment rolled back")
        raise
    finally:
        batch_id_ctx.reset(token)


# ---- one-off product catalogue snapshot -------------------------------------------------------
def run_catalog_snapshot(db: Session, *, force: bool = False) -> dict[str, Any]:
    existing = db.scalar(
        select(SimulationBatch.batch_id).where(
            SimulationBatch.batch_type == BatchType.CATALOG_SNAPSHOT.value,
            SimulationBatch.status == BatchStatus.COMPLETED.value,
        )
    )
    if existing and not force:
        raise ConflictError("catalog_snapshot_exists", f"A catalogue snapshot already exists (batch {existing})")
    batch_id = uuid.uuid4().hex[:12]
    token = batch_id_ctx.set(batch_id)
    try:
        db.add(
            SimulationBatch(
                batch_id=batch_id,
                batch_type=BatchType.CATALOG_SNAPSHOT.value,
                status=BatchStatus.RUNNING.value,
                requested_count=0,
                started_at=utcnow(),
            )
        )
        db.flush()
        files = export_batch(db, batch_id, log_lines=[], products_mode=PRODUCTS_ALL)
        product_count = db.scalar(select(func.count()).select_from(Product)) or 0
        batch = db.get(SimulationBatch, batch_id)
        batch.summary = {"products": product_count, "files": len(files)}
        batch.output_files = {"files": files}
        batch.status = BatchStatus.COMPLETED.value
        batch.completed_at = utcnow()
        db.commit()
        logger.info("catalogue snapshot exported", extra={"products": product_count})
        return {"batch_id": batch_id, "products": product_count, "files": files}
    except Exception:
        db.rollback()
        raise
    finally:
        batch_id_ctx.reset(token)


# ---- baseline exclusions (one-off, at S3 cut-over) ---------------------------------------------
REASON_PRODUCT_SEED = "product_seed_event"
REASON_PRE_S3_API_TEST = "pre_s3_api_test_record"


def baseline_exclusion_candidates(db: Session) -> list[dict[str, str]]:
    """Every record that an API-activity batch would pick up right now, classified."""
    rows: list[dict[str, str]] = []
    for c in db.scalars(select(Customer.customer_id).where(
            Customer.batch_id.is_(None), not_excluded(ExclusionEntity.CUSTOMER, Customer.customer_id))):
        rows.append({"entity_type": "customer", "entity_id": str(c), "reason": REASON_PRE_S3_API_TEST})
    for o in db.scalars(select(Order.order_id).where(
            Order.batch_id.is_(None), not_excluded(ExclusionEntity.ORDER, Order.order_id))):
        rows.append({"entity_type": "order", "entity_id": str(o), "reason": REASON_PRE_S3_API_TEST})
    for p in db.scalars(select(Payment.payment_id).where(
            Payment.batch_id.is_(None), not_excluded(ExclusionEntity.PAYMENT, Payment.payment_id))):
        rows.append({"entity_type": "payment", "entity_id": str(p), "reason": REASON_PRE_S3_API_TEST})
    for event_id, event_type in db.execute(
        select(OutboxEvent.event_id, OutboxEvent.event_type)
        .where(OutboxEvent.batch_id.is_(None), OutboxEvent.published_at.is_(None),
               not_excluded(ExclusionEntity.EVENT, OutboxEvent.event_id))
        .order_by(OutboxEvent.sequence_no)
    ):
        reason = REASON_PRODUCT_SEED if event_type == EventType.PRODUCT_CREATED.value else REASON_PRE_S3_API_TEST
        rows.append({"entity_type": "event", "entity_id": str(event_id), "reason": reason,
                     "event_type": event_type})
    return rows


def apply_baseline_exclusions(db: Session, rows: list[dict[str, str]], note: str) -> int:
    for r in rows:
        db.merge(ExportExclusion(entity_type=r["entity_type"], entity_id=r["entity_id"], reason=r["reason"],
                                 note=note))
    db.flush()
    return len(rows)
