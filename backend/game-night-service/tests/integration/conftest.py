"""Postgres-backed integration layer for /api/nights.

Answers "does it work against a real database?": runs the actual alembic
migration into a throwaway schema on the project's Postgres (the
gamenight-postgres service in docker-compose.yml) and drives the real routes
over real sessions. Everything else stays stubbed at its boundary — Keycloak
auth and RabbitMQ publishing have their own suites.

Skips cleanly when Postgres is unreachable (a real asyncpg probe, not just a
TCP check), so the unit layer remains runnable without Docker.

Environment overrides:
  INTEGRATION_DATABASE_URL  default postgresql+asyncpg://elias:jahlmar@localhost:5432/gamenight
                            (matches gamenight-postgres' published port in docker-compose.yml)
  INTEGRATION_DB_SCHEMA     default nights_test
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


# backend/game-night-service (two levels up from tests/integration/)
SERVICE_ROOT = Path(__file__).resolve().parents[2]

_DEFAULT_URL = "postgresql+asyncpg://elias:jahlmar@localhost:5432/gamenight"


def _db_url() -> str:
    return os.environ.get("INTEGRATION_DATABASE_URL", _DEFAULT_URL)


def _schema() -> str:
    # Never fall back to DB_SCHEMA: migrated_schema DROPs this schema, and
    # "nights" is the one the docker-compose dev stack keeps its data in.
    return os.environ.get("INTEGRATION_DB_SCHEMA", "nights_test")


def _raw_dsn() -> str:
    """Plain DSN for asyncpg (no SQLAlchemy +driver suffix)."""
    return _db_url().replace("+asyncpg", "")


# GameNight's table is qualified with settings.db_schema (pinned "nights" by the
# unit bootstrap), while this layer migrates into a throwaway schema. Point the
# app at it before any app.* import so ORM queries resolve against that schema.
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
def migrated_schema(postgres_available):
    """Run `alembic upgrade head` into a fresh throwaway schema (real migration).

    The schema is dropped first so every session rebuilds it from zero — the
    test then verifies exactly what the migration produces.
    """
    import asyncpg

    from app.config import settings

    # If app.config was imported before this conftest, the routes would write to
    # the real schema while the tests clean the throwaway one.
    assert settings.db_schema == _schema(), "app.config was loaded with the wrong DB_SCHEMA"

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
    """Own engine bound to the throwaway schema.

    Mirrors app.database's per-connection setup (CREATE SCHEMA + search_path).
    NullPool: a fresh connection per checkout, so no asyncpg connection is ever
    pinned to a previous test's event loop (pytest-asyncio uses function-scoped
    loops here).
    """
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
async def clean_nights_table(integration_engine):
    """Each test starts from an empty game_nights table (deterministic ordering)."""
    from sqlalchemy import text

    async with integration_engine.connect() as conn:
        await conn.execute(text("TRUNCATE game_nights"))
        await conn.commit()
    yield


@pytest.fixture()
async def nights_client(clean_nights_table, integration_engine, monkeypatch):
    """Real routes over real Postgres sessions.

    Stubs only at boundaries covered elsewhere: get_current_user (auth suite)
    and publish_live_event (events suite — recorded here so tests can assert
    the envelope the route would have published).
    """
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker

    import app.routers.nights as nights_router
    from app.models import GameNight  # noqa: F401  (register model metadata)

    session_factory = async_sessionmaker(integration_engine, expire_on_commit=False)

    async def _real_get_db():
        async with session_factory() as session:
            yield session

    published: list[tuple] = []

    async def _record_publish(event_type, night_id, data):
        published.append((event_type, night_id, data))
        return True

    monkeypatch.setattr(nights_router, "publish_live_event", _record_publish)

    app = FastAPI()
    app.include_router(nights_router.router, prefix="/api/nights")
    app.dependency_overrides[nights_router.get_db] = _real_get_db
    app.dependency_overrides[nights_router.get_current_user] = lambda: {
        "sub": "integration",
        "realm_access": {"roles": ["host", "member"]},
    }

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield SimpleNamespace(
            client=client,
            published=published,
            session_factory=session_factory,
        )
