from fastapi import APIRouter

from app.api.routes import customers, orders, payments, products, simulation, stats

api_router = APIRouter()
for module in (customers, products, orders, payments, simulation, stats):
    api_router.include_router(module.router)
