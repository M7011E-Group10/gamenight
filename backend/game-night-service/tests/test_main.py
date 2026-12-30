"""Full-app wiring tests: health endpoints, router order, auth active.

Uses the real app from app.main (DATABASE_URL is set by conftest; the engine
never connects at import time). Night routes are hit WITHOUT a token to prove
the auth dependency is wired in.
"""

import uuid

import httpx
import pytest

from app import main


async def _client():
    transport = httpx.ASGITransport(app=main.app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


class StubConnection:
    def __init__(self, table_exists):
        self._table_exists = table_exists

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def scalar(self, *_args, **_kwargs):
        return self._table_exists

    async def execute(self, *_args, **_kwargs):
        return None


class StubEngine:
    """Stands in for the SQLAlchemy engine: healthy, table missing, or down."""

    def __init__(self, table_exists=True, error=None):
        self._table_exists = table_exists
        self._error = error
        self.disposed = False

    def connect(self):
        if self._error:
            raise self._error
        return StubConnection(self._table_exists)

    async def dispose(self):
        self.disposed = True


@pytest.mark.parametrize("path", ["/healthz", "/api/nights/healthz"])
async def test_healthz_ok_when_table_is_readable(monkeypatch, path):
    monkeypatch.setattr(main, "engine", StubEngine())

    async with await _client() as client:
        r = await client.get(path)

    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "game-night-service"}


async def test_healthz_503_when_table_is_missing(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(table_exists=False))

    async with await _client() as client:
        r = await client.get("/healthz")

    assert r.status_code == 503
    assert r.json()["detail"] == "game_nights table is unavailable"


async def test_healthz_503_when_database_is_unreachable(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(error=ConnectionError("db down")))

    async with await _client() as client:
        r = await client.get("/healthz")

    assert r.status_code == 503
    assert r.json()["detail"] == "Database is unavailable"


@pytest.mark.parametrize("run_migrations", [True, False])
async def test_lifespan_runs_migrations_only_when_enabled(monkeypatch, run_migrations):
    migrations = []
    engine = StubEngine()
    monkeypatch.setattr(main.settings, "run_migrations", run_migrations)
    monkeypatch.setattr(main, "_run_migrations", lambda: migrations.append(True))
    monkeypatch.setattr(main, "engine", engine)

    async with main.lifespan(main.app):
        assert migrations == ([True] if run_migrations else [])

    assert engine.disposed is True


async def test_root_info_endpoint():
    async with await _client() as client:
        r = await client.get("/api/nights/info")
        assert r.status_code == 200
        body = r.json()
        assert body["service"] == "game-night-service"
        assert body["prefix"] == "/api/nights"


async def test_night_routes_require_auth():
    async with await _client() as client:
        r = await client.get("/api/nights")
        assert r.status_code == 401
        r = await client.post("/api/nights", json={"title": "t", "date": "2026-12-12T18:00:00Z"})
        assert r.status_code == 401
        r = await client.get(f"/api/nights/{uuid.uuid4()}")
        # Auth runs before the DB lookup: 401, not 404.
        assert r.status_code == 401
