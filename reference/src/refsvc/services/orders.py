"""Order use-case orchestration depending solely on domain models and Protocols."""

from typing import Protocol

import logfire

from refsvc.domain import (
    Order,
    OrderCreate,
    OrderStatus,
    OrderTransitionError,
    compute_order_total,
    transition_order,
)
from refsvc.telemetry import get_logger, get_tracer

_TRACER = get_tracer("refsvc.services.orders")
_LOGGER = get_logger("refsvc.services.orders")


class OrderRepository(Protocol):
    """Port for persisting and retrieving orders."""

    async def ping(self) -> bool: ...

    async def create(
        self,
        payload: OrderCreate,
        *,
        subtotal_cents: int,
        tax_bps: int,
        total_cents: int,
    ) -> Order: ...

    async def get(self, order_id: int) -> Order | None: ...

    async def compare_and_swap_status(
        self,
        order_id: int,
        *,
        expected_status: OrderStatus,
        expected_version: int,
        new_status: OrderStatus,
    ) -> Order | None: ...


class TaxQuoteClient(Protocol):
    """Port for retrieving basis-point tax quotes."""

    async def quote_tax_bps(self, customer_id: str) -> int: ...


class OrderService:
    """Orchestrates order creation, pricing, and lifecycle transitions."""

    def __init__(self, repo: OrderRepository, tax_client: TaxQuoteClient) -> None:
        self._repo = repo
        self._tax_client = tax_client

    async def check_health(self) -> bool:
        """Verify backing persistence readiness."""
        return await self._repo.ping()

    async def create_order(self, payload: OrderCreate) -> Order:
        """Price and persist a validated order."""
        with _TRACER.start_as_current_span("service.orders.create"):
            tax_bps = await self._tax_client.quote_tax_bps(payload.customer_id)
            subtotal_cents, total_cents = compute_order_total(
                payload.lines,
                payload.discount_bps,
                tax_bps,
            )
            order = await self._repo.create(
                payload,
                subtotal_cents=subtotal_cents,
                tax_bps=tax_bps,
                total_cents=total_cents,
            )
            logfire.info(
                "order.created",
                order_id=order.id,
                customer_id=order.customer_id,
                total_cents=order.total_cents,
                metadata=dict(payload.metadata),
            )
            _LOGGER.info("created order_id=%s total_cents=%s", order.id, order.total_cents)
            return order

    async def get_order(self, order_id: int) -> Order | None:
        """Return an existing order or None."""
        with _TRACER.start_as_current_span("service.orders.get"):
            return await self._repo.get(order_id)

    async def transition(
        self,
        order_id: int,
        target: OrderStatus,
        *,
        expected_version: int | None = None,
    ) -> Order | None:
        """Validate domain transition and persist via atomic compare-and-swap."""
        with _TRACER.start_as_current_span("service.orders.transition"):
            existing = await self._repo.get(order_id)
            if existing is None:
                return None
            if expected_version is not None and existing.version != expected_version:
                msg = (
                    f"Order {order_id} version mismatch: "
                    f"expected {expected_version}, found {existing.version}"
                )
                raise OrderTransitionError(msg)
            updated = transition_order(existing, target)
            persisted = await self._repo.compare_and_swap_status(
                order_id,
                expected_status=existing.status,
                expected_version=existing.version,
                new_status=updated.status,
            )
            if persisted is None:
                msg = (
                    f"Concurrent transition conflict on order {order_id} "
                    f"at version {existing.version}"
                )
                raise OrderTransitionError(msg)
            return persisted
