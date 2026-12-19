"""Full-app wiring tests: health endpoints, router order, auth active.

Uses the real app from app.main (DATABASE_URL is set by conftest; the engine
never connects at import time). Night routes are hit WITHOUT a token to prove
the auth dependency is wired in.
"""

import uuid

import httpx


async def _client():
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_health_endpoints():
    from app import main

    class HealthyConnection:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def scalar(self, *_args, **_kwargs):
            return True

        async def execute(self, *_args, **_kwargs):
            return None

    class HealthyEngine:
        def connect(self):
            return HealthyConnection()

    original_engine = main.engine
    main.engine = HealthyEngine()
    async with await _client() as client:
        try:
            r = await client.get("/healthz")
            assert r.status_code == 200
            assert r.json()["status"] == "ok"
            r = await client.get("/api/nights/healthz")
            assert r.status_code == 200
            assert r.json()["status"] == "ok"
        finally:
            main.engine = original_engine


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
