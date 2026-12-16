from __future__ import annotations

import logging
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ConflictError
from app.core.utils import OpContext, money, utcnow
from app.generators.catalog import SEED_PRODUCTS
from app.models import EventType, Product
from app.services.events import record_event
from app.services.pagination import paginate

logger = logging.getLogger(__name__)


def create_product(
    db: Session,
    *,
    name: str,
    category: str,
    description: str,
    price: Decimal,
    stock_quantity: int,
    ctx: OpContext,
    currency: str | None = None,
    sku: str | None = None,
    created_at: datetime | None = None,
) -> Product:
    sku = (sku or f"{category[:3].upper()}-{uuid.uuid4().hex[:8].upper()}").strip().upper()
    if db.scalar(select(Product.product_id).where(Product.sku == sku)) is not None:
        raise ConflictError("product_sku_exists", f"A product with SKU {sku} already exists")

    product = Product(
        product_id=uuid.uuid4(),
        sku=sku,
        name=name.strip(),
        category=category.strip(),
        description=description.strip(),
        price=money(price),
        currency=(currency or get_settings().default_currency).upper(),
        stock_quantity=stock_quantity,
        created_at=created_at or utcnow(),
    )
    db.add(product)
    record_event(
        db,
        event_type=EventType.PRODUCT_CREATED,
        aggregate_type="product",
        entity_id=product.product_id,
        payload={
            "product_id": product.product_id,
            "sku": product.sku,
            "name": product.name,
            "category": product.category,
            "price": product.price,
            "currency": product.currency,
            "stock_quantity": product.stock_quantity,
        },
        ctx=ctx,
        occurred_at=product.created_at,
    )
    logger.info(
        "product created",
        extra={"event_type": EventType.PRODUCT_CREATED.value, "entity_id": str(product.product_id), "sku": product.sku},
    )
    return product


def restock_product(db: Session, product: Product, quantity: int, *, ctx: OpContext, at: datetime | None = None) -> None:
    before = product.stock_quantity
    product.stock_quantity += quantity
    record_event(
        db,
        event_type=EventType.PRODUCT_RESTOCKED,
        aggregate_type="product",
        entity_id=product.product_id,
        payload={
            "product_id": product.product_id,
            "sku": product.sku,
            "quantity_added": quantity,
            "stock_before": before,
            "stock_after": product.stock_quantity,
        },
        ctx=ctx,
        occurred_at=at,
    )
    logger.info(
        "product restocked",
        extra={
            "event_type": EventType.PRODUCT_RESTOCKED.value,
            "entity_id": str(product.product_id),
            "sku": product.sku,
            "quantity_added": quantity,
        },
    )


def list_products(
    db: Session,
    *,
    limit: int,
    offset: int,
    category: str | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    in_stock: bool | None = None,
    search: str | None = None,
) -> tuple[list[Product], int]:
    stmt = select(Product)
    if category:
        stmt = stmt.where(Product.category.ilike(category))
    if min_price is not None:
        stmt = stmt.where(Product.price >= min_price)
    if max_price is not None:
        stmt = stmt.where(Product.price <= max_price)
    if in_stock is True:
        stmt = stmt.where(Product.stock_quantity > 0)
    elif in_stock is False:
        stmt = stmt.where(Product.stock_quantity == 0)
    if search:
        stmt = stmt.where(Product.name.ilike(f"%{search}%"))
    return paginate(db, stmt, [Product.category, Product.sku], limit, offset)


def seed_catalog(db: Session) -> int:
    """Insert the initial catalogue. Idempotent: existing SKUs are skipped. Returns rows inserted."""
    existing = set(db.scalars(select(Product.sku)))
    ctx = OpContext.new()
    inserted = 0
    for item in SEED_PRODUCTS:
        if item["sku"] in existing:
            continue
        create_product(db, ctx=ctx, **item)
        inserted += 1
    logger.info("product catalogue seeded", extra={"products_inserted": inserted, "products_total": len(SEED_PRODUCTS)})
    return inserted
