"""Run the same probes against the real service and deliberately faulty implementations."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from refsvc.db import SqlAlchemyOrderRepository
from refsvc.domain import Order, OrderStatus
from refsvc.services import OrderService
from verification.conformance.adapter import MismatchError, create, observe
from verification.conformance.graph import Graph
from verification.conformance.replay import trace


class MissingPredicate(SqlAlchemyOrderRepository):
    """Simulate accepting a stale status or version by substituting the live value."""

    omit: str

    async def compare_and_swap_status(
        self,
        order_id: int,
        *,
        expected_status: OrderStatus,
        expected_version: int,
        new_status: OrderStatus,
    ) -> Order | None:
        current = await self.get(order_id)
        if current is None:
            return None
        return await super().compare_and_swap_status(
            order_id,
            expected_status=current.status if self.omit == "status" else expected_status,
            expected_version=current.version if self.omit == "version" else expected_version,
            new_status=new_status,
        )


class AcceptPayment(OrderService):
    async def transition(
        self, order_id: int, target: OrderStatus, *, expected_version: int | None = None
    ) -> Order | None:
        if target == OrderStatus.PAID:
            return await self.get_order(order_id)
        return await super().transition(order_id, target, expected_version=expected_version)


async def stale_write(repo: SqlAlchemyOrderRepository, field: str) -> None:
    order = await create(repo, 1980)
    result = await repo.compare_and_swap_status(
        order.id,
        expected_status=OrderStatus.CONFIRMED if field == "status" else order.status,
        expected_version=order.version + int(field == "version"),
        new_status=OrderStatus.CANCELLED,
    )
    if result is not None or observe(await repo.get(order.id)) != observe(order):
        msg = f"CAS accepted a stale {field}"
        raise MismatchError(msg)


async def controls(factory: async_sessionmaker[AsyncSession], graph: Graph) -> list[str]:
    detected = []
    real = SqlAlchemyOrderRepository(factory)
    for field in ("status", "version"):
        await stale_write(real, field)
        mutant = MissingPredicate(factory)
        mutant.omit = field
        try:
            await stale_write(mutant, field)
        except MismatchError as exc:
            if str(exc) != f"CAS accepted a stale {field}":
                raise
            detected.append(f"missing-{field}")
    start = next(i for i, node in enumerate(graph) if node.initial)
    await trace(real, graph, start, ["0.paid"])
    try:
        await trace(real, graph, start, ["0.paid"], AcceptPayment)
    except MismatchError as exc:
        if "completed without CAS" not in str(exc):
            raise
        detected.append("illegal-payment")
    return detected
