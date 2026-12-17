"""Integration tests: lifespan, CAS races, query budgets, lazy='raise', FK pragma, and Alembic."""

import asyncio
from pathlib import Path

import httpx2
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from asgi_lifespan import LifespanManager
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from refsvc.bootstrap.app import create_app, create_default_app
from refsvc.config import Settings
from refsvc.db import OrderRow

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.integration
async def test_api_lifespan_order_flow_versioning_and_query_budget():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    queries: list[str] = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _record_query(_conn, _cursor, statement, _params, _context, _executemany):
        queries.append(statement)

    app = create_app(
        Settings(default_tax_bps=1000),
        engine=engine,
        create_schema_on_startup=True,
    )
    async with (
        LifespanManager(app) as manager,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=manager.app),
            base_url="http://testserver",
        ) as client,
    ):
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"ok": True}

        queries.clear()
        created = await client.post(
            "/orders",
            json={
                "customer_id": "cust-1",
                "lines": [
                    {"sku": "A", "quantity": 2, "unit_price_cents": 500},
                    {"sku": "B", "quantity": 1, "unit_price_cents": 1000},
                ],
                "discount_bps": 1000,
            },
        )
        assert created.status_code == 201
        body = created.json()
        assert body["subtotal_cents"] == 2000
        assert body["total_cents"] == 1980
        assert body["version"] == 1
        assert len(queries) <= 4

        queries.clear()
        fetched = await client.get(f"/orders/{body['id']}")
        assert fetched.status_code == 200
        assert len(fetched.json()["lines"]) == 2
        assert len(queries) <= 2

        overflow = await client.get("/orders/9223372036854775808")
        assert overflow.status_code == 422

        stale_version = await client.post(
            f"/orders/{body['id']}/transition",
            json={"status": "confirmed", "expected_version": 99},
        )
        assert stale_version.status_code == 409

        confirmed = await client.post(
            f"/orders/{body['id']}/transition",
            json={"status": "confirmed", "expected_version": 1},
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["status"] == "confirmed"
        assert confirmed.json()["version"] == 2

        conflict = await client.post(
            f"/orders/{body['id']}/transition",
            json={"status": "draft"},
        )
        assert conflict.status_code == 409

    await engine.dispose()


@pytest.mark.integration
async def test_concurrent_transitions_allow_exactly_one_winner(tmp_path: Path):
    db_path = tmp_path / "race.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    app = create_app(Settings(), engine=engine, create_schema_on_startup=True)

    async with (
        LifespanManager(app) as manager,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=manager.app),
            base_url="http://testserver",
        ) as client,
    ):
        for idx in range(10):
            created = await client.post(
                "/orders",
                json={
                    "customer_id": f"race-{idx}",
                    "lines": [{"sku": "R", "quantity": 1, "unit_price_cents": 100}],
                },
            )
            assert created.status_code == 201
            order_id = created.json()["id"]
            conf = await client.post(
                f"/orders/{order_id}/transition",
                json={"status": "confirmed"},
            )
            assert conf.status_code == 200

            r_paid, r_cancel = await asyncio.gather(
                client.post(f"/orders/{order_id}/transition", json={"status": "paid"}),
                client.post(f"/orders/{order_id}/transition", json={"status": "cancelled"}),
            )
            codes = sorted([r_paid.status_code, r_cancel.status_code])
            assert codes == [200, 409], f"Both transitions succeeded or failed: {codes}"

            winner_status = r_paid.json()["status"] if r_paid.status_code == 200 else "cancelled"
            persisted = await client.get(f"/orders/{order_id}")
            assert persisted.status_code == 200
            assert persisted.json()["status"] == winner_status
            assert persisted.json()["version"] == 3

    await engine.dispose()


@pytest.mark.integration
async def test_default_app_is_healthy_and_unmigrated_file_db_returns_503(tmp_path: Path):
    default_app = create_default_app()
    async with (
        LifespanManager(default_app) as manager,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=manager.app),
            base_url="http://testserver",
        ) as client,
    ):
        health = await client.get("/health")
        assert health.status_code == 200
        created = await client.post(
            "/orders",
            json={
                "customer_id": "default-ok",
                "lines": [{"sku": "D1", "quantity": 1, "unit_price_cents": 100}],
            },
        )
        assert created.status_code == 201

    unmigrated = tmp_path / "empty.db"
    broken_app = create_app(Settings(database_url=f"sqlite+aiosqlite:///{unmigrated}"))
    async with (
        LifespanManager(broken_app) as manager,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=manager.app),
            base_url="http://testserver",
        ) as client,
    ):
        health = await client.get("/health")
        assert health.status_code == 503


@pytest.mark.integration
async def test_lazy_raise_and_sqlite_foreign_keys_enabled():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    app = create_app(Settings(), engine=engine, create_schema_on_startup=True)
    async with (
        LifespanManager(app) as manager,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=manager.app),
            base_url="http://testserver",
        ) as client,
    ):
        resp = await client.post(
            "/orders",
            json={
                "customer_id": "cust-2",
                "lines": [{"sku": "X", "quantity": 1, "unit_price_cents": 250}],
            },
        )
        assert resp.status_code == 201
        order_id = resp.json()["id"]

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        fk_enabled = await session.scalar(text("PRAGMA foreign_keys"))
        assert fk_enabled == 1
        row = await session.scalar(select(OrderRow).where(OrderRow.id == order_id))
        assert row is not None
        with pytest.raises(InvalidRequestError):
            _ = row.lines

    await engine.dispose()


@pytest.mark.integration
def test_alembic_single_head_upgrade_downgrade_and_no_drift(tmp_path: Path):
    db_file = tmp_path / "migrations_test.db"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")
    cfg.attributes["configure_logger"] = False

    scripts = ScriptDirectory.from_config(cfg)
    assert len(scripts.get_heads()) == 1

    command.upgrade(cfg, "head")
    command.check(cfg)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    with sync_engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.check(cfg)
    sync_engine.dispose()
