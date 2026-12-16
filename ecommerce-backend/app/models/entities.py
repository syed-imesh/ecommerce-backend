"""SQLAlchemy ORM models for the e-commerce domain, the transactional outbox and simulation batches."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import (
    BatchStatus,
    BatchType,
    ExclusionEntity,
    ExportStatus,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
    sql_in,
)

BATCH_FK = "simulation_batches.batch_id"


class SimulationBatch(Base):
    """One export batch: a simulation run, a batch of API activity, or a catalogue snapshot."""

    __tablename__ = "simulation_batches"
    __table_args__ = (
        CheckConstraint(sql_in("status", BatchStatus), name="status_valid"),
        CheckConstraint(sql_in("batch_type", BatchType), name="batch_type_valid"),
        CheckConstraint("requested_count >= 0", name="requested_count_non_negative"),
    )

    batch_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    batch_type: Mapped[str] = mapped_column(String(20), server_default=BatchType.SIMULATION.value)
    status: Mapped[str] = mapped_column(String(20))
    requested_count: Mapped[int] = mapped_column(Integer)
    seed: Mapped[int | None] = mapped_column(BigInteger)
    days_back: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime]
    completed_at: Mapped[datetime | None]
    summary: Mapped[dict[str, Any] | None]
    output_files: Mapped[dict[str, Any] | None]
    error: Mapped[str | None] = mapped_column(Text)


class Customer(Base):
    __tablename__ = "customers"

    customer_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True)
    phone: Mapped[str] = mapped_column(String(20))
    city: Mapped[str] = mapped_column(String(100))
    country: Mapped[str] = mapped_column(String(100))
    registered_at: Mapped[datetime] = mapped_column(index=True)
    batch_id: Mapped[str | None] = mapped_column(String(32), ForeignKey(BATCH_FK), index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    orders: Mapped[list[Order]] = relationship(back_populates="customer")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price > 0", name="price_positive"),
        CheckConstraint("stock_quantity >= 0", name="stock_non_negative"),
        CheckConstraint("char_length(currency) = 3", name="currency_format"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    sku: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(50), index=True)
    description: Mapped[str] = mapped_column(Text)
    price: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    stock_quantity: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    exported_batch_id: Mapped[str | None] = mapped_column(String(32), ForeignKey(BATCH_FK), index=True)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(sql_in("status", OrderStatus), name="status_valid"),
        CheckConstraint(
            "subtotal >= 0 AND discount >= 0 AND tax >= 0 AND total_amount >= 0", name="amounts_non_negative"
        ),
        CheckConstraint("discount <= subtotal", name="discount_within_subtotal"),
        CheckConstraint("total_amount = subtotal - discount + tax", name="total_consistent"),
        CheckConstraint("char_length(currency) = 3", name="currency_format"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    order_ts: Mapped[datetime] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    subtotal: Mapped[Decimal]
    discount: Mapped[Decimal]
    tax: Mapped[Decimal]
    total_amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    correlation_id: Mapped[str] = mapped_column(String(64))
    batch_id: Mapped[str | None] = mapped_column(String(32), ForeignKey(BATCH_FK), index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    customer: Mapped[Customer] = relationship(back_populates="orders")
    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OrderItem.line_number"
    )
    payments: Mapped[list[Payment]] = relationship(back_populates="order", order_by="Payment.payment_ts")


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("order_id", "product_id", name="uq_order_items_order_product"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        CheckConstraint("item_total = quantity * unit_price", name="item_total_consistent"),
        CheckConstraint("line_number > 0", name="line_number_positive"),
    )

    order_item_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.order_id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.product_id"), index=True)
    line_number: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal]
    item_total: Mapped[Decimal]

    order: Mapped[Order] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()

    @property
    def sku(self) -> str:
        return self.product.sku

    @property
    def product_name(self) -> str:
        return self.product.name


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(sql_in("payment_method", PaymentMethod), name="method_valid"),
        CheckConstraint(sql_in("payment_status", PaymentStatus), name="status_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "(payment_status = 'failed') = (failure_reason IS NOT NULL)", name="failure_reason_matches_status"
        ),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.order_id"), index=True)
    payment_method: Mapped[str] = mapped_column(String(20))
    payment_status: Mapped[str] = mapped_column(String(20), index=True)
    amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    transaction_reference: Mapped[str] = mapped_column(String(40), unique=True)
    failure_reason: Mapped[str | None] = mapped_column(String(64))
    payment_ts: Mapped[datetime] = mapped_column(index=True)
    batch_id: Mapped[str | None] = mapped_column(String(32), ForeignKey(BATCH_FK), index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    order: Mapped[Order] = relationship(back_populates="payments")


class OutboxEvent(Base):
    """Transactional outbox: written in the same DB transaction as the business change."""

    __tablename__ = "outbox_events"

    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    sequence_no: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    aggregate_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    event_ts: Mapped[datetime] = mapped_column(index=True)
    payload: Mapped[dict[str, Any]]
    schema_version: Mapped[str] = mapped_column(String(10))
    correlation_id: Mapped[str] = mapped_column(String(64), index=True)
    batch_id: Mapped[str | None] = mapped_column(String(32), ForeignKey(BATCH_FK), index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(index=True)


class ExportFile(Base):
    """Upload manifest: one row per locally exported file, written in the batch's completing transaction.

    The S3 uploader works exclusively from this table, so files written before the manifest
    existed (or never recorded here) are never uploaded.
    """

    __tablename__ = "export_files"
    __table_args__ = (
        CheckConstraint(sql_in("status", ExportStatus), name="status_valid"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    batch_id: Mapped[str] = mapped_column(String(32), ForeignKey(BATCH_FK), index=True)
    dataset: Mapped[str] = mapped_column(String(32))
    local_path: Mapped[str] = mapped_column(String(512), unique=True)
    s3_key: Mapped[str] = mapped_column(String(512), unique=True)
    upload_order: Mapped[int] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(String(128))
    uploaded_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ExportExclusion(Base):
    """Records deliberately kept out of API-activity export batches. The records themselves are untouched."""

    __tablename__ = "export_exclusions"
    __table_args__ = (CheckConstraint(sql_in("entity_type", ExclusionEntity), name="entity_type_valid"),)

    entity_type: Mapped[str] = mapped_column(String(16), primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    reason: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    excluded_at: Mapped[datetime] = mapped_column(server_default=func.now())
