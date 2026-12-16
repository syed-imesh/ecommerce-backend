import random

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import request_context
from app.core.config import get_settings
from app.database.session import get_db
from app.generators.synthetic import FAILURE_REASONS
from app.schemas.common import ErrorResponse
from app.schemas.entities import PaymentCreate, PaymentResult
from app.services import orders as order_service
from app.services import payments as payment_service

router = APIRouter(prefix="/payments", tags=["payments"])


@router.post(
    "",
    response_model=PaymentResult,
    status_code=201,
    summary="Simulate a payment attempt for a pending order",
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def create_payment(body: PaymentCreate, db: Session = Depends(get_db)):
    order = order_service.get_order(db, body.order_id)
    if body.outcome == "random":
        succeed = random.random() >= get_settings().api_payment_failure_rate
    else:
        succeed = body.outcome == "success"
    payment = payment_service.process_payment(
        db,
        order=order,
        method=body.payment_method,
        succeed=succeed,
        failure_reason=None if succeed else random.choice(FAILURE_REASONS[body.payment_method]),
        ctx=request_context(),
    )
    db.commit()
    return {"payment": payment, "order_status": order.status}
