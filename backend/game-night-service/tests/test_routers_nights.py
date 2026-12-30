"""Route-level tests for /api/nights with DB and event boundaries stubbed."""

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

import app.routers.nights as nights_router
from app.models import GameNight


class FakeScalars:
    def __init__(self, items):
        self._items = items

    def all(self):
        return list(self._items)


class FakeResult:
    def __init__(self, items=None, single=None):
        self._scalars = FakeScalars(items or [])
        self._single = single

    def scalars(self):
        return self._scalars

    def scalar_one_or_none(self):
        return self._single


class FakeDB:
    """Mimics the parts of AsyncSession the routes touch."""

    def __init__(self, rows=None, single=None):
        self.rows = rows or []
        self.single = single
        self.added = []
        self.commits = 0
        self.refreshed = []

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.commits += 1

    async def refresh(self, obj):
        # Simulate column defaults being applied at flush time.
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(timezone.utc)
        self.refreshed.append(obj)

    async def execute(self, stmt):
        return FakeResult(items=self.rows, single=self.single)


def _make_app(db):
    app = FastAPI()
    app.include_router(nights_router.router, prefix="/api/nights")
    app.dependency_overrides[nights_router.get_db] = lambda: db
    app.dependency_overrides[nights_router.get_current_user] = lambda: {
        "sub": "u1",
        "preferred_username": "member",
        "realm_access": {"roles": ["member"]},
    }
    return app


async def _client(app):
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


PAYLOAD = {"title": "Friday night", "date": "2026-12-12T18:00:00+01:00"}


async def test_create_night_201_and_publishes_event(monkeypatch):
    db = FakeDB()
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(nights_router, "publish_live_event", publish)

    async with await _client(_make_app(db)) as client:
        r = await client.post("/api/nights", json=PAYLOAD)

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["title"] == "Friday night"
    uuid.UUID(body["id"])
    assert body["created_at"]
    assert len(db.added) == 1
    assert db.commits == 1
    # Best-effort publish with the shared LiveEvent envelope.
    publish.assert_awaited_once()
    args = publish.await_args.args
    assert args[0] == "game.night.created"
    assert args[1] == uuid.UUID(body["id"])
    assert args[2]["title"] == "Friday night"


@pytest.mark.parametrize("field, too_long", [("title", "a" * 201), ("location", "a" * 301)])
async def test_create_night_rejects_values_longer_than_the_column(field, too_long):
    db = FakeDB()

    async with await _client(_make_app(db)) as client:
        r = await client.post("/api/nights", json={**PAYLOAD, field: too_long})

    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", field]
    assert db.commits == 0


async def test_create_night_allows_member_role(monkeypatch):
    app = _make_app(FakeDB())
    app.dependency_overrides[nights_router.get_current_user] = lambda: {
        "sub": "member",
        "realm_access": {"roles": ["member"]},
    }

    async with await _client(app) as client:
        response = await client.post("/api/nights", json=PAYLOAD)

    assert response.status_code == 201
    assert response.json()["host"] == "member"


async def test_list_nights_returns_rows():
    g = GameNight(
        id=uuid.uuid4(),
        title="A",
        date=datetime(2026, 12, 8, 18, 0),
        created_at=datetime(2026, 12, 8, 17, 0),
    )
    db = FakeDB(rows=[g])
    async with await _client(_make_app(db)) as client:
        r = await client.get("/api/nights")
    assert r.status_code == 200
    assert [item["title"] for item in r.json()] == ["A"]


async def test_get_night_by_id_found():
    g = GameNight(
        id=uuid.uuid4(),
        title="B",
        date=datetime(2026, 12, 9, 18, 0),
        created_at=datetime(2026, 12, 9, 17, 0),
    )
    db = FakeDB(single=g)
    async with await _client(_make_app(db)) as client:
        r = await client.get(f"/api/nights/{g.id}")
    assert r.status_code == 200
    assert r.json()["title"] == "B"


async def test_get_night_by_id_missing_404():
    db = FakeDB(single=None)
    async with await _client(_make_app(db)) as client:
        r = await client.get(f"/api/nights/{uuid.uuid4()}")
    assert r.status_code == 404
    assert r.json()["detail"] == "Game night not found"
