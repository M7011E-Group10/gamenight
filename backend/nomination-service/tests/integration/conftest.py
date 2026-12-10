"""Postgres- and RabbitMQ-backed integration layer for /api/nominations.

Answers "does it work against the real infrastructure?": runs the actual
alembic migration into a throwaway schema on the project's Postgres, drives
the real routes over real sessions, and (when the broker is up) publishes
through the genuine RabbitEventPublisher onto the shared topic exchange,
verifying what arrives on the wire.

Skips cleanly when either dependency is unreachable (real asyncpg/aio_pika
probes, not just TCP checks), so the unit layer remains runnable without
Docker.

Environment overrides:
  INTEGRATION_DATABASE_URL  default postgresql+asyncpg://elias:jahlmar@localhost:5432/gamenight
  INTEGRATION_DB_SCHEMA     default nominations_test
  INTEGRATION_RABBITMQ_URL  default amqp://ablin:janqvist@localhost:5672/
"""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


def _skip_or_fail(reason: str):
    """Skip when infrastructure is missing locally, but FAIL in CI.

    CI sets REQUIRE_INTEGRATION=1 so a broken Postgres/RabbitMQ service
    container turns the build red instead of silently skipping every test.
    """
    if os.environ.get("REQUIRE_INTEGRATION") == "1":
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


# backend/nomination-service (two levels up from tests/integration/)
SERVICE_ROOT = Path(__file__).resolve().parents[2]

_DEFAULT_PG_URL = "postgresql+asyncpg://elias:jahlmar@localhost:5432/gamenight"
_DEFAULT_RABBIT_URL = "amqp://ablin:janqvist@localhost:5672/"


def _db_url() -> str:
    return os.environ.get("INTEGRATION_DATABASE_URL", _DEFAULT_PG_URL)


def _schema() -> str:
    return os.environ.get("INTEGRATION_DB_SCHEMA", "nominations_test")


def _raw_dsn() -> str:
    """Plain DSN for asyncpg (no SQLAlchemy +driver suffix)."""
    return _db_url().replace("+asyncpg", "")


def _broker_url() -> str:
    return os.environ.get("INTEGRATION_RABBITMQ_URL", _DEFAULT_RABBIT_URL)


# The genuine RabbitEventPublisher connects via settings.rabbitmq_url — not
# INTEGRATION_RABBITMQ_URL — so point the app's own broker URL at exactly the
# broker this layer probes before any app.* import happens. Unit tests are
# unaffected (they stub connect_robust), and an exported INTEGRATION_RABBITMQ_URL
# still wins because it feeds both values.
os.environ["RABBITMQ_URL"] = _broker_url()

# Same for the schema: Nomination's table is qualified with
# settings.db_schema (pinned "nominations" by the unit bootstrap), while this
# layer migrates into a throwaway schema. Point the app's schema at it before
# any app.* import so ORM queries resolve against the migrated test schema.
os.environ["DB_SCHEMA"] = _schema()


@pytest.fixture(scope="session")
def postgres_available():
    """Real connect probe; skips the whole layer if we can't reach Postgres."""
    try:
        import asyncpg
    except ImportError as exc:
        _skip_or_fail(f"asyncpg not installed in this environment ({exc}).")

    async def probe():
        conn = await asyncio.wait_for(asyncpg.connect(dsn=_raw_dsn()), timeout=5)
        await conn.close()

    try:
        asyncio.run(probe())
    except Exception as exc:
        _skip_or_fail(
            f"Postgres unreachable at {_db_url()} ({exc.__class__.__name__}). "
            "Start the stack (docker compose up gamenight-postgres) or point "
            "INTEGRATION_DATABASE_URL at a live database."
        )
    return True


@pytest.fixture(scope="session")
def rabbitmq_available():
    """Real connect probe; skips the broker tests if we can't reach RabbitMQ."""
    try:
        import aio_pika
    except ImportError as exc:
        _skip_or_fail(f"aio-pika not installed in this environment ({exc}).")

    async def probe():
        conn = await asyncio.wait_for(aio_pika.connect_robust(_broker_url()), timeout=5)
        await conn.close()

    try:
        asyncio.run(probe())
    except Exception as exc:
        _skip_or_fail(
            f"RabbitMQ unreachable at {_broker_url()} ({exc.__class__.__name__}). "
            "Start the stack (docker compose up gamenight-rabbitmq) or point "
            "INTEGRATION_RABBITMQ_URL at a live broker."
        )
    return True


@pytest.fixture(scope="session")
def migrated_schema(postgres_available):
    """Run `alembic upgrade head` into a fresh throwaway schema (real migration)."""
    import asyncpg

    async def reset():
        conn = await asyncpg.connect(dsn=_raw_dsn())
        await conn.execute(f'DROP SCHEMA IF EXISTS "{_schema()}" CASCADE;')
        await conn.close()

    asyncio.run(reset())

    env = os.environ.copy()
    env["DATABASE_URL"] = _db_url()
    env["DB_SCHEMA"] = _schema()
    env["PYTHONPATH"] = str(SERVICE_ROOT)
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=SERVICE_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, (
        "alembic upgrade head failed:\n"
        f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )
    return _schema()


@pytest.fixture(scope="session")
def integration_engine(migrated_schema):
    """Own engine bound to the throwaway schema (NullPool: loop-safe)."""
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(_db_url(), poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _setup_schema(dbapi_conn, record):
        cur = dbapi_conn.cursor()
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{_schema()}";')
        cur.execute(f'SET search_path TO "{_schema()}", public;')
        cur.close()

    return engine


@pytest.fixture()
async def clean_nominations_table(integration_engine):
    """Each test starts from an empty nominations table (deterministic state)."""
    from sqlalchemy import text

    async with integration_engine.connect() as conn:
        await conn.execute(text("TRUNCATE nominations"))
        await conn.commit()
    yield


# Canned /api/appdetails entries for the local fake Steam server: a few real
# app ids so tests can nominate several distinct games.
_STEAM_GAMES = {
    "271590": {
        "success": True,
        "data": {"type": "game", "name": "Elden Ring", "header_image": "img/elden.jpg"},
    },
    "1245620": {
        "success": True,
        "data": {"type": "game", "name": "Baldur's Gate 3", "header_image": "img/bg3.jpg"},
    },
    "1086940": {
        "success": True,
        "data": {"type": "game", "name": "Cyberpunk 2077", "header_image": "img/cp2077.jpg"},
    },
    "570": {
        "success": True,
        "data": {"type": "game", "name": "Counter-Strike 2", "header_image": "img/cs2.jpg"},
    },
}


def _claims(sub="integration", name="alice", roles=("member",)):
    return {"sub": sub, "preferred_username": name, "realm_access": {"roles": list(roles)}}


async def _nominations_app(session_factory, identity, published, steam_server, monkeypatch):
    """Real routes over real Postgres sessions; auth + publisher at their boundaries."""
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker

    import app.routers.nominations as noms
    from app import steam
    from app.auth import require_member

    session_local = (
        session_factory
        if isinstance(session_factory, async_sessionmaker)
        else async_sessionmaker(integration_engine, expire_on_commit=False)
    )

    async def _real_get_session():
        async with session_local() as session:
            yield session

    class RecordingPublisher:
        async def publish(self, event_type, night_id, data):
            published.append((event_type, night_id, data))
            return None

    monkeypatch.setattr(steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/appdetails"] = (200, dict(_STEAM_GAMES))

    app = FastAPI()
    app.include_router(noms.router, prefix="/api/nominations")
    app.dependency_overrides[noms.get_session] = _real_get_session
    app.dependency_overrides[require_member] = lambda: identity["claims"]
    app.state.event_publisher = RecordingPublisher()
    return app


@pytest.fixture()
async def nominations_client(
    clean_nominations_table, integration_engine, steam_server, monkeypatch
):
    """Real routes over real Postgres. Identity is mutable per request so one
    client can act as several users; the publisher records envelopes locally."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    session_factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    identity = {"claims": _claims()}
    published: list[tuple] = []

    app = await _nominations_app(session_factory, identity, published, steam_server, monkeypatch)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield SimpleNamespace(
            client=client,
            identity=identity,
            published=published,
            session_factory=session_factory,
        )


@pytest.fixture()
async def rabbit_client(
    clean_nominations_table, integration_engine, steam_server, monkeypatch, rabbitmq_available
):
    """Real routes + the GENUINE RabbitEventPublisher against a live broker."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.config import settings
    from app.events import RabbitEventPublisher

    session_factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    identity = {"claims": _claims()}
    published: list[tuple] = []  # stays empty — events go to the wire instead

    publisher = RabbitEventPublisher()
    await publisher.start()
    try:
        app = await _nominations_app(
            session_factory, identity, published, steam_server, monkeypatch
        )
        app.state.event_publisher = publisher
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield SimpleNamespace(
                client=client,
                identity=identity,
                session_factory=session_factory,
                url=_broker_url(),
                exchange=settings.rabbitmq_exchange,
            )
    finally:
        await publisher.stop()
