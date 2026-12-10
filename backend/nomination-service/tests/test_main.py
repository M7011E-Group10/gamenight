"""Full-app wiring tests: health endpoints, router registration, auth active.

Uses the real app from app.main WITHOUT running its lifespan (no migrations,
no broker). The engine boundary is stubbed so the healthz database check is
deterministic; nomination routes are hit without/with garbage credentials to
prove the auth dependency is wired in.
"""

import httpx

import app.main as main


class _StubConnection:
    def __init__(self, fail):
        self.fail = fail

    async def __aenter__(self):
        if self.fail:
            raise OSError("connection refused")
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, *args, **kwargs):
        pass


class StubEngine:
    def __init__(self, fail=False):
        self.fail = fail

    def connect(self):
        return _StubConnection(self.fail)


class FakePublisher:
    def __init__(self, connected=True):
        self.is_connected = connected


async def _client():
    transport = httpx.ASGITransport(app=main.app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_healthz_ok_when_publisher_connected_and_db_up(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(fail=False))
    main.app.state.event_publisher = FakePublisher(connected=True)
    async with await _client() as client:
        r = await client.get("/healthz")
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "service": "nomination-service"}
        # Prefix-scoped healthz must be registered, not shadowed by other routes.
        r = await client.get("/api/nominations/healthz")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"


async def test_healthz_503_when_publisher_disconnected(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(fail=False))
    main.app.state.event_publisher = FakePublisher(connected=False)
    async with await _client() as client:
        r = await client.get("/healthz")
    assert r.status_code == 503
    assert r.json()["detail"] == "RabbitMQ publisher is not connected"


async def test_healthz_503_when_database_unavailable(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(fail=True))
    main.app.state.event_publisher = FakePublisher(connected=True)
    async with await _client() as client:
        r = await client.get("/healthz")
    assert r.status_code == 503
    assert r.json()["detail"] == "Database is unavailable"


async def test_nomination_routes_require_auth():
    # No Authorization header at all: HTTPBearer(auto_error=True) rejects it
    # itself (403), before any DB work happens.
    async with await _client() as client:
        r = await client.get("/api/nominations", params={"night_id": "n1"})
        assert r.status_code == 403
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 1})
        assert r.status_code == 403

    # Garbage token: passes the bearer scheme, fails JWT decoding (401).
    headers = {"Authorization": "Bearer garbage.token.here"}
    async with await _client() as client:
        r = await client.get("/api/nominations", params={"night_id": "n1"}, headers=headers)
        assert r.status_code == 401


def test_expected_routes_registered():
    paths = {route.path for route in main.app.routes}
    assert "/healthz" in paths
    assert "/api/nominations/healthz" in paths
    assert "/api/nominations" in paths
    assert "/api/nominations/{nomination_id}" in paths
    assert "/api/nominations/games/search" in paths


def test_app_title_matches_service_name():
    from app.config import settings

    assert main.app.title == settings.service_name
