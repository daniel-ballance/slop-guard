"""Drive real order transitions, pausing each actor immediately before its SQL write."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from refsvc.clients import StaticTaxQuoteClient
from refsvc.db import SqlAlchemyOrderRepository
from refsvc.domain import Order, OrderCreate, OrderLine, OrderStatus, OrderTransitionError
from refsvc.services import OrderService
from verification.conformance.graph import REJECT, OrderView

TAX = StaticTaxQuoteClient(0)


class MismatchError(ValueError):
    """The implementation produced a different observation from the model."""


def observe(order: Order | None) -> OrderView:
    if order is None:
        msg = "Missing order"
        raise MismatchError(msg)
    return order.status, order.version, order.total_cents


async def create(repo: SqlAlchemyOrderRepository, total: int) -> Order:
    return await OrderService(repo, TAX).create_order(
        OrderCreate(
            customer_id="C", lines=(OrderLine(sku="X", quantity=1, unit_price_cents=total),)
        )
    )


class Barrier:
    def __init__(self, repo: SqlAlchemyOrderRepository) -> None:
        self.repo = repo
        self.ready: asyncio.Future[tuple[int, OrderStatus, int, OrderStatus]] = asyncio.Future()
        self.release = asyncio.Event()

    async def ping(self) -> bool:
        return await self.repo.ping()

    async def get(self, order_id: int) -> Order | None:
        return await self.repo.get(order_id)

    async def create(
        self, payload: OrderCreate, *, subtotal_cents: int, tax_bps: int, total_cents: int
    ) -> Order:
        return await self.repo.create(
            payload, subtotal_cents=subtotal_cents, tax_bps=tax_bps, total_cents=total_cents
        )

    async def compare_and_swap_status(
        self,
        order_id: int,
        *,
        expected_status: OrderStatus,
        expected_version: int,
        new_status: OrderStatus,
    ) -> Order | None:
        self.ready.set_result((order_id, expected_status, expected_version, new_status))
        await self.release.wait()
        return await self.repo.compare_and_swap_status(
            order_id,
            expected_status=expected_status,
            expected_version=expected_version,
            new_status=new_status,
        )


@dataclass
class Pending:
    barrier: Barrier
    job: asyncio.Task[Order | None]


class Actors:
    def __init__(
        self, repo: SqlAlchemyOrderRepository, order: Order, service: type[OrderService]
    ) -> None:
        self.repo = repo
        self.order_id = order.id
        self.service = service
        self.pending: dict[str, Pending] = {}

    async def read(self) -> OrderView:
        return observe(await self.repo.get(self.order_id))

    async def start(self, actor: str, target: OrderStatus) -> str:
        status, version, _ = await self.read()
        barrier = Barrier(self.repo)
        job = asyncio.create_task(self.service(barrier, TAX).transition(self.order_id, target))
        self.pending[actor] = Pending(barrier, job)
        await asyncio.wait([job, barrier.ready], return_when=asyncio.FIRST_COMPLETED)
        if job.done():
            del self.pending[actor]
            try:
                job.result()
            except OrderTransitionError:
                return REJECT
            msg = f"Transition to {target} completed without CAS"
            raise MismatchError(msg)
        if barrier.ready.result() != (self.order_id, status, version, target):
            msg = f"Unexpected CAS arguments: {barrier.ready.result()}"
            raise MismatchError(msg)
        return "ReadAndValidate"

    async def commit(self, actor: str) -> str:
        pending = self.pending.pop(actor)
        pending.barrier.release.set()
        try:
            saved = await pending.job
        except OrderTransitionError:
            return "CasConflict"
        if observe(saved) != await self.read():
            msg = "Returned order differs from stored order"
            raise MismatchError(msg)
        return "CasCommit"


@asynccontextmanager
async def scenario(
    repo: SqlAlchemyOrderRepository, initial: OrderView, service: type[OrderService] = OrderService
) -> AsyncGenerator[Actors]:
    order = await create(repo, initial[2])
    actors = Actors(repo, order, service)
    if observe(order) != initial or await actors.read() != initial:
        msg = "Initial order differs from model"
        raise MismatchError(msg)
    try:
        async with asyncio.timeout(10):
            yield actors
    finally:
        for pending in actors.pending.values():
            pending.job.cancel()
        await asyncio.gather(*(p.job for p in actors.pending.values()), return_exceptions=True)
