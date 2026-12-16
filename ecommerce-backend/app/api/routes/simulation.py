from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import BusinessRuleError
from app.database.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.entities import SimulationRequest, SimulationResponse
from app.services import simulation as simulation_service

router = APIRouter(prefix="/simulate", tags=["simulation"])


@router.post(
    "/orders",
    response_model=SimulationResponse,
    status_code=201,
    summary="Generate a batch of synthetic orders and export it to local files",
    responses={409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def simulate_orders(body: SimulationRequest, db: Session = Depends(get_db)):
    limit = get_settings().max_simulation_count
    if body.count > limit:
        raise BusinessRuleError("count_too_large", f"count must be <= {limit} (MAX_SIMULATION_COUNT)")
    result = simulation_service.run_simulation(db, count=body.count, seed=body.seed, days_back=body.days_back)
    return SimulationResponse(**result.__dict__)
