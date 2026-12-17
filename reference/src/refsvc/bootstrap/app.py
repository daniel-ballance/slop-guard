"""Application factory with explicit async lifespan, SQLite FK pragma, and DB lifecycle."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Protocol

from fastapi import FastAPI
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from refsvc.clients import StaticTaxQuoteClient
from refsvc.config import Settings
from refsvc.db import Base, SqlAlchemyOrderRepository
from refsvc.interfaces import build_router, build_web_router
from refsvc.services import OrderService, TaxQuoteClient
from refsvc.telemetry import configure_telemetry, flush_telemetry


class _DbApiCursor(Protocol):
    def execute(self, _statement: str, /) -> object: ...
    def close(self) -> None: ...


class _DbApiConnection(Protocol):
    def cursor(self) -> _DbApiCursor: ...


def _configure_sqlite_connection(
    dbapi_conn: _DbApiConnection,
    _connection_record: object,
) -> None:
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def create_app(
    settings: Settings | None = None,
    *,
    engine: AsyncEngine | None = None,
    tax_client: TaxQuoteClient | None = None,
    create_schema_on_startup: bool | None = None,
) -> FastAPI:
    """Wire all concrete dependencies inside the sole composition root."""
    resolved_settings = settings if settings is not None else Settings()
    configure_telemetry(resolved_settings)

    owns_engine = engine is None
    resolved_engine = (
        engine if engine is not None else create_async_engine(resolved_settings.database_url)
    )
    if resolved_engine.dialect.name == "sqlite":
        event.listen(resolved_engine.sync_engine, "connect", _configure_sqlite_connection)

    should_create_schema = (
        ":memory:" in resolved_settings.database_url
        if create_schema_on_startup is None
        else create_schema_on_startup
    )

    session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
        resolved_engine,
        expire_on_commit=False,
    )
    repo = SqlAlchemyOrderRepository(session_factory)
    resolved_tax_client: TaxQuoteClient = (
        tax_client
        if tax_client is not None
        else StaticTaxQuoteClient(resolved_settings.default_tax_bps)
    )
    service = OrderService(repo=repo, tax_client=resolved_tax_client)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        if should_create_schema:
            async with resolved_engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
        try:
            yield
        finally:
            flush_telemetry()
            if owns_engine:
                await resolved_engine.dispose()

    app = FastAPI(title=resolved_settings.service_name, lifespan=lifespan)
    app.include_router(build_router(service))
    app.include_router(build_web_router())
    return app


def create_default_app() -> FastAPI:
    """Zero-argument factory for uvicorn --factory."""
    return create_app()
