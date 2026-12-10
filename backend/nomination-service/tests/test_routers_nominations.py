"""Route-level tests for /api/nominations.

The DB session is stubbed at its boundary (persistence is proven against real
Postgres in tests/integration); everything else runs for real: the Steam
client issues genuine httpx calls to the local fake Steam server, and the
publisher boundary records the exact LiveEvent data the route would publish.
"""

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError

import app.routers.nominations as noms
from app.models import Nomination


class FakeSession:
    """Mimics the parts of AsyncSession the nomination routes touch."""

    def __init__(self, rows=None, count=None, single=None, duplicate=False):
        self.rows = list(rows or [])
        self.count = count  # value returned by scalar() (per-user count)
        self.single = single  # value returned by get()
        self.duplicate = duplicate  # commit raises IntegrityError
        self.added = []
        self.deleted = []
        self.commits = 0
        self.rollbacks = 0
        self.refreshed = []
        self.store = {r.id: r for r in self.rows}

    def add(self, obj):
        self.added.append(obj)

    async def scalar(self, stmt):
        return self.count

    async def scalars(self, stmt):
        return self.rows

    async def get(self, model, pk):
        return self.single

    async def commit(self):
        if self.duplicate:
            raise IntegrityError("INSERT ...", {}, Exception("duplicate key value"))
        self.commits += 1
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()
            if getattr(obj, "created_at", None) is None:
                obj.created_at = datetime.now(timezone.utc)
            self.store[obj.id] = obj

    async def rollback(self):
        self.rollbacks += 1

    async def refresh(self, obj):
        self.refreshed.append(obj)

    async def delete(self, obj):
        self.deleted.append(obj)


class RecordingPublisher:
    """Stands in for RabbitEventPublisher at the app.state boundary."""

    def __init__(self):
        self.published = []

    async def publish(self, event_type, night_id, data):
        self.published.append((event_type, night_id, data))
        return None


def _nomination(owner="u1", **overrides):
    n = Nomination(
        id=uuid.uuid4(),
        night_id="n1",
        steam_app_id=271590,
        game_name="Elden Ring",
        image_url="img/elden.jpg",
        nominated_by=owner,
        nominated_by_name="alice",
        created_at=datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc),
    )
    for key, value in overrides.items():
        setattr(n, key, value)
    return n


MEMBER = {"sub": "u1", "preferred_username": "alice", "realm_access": {"roles": ["member"]}}
HOST = {"sub": "u2", "preferred_username": "bob", "realm_access": {"roles": ["host"]}}


def _make_app(db, claims):
    app = FastAPI()
    app.include_router(noms.router, prefix="/api/nominations")
    app.dependency_overrides[noms.get_session] = lambda: db
    app.dependency_overrides[noms.require_member] = lambda: claims
    publisher = RecordingPublisher()
    app.state.event_publisher = publisher
    return app, publisher


async def _client(app):
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


def _steam_game_response(app_id=271590, name="Elden Ring", image="img/elden.jpg"):
    """Canned /api/appdetails payload the local fake Steam server serves."""
    return {
        str(app_id): {
            "success": True,
            "data": {"type": "game", "name": name, "header_image": image},
        }
    }


# --- POST /api/nominations --------------------------------------------------


async def test_create_201_resolves_game_server_side_and_publishes(steam_server, monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/appdetails"] = (200, _steam_game_response())

    db = FakeSession(count=0)
    app, publisher = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})

    assert r.status_code == 201, r.text
    body = r.json()
    uuid.UUID(body["id"])
    # Name/image come from Steam, never from the client.
    assert body["game_name"] == "Elden Ring"
    assert body["image_url"] == "img/elden.jpg"
    assert body["nominated_by"] == "u1"
    assert body["nominated_by_name"] == "alice"
    assert len(db.added) == 1
    assert db.commits == 1
    assert len(publisher.published) == 1
    event_type, night_id, data = publisher.published[0]
    assert event_type == noms.GAME_NOMINATED
    assert night_id == "n1"
    assert data["game_name"] == "Elden Ring"
    assert data["steam_app_id"] == 271590
    assert data["nominated_by"] == "u1"


async def test_create_rejects_client_injected_fields(steam_server, monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/appdetails"] = (200, _steam_game_response())
    db = FakeSession(count=0)
    app, _ = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.post(
            "/api/nominations",
            json={"night_id": "n1", "steam_app_id": 271590, "game_name": "injected"},
        )
    assert r.status_code == 422


async def test_create_per_user_limit_409(steam_server, monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/appdetails"] = (200, _steam_game_response())
    from app.config import settings

    db = FakeSession(count=settings.max_nominations_per_user)
    app, publisher = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    assert r.status_code == 409
    assert "at most" in r.json()["detail"]
    assert db.commits == 0
    assert publisher.published == []


async def test_create_unknown_steam_game_404(steam_server, monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/appdetails"] = (
        200,
        {"424242": {"success": False, "error": "unavailable"}},
    )
    db = FakeSession(count=0)
    app, publisher = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 424242})
    assert r.status_code == 404
    assert r.json()["detail"] == "Unknown Steam game"
    assert db.commits == 0
    assert publisher.published == []


async def test_create_non_game_type_404(steam_server, monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/appdetails"] = (
        200,
        {"333": {"success": True, "data": {"type": "dlc", "name": "A DLC"}}},
    )
    db = FakeSession(count=0)
    app, _ = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 333})
    assert r.status_code == 404


@pytest.mark.parametrize("bad_url", ["http://127.0.0.1:9"])
async def test_create_steam_unavailable_502(monkeypatch, bad_url):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", bad_url)
    db = FakeSession(count=0)
    app, publisher = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    assert r.status_code == 502
    assert db.commits == 0
    assert publisher.published == []


async def test_create_duplicate_game_night_409_and_rollback(steam_server, monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/appdetails"] = (200, _steam_game_response())
    db = FakeSession(count=0, duplicate=True)
    app, publisher = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    assert r.status_code == 409
    assert r.json()["detail"] == "This game is already nominated for this night"
    assert db.rollbacks == 1
    assert publisher.published == []


async def test_create_token_without_subject_401(steam_server, monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/appdetails"] = (200, _steam_game_response())
    db = FakeSession(count=0)
    app, _ = _make_app(db, {"realm_access": {"roles": ["member"]}})  # no sub
    async with await _client(app) as client:
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    assert r.status_code == 401
    assert r.json()["detail"] == "Token has no subject"


# --- DELETE /api/nominations/{id} -------------------------------------------


async def test_delete_own_204_and_publishes_withdrawn():
    n = _nomination(owner="u1")
    db = FakeSession(single=n)
    app, publisher = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.delete(f"/api/nominations/{n.id}")
    assert r.status_code == 204
    assert len(db.deleted) == 1
    assert db.commits == 1
    event_type, night_id, data = publisher.published[0]
    assert event_type == noms.NOMINATION_WITHDRAWN
    assert night_id == "n1"
    assert data["id"] == str(n.id)
    assert data["game_name"] == "Elden Ring"


async def test_delete_missing_404():
    db = FakeSession(single=None)
    app, publisher = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.delete(f"/api/nominations/{uuid.uuid4()}")
    assert r.status_code == 404
    assert db.commits == 0
    assert publisher.published == []


async def test_delete_other_users_nomination_403():
    n = _nomination(owner="someone-else")
    db = FakeSession(single=n)
    app, publisher = _make_app(db, MEMBER)  # u1 is not a host
    async with await _client(app) as client:
        r = await client.delete(f"/api/nominations/{n.id}")
    assert r.status_code == 403
    assert r.json()["detail"] == "Not your nomination"
    assert db.commits == 0
    assert publisher.published == []


async def test_host_can_delete_any_nomination():
    n = _nomination(owner="someone-else")
    db = FakeSession(single=n)
    app, publisher = _make_app(db, HOST)
    async with await _client(app) as client:
        r = await client.delete(f"/api/nominations/{n.id}")
    assert r.status_code == 204
    event_type, _, data = publisher.published[0]
    assert event_type == noms.NOMINATION_WITHDRAWN
    assert data["nominated_by"] == "someone-else"


# --- GET /api/nominations ----------------------------------------------------


async def test_list_returns_rows_serialized():
    rows = [_nomination(game_name="A"), _nomination(steam_app_id=570, game_name="B")]
    db = FakeSession(rows=rows)
    app, _ = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.get("/api/nominations", params={"night_id": "n1"})
    assert r.status_code == 200
    body = r.json()
    assert [item["game_name"] for item in body] == ["A", "B"]
    assert all(item["id"] for item in body)


async def test_list_requires_night_id():
    db = FakeSession()
    app, _ = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.get("/api/nominations")
    assert r.status_code == 422


# --- GET /api/nominations/games/search ---------------------------------------


async def test_search_happy_path(steam_server, monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", steam_server.url)
    steam_server.state["responses"]["/api/storesearch/"] = (
        200,
        {
            "items": [
                {"type": "app", "id": 271590, "name": "Elden Ring", "tiny_image": "a.jpg"},
                {"type": "app", "id": 1245620, "name": "Baldur's Gate 3", "tiny_image": "b.jpg"},
            ]
        },
    )
    db = FakeSession()
    app, _ = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.get("/api/nominations/games/search", params={"q": "elden", "limit": 5})
    assert r.status_code == 200
    assert [g["name"] for g in r.json()] == ["Elden Ring", "Baldur's Gate 3"]


@pytest.mark.parametrize(
    "params", [{"q": "e"}, {"q": "elden", "limit": 0}, {"q": "elden", "limit": 26}]
)
async def test_search_validation_422(params):
    db = FakeSession()
    app, _ = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.get("/api/nominations/games/search", params=params)
    assert r.status_code == 422


async def test_search_steam_unavailable_502(monkeypatch):
    monkeypatch.setattr(noms.steam.settings, "steam_store_url", "http://127.0.0.1:9")
    db = FakeSession()
    app, _ = _make_app(db, MEMBER)
    async with await _client(app) as client:
        r = await client.get("/api/nominations/games/search", params={"q": "elden"})
    assert r.status_code == 502
