"""Full-app wiring tests: health endpoints, router registration, auth active,
lifespan start/stop.

Uses the real app from app.main WITHOUT running the real lifespan side effects
(no migrations, no broker). The engine boundary is stubbed so the healthz
database check is deterministic; vote routes are hit without/with garbage
credentials to prove the auth dependency is wired in.
"""

import httpx
import pytest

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

    async def scalars(self, *args, **kwargs):
        return []


class StubEngine:
    def __init__(self, fail=False):
        self.fail = fail
        self.disposed = False

    def connect(self):
        return _StubConnection(self.fail)

    async def dispose(self):
        self.disposed = True


class FakePublisher:
    def __init__(self, connected=True):
        self.is_connected = connected


async def _client():
    transport = httpx.ASGITransport(app=main.app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_healthz_ok_when_publisher_connected_and_db_up(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(fail=False))
    main.app.state.event_publisher = FakePublisher(connected=True)
    main.app.state.nomination_consumer = FakePublisher(connected=True)
    async with await _client() as client:
        r = await client.get("/healthz")
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "service": "voting-service"}
        # Prefix-scoped healthz must be registered, not shadowed by other routes.
        r = await client.get("/api/votes/healthz")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"


async def test_healthz_503_when_publisher_disconnected(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(fail=False))
    main.app.state.event_publisher = FakePublisher(connected=False)
    main.app.state.nomination_consumer = FakePublisher(connected=True)
    async with await _client() as client:
        r = await client.get("/healthz")
    assert r.status_code == 503
    assert r.json()["detail"] == "RabbitMQ publisher is not connected"


async def test_healthz_503_when_consumer_disconnected(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(fail=False))
    main.app.state.event_publisher = FakePublisher(connected=True)
    main.app.state.nomination_consumer = FakePublisher(connected=False)
    async with await _client() as client:
        r = await client.get("/healthz")
    assert r.status_code == 503
    assert r.json()["detail"] == "RabbitMQ consumer is not connected"


async def test_healthz_503_when_database_unavailable(monkeypatch):
    monkeypatch.setattr(main, "engine", StubEngine(fail=True))
    main.app.state.event_publisher = FakePublisher(connected=True)
    main.app.state.nomination_consumer = FakePublisher(connected=True)
    async with await _client() as client:
        r = await client.get("/healthz")
    assert r.status_code == 503
    assert r.json()["detail"] == "Database is unavailable"


async def test_vote_routes_require_auth():
    # No Authorization header at all: HTTPBearer(auto_error=True) rejects it
    # itself (403), before any DB work happens.
    async with await _client() as client:
        r = await client.get("/api/votes", params={"night_id": "n1"})
        assert r.status_code == 403
        r = await client.get("/api/votes/me", params={"night_id": "n1"})
        assert r.status_code == 403
        r = await client.post(
            "/api/votes",
            json={"night_id": "n1", "nomination_id": "00000000-0000-0000-0000-000000000001"},
        )
        assert r.status_code == 403
        r = await client.delete("/api/votes", params={"night_id": "n1"})
        assert r.status_code == 403

    # Garbage token: passes the bearer scheme, fails JWT decoding (401).
    headers = {"Authorization": "Bearer garbage.token.here"}
    async with await _client() as client:
        r = await client.get("/api/votes", params={"night_id": "n1"}, headers=headers)
        assert r.status_code == 401


def test_expected_routes_registered():
    routes = {
        (route.path, method)
        for route in main.app.routes
        for method in getattr(route, "methods", ())
    }
    assert ("/healthz", "GET") in routes
    assert ("/api/votes/healthz", "GET") in routes
    assert ("/api/votes", "GET") in routes
    assert ("/api/votes", "POST") in routes
    assert ("/api/votes", "DELETE") in routes
    assert ("/api/votes/me", "GET") in routes


def test_app_title_matches_service_name():
    from app.config import settings

    assert main.app.title == settings.service_name


# --- lifespan ----------------------------------------------------------------


class RecordingPublisher:
    """Records start/stop; stands in for both the publisher and the consumer."""

    instances = []

    def __init__(self):
        self.started = False
        self.stopped = False
        RecordingPublisher.instances.append(self)

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True


@pytest.fixture()
def lifespan_env(monkeypatch):
    RecordingPublisher.instances = []
    migrations = []
    engine = StubEngine()
    monkeypatch.setattr(main, "RabbitEventPublisher", RecordingPublisher)
    monkeypatch.setattr(main, "NominationConsumer", RecordingPublisher)
    monkeypatch.setattr(main, "_run_migrations", lambda: migrations.append(True))
    monkeypatch.setattr(main, "engine", engine)
    return migrations, engine


@pytest.mark.parametrize("run_migrations", [True, False])
async def test_lifespan_starts_and_stops_publisher(lifespan_env, monkeypatch, run_migrations):
    migrations, engine = lifespan_env
    monkeypatch.setattr(main.settings, "run_migrations", run_migrations)

    async with main.lifespan(main.app):
        publisher, consumer = RecordingPublisher.instances
        assert publisher.started is True
        assert consumer.started is True
        assert publisher.stopped is consumer.stopped is False
        assert main.app.state.event_publisher is publisher
        assert main.app.state.nomination_consumer is consumer
        assert migrations == ([True] if run_migrations else [])

    assert publisher.stopped is consumer.stopped is True
    assert engine.disposed is True


async def test_lifespan_order_migrations_then_publisher_then_consumer(monkeypatch):
    # The consumer writes to available_games, so it must only start once the
    # migrations have created that table.
    order = []

    class Recorder:
        def __init__(self, name):
            self.name = name

        async def start(self):
            order.append(f"{self.name}.start")

        async def stop(self):
            order.append(f"{self.name}.stop")

    monkeypatch.setattr(main.settings, "run_migrations", True)
    monkeypatch.setattr(main, "_run_migrations", lambda: order.append("migrations"))
    monkeypatch.setattr(main, "RabbitEventPublisher", lambda: Recorder("publisher"))
    monkeypatch.setattr(main, "NominationConsumer", lambda: Recorder("consumer"))
    monkeypatch.setattr(main, "engine", StubEngine())

    async with main.lifespan(main.app):
        assert order == ["migrations", "publisher.start", "consumer.start"]
    assert order[3:] == ["consumer.stop", "publisher.stop"]


async def test_lifespan_cleans_up_when_consumer_fails_to_start(lifespan_env, monkeypatch):
    # e.g. RabbitMQ goes away between the publisher and consumer connecting:
    # the already-open publisher connection and DB engine must not leak.
    _, engine = lifespan_env
    monkeypatch.setattr(main.settings, "run_migrations", False)

    class FailingConsumer(RecordingPublisher):
        async def start(self):
            raise OSError("broker unreachable")

    monkeypatch.setattr(main, "NominationConsumer", FailingConsumer)

    with pytest.raises(OSError):
        async with main.lifespan(main.app):
            pytest.fail("app must not start when the consumer cannot")

    publisher, consumer = RecordingPublisher.instances
    assert publisher.started is True
    assert publisher.stopped is consumer.stopped is True
    assert engine.disposed is True


async def test_lifespan_cleans_up_even_when_app_raises(lifespan_env, monkeypatch):
    _, engine = lifespan_env
    monkeypatch.setattr(main.settings, "run_migrations", False)

    with pytest.raises(RuntimeError):
        async with main.lifespan(main.app):
            raise RuntimeError("boom")

    publisher, consumer = RecordingPublisher.instances
    assert publisher.stopped is consumer.stopped is True
    assert engine.disposed is True
