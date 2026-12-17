"""Async SQLAlchemy repository enforcing one AsyncSession per unit of work and CAS updates."""

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from refsvc.db.models import OrderLineRow, OrderRow
from refsvc.domain import Order, OrderCreate, OrderLine, OrderStatus
from refsvc.telemetry import get_tracer

_TRACER = get_tracer("refsvc.db")


def _to_domain(row: OrderRow) -> Order:
    return Order(
        id=row.id,
        customer_id=row.customer_id,
        status=OrderStatus(row.status),
        subtotal_cents=row.subtotal_cents,
        discount_bps=row.discount_bps,
        tax_bps=row.tax_bps,
        total_cents=row.total_cents,
        version=row.version,
        lines=tuple(
            OrderLine(
                sku=line.sku,
                quantity=line.quantity,
                unit_price_cents=line.unit_price_cents,
            )
            for line in row.lines
        ),
    )


class SqlAlchemyOrderRepository:
    """Repository isolating ORM tables behind domain projections."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def ping(self) -> bool:
        """Verify DB connectivity and orders table readiness."""
        with _TRACER.start_as_current_span("db.orders.ping"):
            try:
                async with self._session_factory() as session:
                    await session.execute(select(OrderRow.id).limit(1))
            except SQLAlchemyError:
                return False
            return True

    async def create(
        self,
        payload: OrderCreate,
        *,
        subtotal_cents: int,
        tax_bps: int,
        total_cents: int,
    ) -> Order:
        """Persist a new draft order with its lines in one transaction."""
        with _TRACER.start_as_current_span("db.orders.create"):
            row = OrderRow(
                customer_id=payload.customer_id,
                status=OrderStatus.DRAFT.value,
                subtotal_cents=subtotal_cents,
                discount_bps=payload.discount_bps,
                tax_bps=tax_bps,
                total_cents=total_cents,
                lines=[
                    OrderLineRow(
                        sku=line.sku,
                        quantity=line.quantity,
                        unit_price_cents=line.unit_price_cents,
                    )
                    for line in payload.lines
                ],
            )
            async with self._session_factory() as session, session.begin():
                session.add(row)
                await session.flush()
                return _to_domain(row)

    async def get(self, order_id: int) -> Order | None:
        """Fetch an order with explicit eager loading of lines."""
        with _TRACER.start_as_current_span("db.orders.get"):
            stmt = (
                select(OrderRow)
                .options(selectinload(OrderRow.lines))
                .where(OrderRow.id == order_id)
            )
            async with self._session_factory() as session:
                row = await session.scalar(stmt)
                return None if row is None else _to_domain(row)

    async def compare_and_swap_status(
        self,
        order_id: int,
        *,
        expected_status: OrderStatus,
        expected_version: int,
        new_status: OrderStatus,
    ) -> Order | None:
        """Atomically transition status only if persisted status and version still match."""
        with _TRACER.start_as_current_span("db.orders.compare_and_swap_status"):
            cas_stmt = (
                update(OrderRow)
                .where(
                    OrderRow.id == order_id,
                    OrderRow.status == expected_status.value,
                    OrderRow.version == expected_version,
                )
                .values(
                    status=new_status.value,
                    version=expected_version + 1,
                )
                .returning(OrderRow.id)
            )
            fetch_stmt = (
                select(OrderRow)
                .options(selectinload(OrderRow.lines))
                .where(OrderRow.id == order_id)
            )
            async with self._session_factory() as session, session.begin():
                updated_id = await session.scalar(cas_stmt)
                if updated_id is None:
                    return None
                row = await session.scalar(fetch_stmt)
                return None if row is None else _to_domain(row)
