from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import request_context
from app.database.session import get_db
from app.schemas.common import ErrorResponse, Page
from app.schemas.entities import CustomerCreate, CustomerRead
from app.services import customers as customer_service

router = APIRouter(prefix="/customers", tags=["customers"])


@router.post("", response_model=CustomerRead, status_code=201, responses={409: {"model": ErrorResponse}})
def create_customer(body: CustomerCreate, db: Session = Depends(get_db)):
    customer = customer_service.create_customer(db, **body.model_dump(), ctx=request_context())
    db.commit()
    return customer


@router.get("", response_model=Page[CustomerRead])
def list_customers(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    country: str | None = None,
    city: str | None = None,
    email: str | None = None,
    batch_id: str | None = None,
    db: Session = Depends(get_db),
):
    items, total = customer_service.list_customers(
        db, limit=limit, offset=offset, country=country, city=city, email=email, batch_id=batch_id
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}
