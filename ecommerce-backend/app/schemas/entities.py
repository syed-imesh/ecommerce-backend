"""Request/response schemas for customers, products, orders and payments.

Money values are serialized as decimal strings (e.g. "1499.00") to avoid float rounding.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from app.models import OrderStatus, PaymentMethod, PaymentStatus
from app.schemas.common import ORMModel

Money = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


# ---- customers -------------------------------------------------------------------------
class CustomerCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=100, examples=["Ananya"])
    last_name: str = Field(min_length=1, max_length=100, examples=["Iyer"])
    email: str = Field(max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", examples=["ananya.iyer@example.com"])
    phone: str = Field(pattern=r"^\+?[0-9][0-9 \-]{6,18}$", examples=["+919876543210"])
    city: str = Field(min_length=1, max_length=100, examples=["Bengaluru"])
    country: str = Field(default="India", min_length=1, max_length=100)


class CustomerRead(ORMModel):
    customer_id: uuid.UUID
    first_name: str
    last_name: str
    email: str
    phone: str
    city: str
    country: str
    registered_at: datetime
    batch_id: str | None


class CustomerSummary(ORMModel):
    customer_id: uuid.UUID
    first_name: str
    last_name: str
    city: str
    country: str


# ---- products --------------------------------------------------------------------------
class ProductCreate(BaseModel):
    sku: str | None = Field(default=None, min_length=3, max_length=32, pattern=r"^[A-Za-z0-9\-]+$")
    name: str = Field(min_length=1, max_length=200, examples=["Steel Lunch Box"])
    category: str = Field(min_length=1, max_length=50, examples=["Home & Kitchen"])
    description: str = Field(default="", max_length=2000)
    price: Money = Field(gt=0, examples=["749.00"])
    currency: Currency = "INR"
    stock_quantity: int = Field(ge=0, le=1_000_000, examples=[250])


class ProductRead(ORMModel):
    product_id: uuid.UUID
    sku: str
    name: str
    category: str
    description: str
    price: Decimal
    currency: str
    stock_quantity: int
    created_at: datetime


# ---- orders ----------------------------------------------------------------------------
class OrderItemCreate(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(ge=1, le=100)


class OrderCreate(BaseModel):
    customer_id: uuid.UUID
    items: list[OrderItemCreate] = Field(min_length=1, max_length=20)
    discount_amount: Money = Field(default=Decimal("0.00"), ge=0)
    currency: Currency = "INR"

    @field_validator("items")
    @classmethod
    def unique_products(cls, items: list[OrderItemCreate]) -> list[OrderItemCreate]:
        ids = [i.product_id for i in items]
        if len(ids) != len(set(ids)):
            raise ValueError("each product_id may appear only once per order")
        return items


class OrderItemRead(ORMModel):
    order_item_id: uuid.UUID
    line_number: int
    product_id: uuid.UUID
    quantity: int
    unit_price: Decimal
    item_total: Decimal


class OrderItemDetail(OrderItemRead):
    sku: str
    product_name: str


class PaymentRead(ORMModel):
    payment_id: uuid.UUID
    order_id: uuid.UUID
    payment_method: PaymentMethod
    payment_status: PaymentStatus
    amount: Decimal
    currency: str
    transaction_reference: str
    failure_reason: str | None
    payment_ts: datetime


class OrderRead(ORMModel):
    order_id: uuid.UUID
    customer_id: uuid.UUID
    order_ts: datetime
    status: OrderStatus
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    total_amount: Decimal
    currency: str
    correlation_id: str
    batch_id: str | None
    items: list[OrderItemRead]


class OrderDetail(OrderRead):
    items: list[OrderItemDetail]  # type: ignore[assignment]
    payments: list[PaymentRead]
    customer: CustomerSummary


# ---- payments --------------------------------------------------------------------------
class PaymentCreate(BaseModel):
    order_id: uuid.UUID
    payment_method: PaymentMethod = PaymentMethod.UPI
    outcome: Literal["success", "failure", "random"] = Field(
        default="random",
        description="Force the simulated gateway result, or let it fail at the configured failure rate.",
    )


class PaymentResult(BaseModel):
    payment: PaymentRead
    order_status: OrderStatus


# ---- simulation ------------------------------------------------------------------------
class SimulationRequest(BaseModel):
    count: int = Field(ge=1, description="Number of orders to generate", examples=[100])
    seed: int | None = Field(default=None, ge=0, le=2**63 - 1, description="Random seed for reproducible choices")
    days_back: int = Field(default=30, ge=1, le=365, description="Spread order timestamps over the last N days")


class SimulationResponse(BaseModel):
    batch_id: str
    seed: int
    status: str
    started_at: datetime
    duration_seconds: float
    summary: dict
    files: list[str]
