"""Postgres- and RabbitMQ-backed integration layer for /api/votes.

Answers "does it work against the real infrastructure?": runs the actual
alembic migration into a throwaway schema on the project's Postgres, drives
the real routes over real sessions (so the ON CONFLICT upsert that enforces
one vote per user runs against a real unique constraint), and (when the broker
is up) publishes through the genuine RabbitEventPublisher onto the shared
topic exchange, verifying what arrives on the wire.

The available_games read model is seeded directly (A, B, C on night n1;
N2_GAME on n2), and the caller's identity is injected at the require_member boundary.

Skips cleanly when either dependency is unreachable (real asyncpg/aio_pika
probes, not just TCP checks), so the unit layer remains runnable without
Docker.

Environment overrides:
  INTEGRATION_DATABASE_URL  default postgresql+asyncpg://elias:jahlmar@localhost:5432/gamenight
  INTEGRATION_DB_SCHEMA     default votes_test
  INTEGRATION_RABBITMQ_URL  default amqp://ablin:janqvist@localhost:5672/
"""

import asyncio
import os
import subprocess
import sys
import uuid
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


# backend/voting-service (two levels up from tests/integration/)
SERVICE_ROOT = Path(__file__).resolve().parents[2]

_DEFAULT_PG_URL = "postgresql+asyncpg://elias:jahlmar@localhost:5432/gamenight"
_DEFAULT_RABBIT_URL = "amqp://ablin:janqvist@localhost:5672/"


def _db_url() -> str:
    return os.environ.get("INTEGRATION_DATABASE_URL", _DEFAULT_PG_URL)


def _schema() -> str:
    return os.environ.get("INTEGRATION_DB_SCHEMA", "votes_test")


def _raw_dsn() -> str:
    """Plain DSN for asyncpg (no SQLAlchemy +driver suffix)."""
    return _db_url().replace("+asyncpg", "")


def _broker_url() -> str:
    return os.environ.get("INTEGRATION_RABBITMQ_URL", _DEFAULT_RABBIT_URL)


# The genuine RabbitEventPublisher connects via settings.rabbitmq_url — not
# INTEGRATION_RABBITMQ_URL — so point the app's own broker URL at exactly the
# broker this layer probes before any app.* import happens. Unit tests are
# unaffected (they stub connect_robust).
os.environ["RABBITMQ_URL"] = _broker_url()

# Same for the schema: Vote's table is qualified with settings.db_schema,
# while this layer migrates into a throwaway schema. Point the app's schema at
# it before any app.* import so ORM queries resolve against the test schema.
os.environ["DB_SCHEMA"] = _schema()

# Nominations seeded into available_games on every night the tests use.
GAME_A = uuid.UUID("00000000-0000-0000-0000-00000000000a")
GAME_B = uuid.UUID("00000000-0000-0000-0000-00000000000b")
GAME_C = uuid.UUID("00000000-0000-0000-0000-00000000000c")
N2_GAME = uuid.UUID("00000000-0000-0000-0000-0000000000d2")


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
        cur.execute(f'SET search_path TO "{_schema()}", public;')
        cur.close()

    return engine


@pytest.fixture()
async def clean_votes_table(integration_engine):
    """Each test starts from an empty votes table (deterministic state)."""
    from sqlalchemy import text

    async with integration_engine.connect() as conn:
        await conn.execute(text("TRUNCATE votes"))
        await conn.commit()
    yield


def claims(sub="integration", name="alice", roles=("member",)):
    return {"sub": sub, "preferred_username": name, "realm_access": {"roles": list(roles)}}


def _votes_app(session_factory, identity, publisher):
    """Real routes over real Postgres sessions; auth + publisher at their boundaries."""
    from fastapi import FastAPI

    import app.routers.votes as votes
    from app.auth import require_member

    async def _real_get_session():
        async with session_factory() as session:
            yield session

    app = FastAPI()
    app.include_router(votes.router, prefix="/api/votes")
    app.dependency_overrides[votes.get_session] = _real_get_session
    app.dependency_overrides[require_member] = lambda: identity["claims"]
    app.state.event_publisher = publisher
    return app


class RecordingPublisher:
    def __init__(self):
        self.published = []

    async def publish(self, event_type, night_id, data):
        self.published.append((event_type, night_id, data))
        return None


@pytest.fixture()
async def available_games(integration_engine):
    """Seed the read model the consumer would normally build from events."""
    from sqlalchemy import text

    async with integration_engine.connect() as conn:
        await conn.execute(text("TRUNCATE available_games"))
        # A nomination belongs to exactly one night (nomination_id is the key).
        for game, night_id in ((GAME_A, "n1"), (GAME_B, "n1"), (GAME_C, "n1"), (N2_GAME, "n2")):
            await conn.execute(
                text(
                    "INSERT INTO available_games (nomination_id, night_id) "
                    "VALUES (:nomination_id, :night_id)"
                ),
                {"nomination_id": game, "night_id": night_id},
            )
        await conn.commit()
    yield


@pytest.fixture()
async def votes_client(clean_votes_table, integration_engine, available_games):
    """Real routes over real Postgres. Identity is mutable per request so one
    client can act as several users; the publisher records envelopes locally."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    session_factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    identity = {"claims": claims()}
    publisher = RecordingPublisher()

    app = _votes_app(session_factory, identity, publisher)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"Authorization": "Bearer integration-token"},
    ) as client:
        yield SimpleNamespace(
            client=client,
            identity=identity,
            published=publisher.published,
            session_factory=session_factory,
        )


@pytest.fixture()
async def rabbit_client(clean_votes_table, integration_engine, available_games, rabbitmq_available):
    """Real routes + the GENUINE RabbitEventPublisher against a live broker."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.config import settings
    from app.events import RabbitEventPublisher

    session_factory = async_sessionmaker(integration_engine, expire_on_commit=False)
    identity = {"claims": claims()}

    publisher = RabbitEventPublisher()
    await publisher.start()
    try:
        app = _votes_app(session_factory, identity, publisher)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={"Authorization": "Bearer integration-token"},
        ) as client:
            yield SimpleNamespace(
                client=client,
                identity=identity,
                session_factory=session_factory,
                url=_broker_url(),
                exchange=settings.rabbitmq_exchange,
            )
    finally:
        await publisher.stop()
