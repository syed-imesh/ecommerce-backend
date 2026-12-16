from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import request_context
from app.database.session import get_db
from app.schemas.common import ErrorResponse, Page
from app.schemas.entities import ProductCreate, ProductRead
from app.services import products as product_service

router = APIRouter(prefix="/products", tags=["products"])


@router.post("", response_model=ProductRead, status_code=201, responses={409: {"model": ErrorResponse}})
def create_product(body: ProductCreate, db: Session = Depends(get_db)):
    product = product_service.create_product(db, **body.model_dump(), ctx=request_context())
    db.commit()
    return product


@router.get("", response_model=Page[ProductRead])
def list_products(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    category: str | None = None,
    min_price: Decimal | None = Query(None, ge=0),
    max_price: Decimal | None = Query(None, ge=0),
    in_stock: bool | None = None,
    search: str | None = Query(None, max_length=100, description="Case-insensitive match on product name"),
    db: Session = Depends(get_db),
):
    items, total = product_service.list_products(
        db, limit=limit, offset=offset, category=category, min_price=min_price,
        max_price=max_price, in_stock=in_stock, search=search,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}
