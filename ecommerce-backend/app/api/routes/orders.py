import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import request_context
from app.database.session import get_db
from app.models import OrderStatus
from app.schemas.common import ErrorResponse, Page
from app.schemas.entities import OrderCreate, OrderDetail, OrderRead
from app.services import orders as order_service

router = APIRouter(prefix="/orders", tags=["orders"])

_ERRORS = {404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}


@router.post("", response_model=OrderDetail, status_code=201, responses=_ERRORS)
def create_order(body: OrderCreate, db: Session = Depends(get_db)):
    order = order_service.create_order(
        db,
        customer_id=body.customer_id,
        items=[(i.product_id, i.quantity) for i in body.items],
        discount_amount=body.discount_amount,
        currency=body.currency,
        ctx=request_context(),
    )
    db.commit()
    return order_service.get_order(db, order.order_id)


@router.get("", response_model=Page[OrderRead])
def list_orders(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    status: OrderStatus | None = None,
    customer_id: uuid.UUID | None = None,
    batch_id: str | None = None,
    from_ts: datetime | None = Query(None, description="Inclusive lower bound on order_ts (ISO 8601)"),
    to_ts: datetime | None = Query(None, description="Exclusive upper bound on order_ts (ISO 8601)"),
    db: Session = Depends(get_db),
):
    items, total = order_service.list_orders(
        db, limit=limit, offset=offset, status=status, customer_id=customer_id,
        batch_id=batch_id, from_ts=from_ts, to_ts=to_ts,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/{order_id}", response_model=OrderDetail, responses={404: {"model": ErrorResponse}})
def get_order(order_id: uuid.UUID, db: Session = Depends(get_db)):
    return order_service.get_order(db, order_id)
