"""FastAPI HTTP adapter depending only on domain, service, and quarantined wire shims."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, status
from pydantic import BaseModel, ConfigDict, Field

from refsvc._shims import UNSET_WIRE
from refsvc.domain import Order, OrderCreate, OrderStatus, OrderTransitionError
from refsvc.services import OrderService

MAX_INT64 = (1 << 63) - 1
OrderIdParam = Annotated[int, Path(ge=1, le=MAX_INT64)]


class TransitionRequest(BaseModel):
    """Validated status transition request with optional optimistic concurrency version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: OrderStatus
    expected_version: int | Literal["__unset__"] = Field(default=UNSET_WIRE)


class HealthResponse(BaseModel):
    """Health check response payload."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ok: bool


def build_router(service: OrderService) -> APIRouter:
    """Build HTTP routes bound to an injected OrderService."""
    router = APIRouter()

    @router.get("/health")
    async def health() -> HealthResponse:
        ready = await service.check_health()
        if not ready:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database schema or connection unavailable",
            )
        return HealthResponse(ok=True)

    @router.post("/orders", status_code=status.HTTP_201_CREATED)
    async def create_order(payload: OrderCreate) -> Order:
        return await service.create_order(payload)

    @router.get("/orders/{order_id}")
    async def get_order(order_id: OrderIdParam) -> Order:
        order = await service.get_order(order_id)
        if order is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
        return order

    @router.post("/orders/{order_id}/transition")
    async def transition_order_route(order_id: OrderIdParam, body: TransitionRequest) -> Order:
        expected_version = None if body.expected_version == UNSET_WIRE else body.expected_version
        try:
            order = await service.transition(
                order_id,
                body.status,
                expected_version=expected_version,
            )
        except OrderTransitionError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        if order is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
        return order

    return router
