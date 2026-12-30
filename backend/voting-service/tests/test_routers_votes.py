"""Route-level tests for /api/votes.

The DB session is replaced at its boundary by an in-memory FakeSession that
interprets the route's real SQLAlchemy statements (persistence and the real
ON CONFLICT behaviour are proven against Postgres in tests/integration).
The FakeSession also holds the available_games read model (A, B and C on
night n1 by default), which the nomination check queries locally. The
publisher boundary records the exact LiveEvent data the route would publish.
"""

import itertools
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Insert

import app.routers.votes as votes
from app.models import Vote

_COLUMNS = ("id", "night_id", "nomination_id", "voter_id", "created_at", "updated_at")
_clock = itertools.count()


def _now():
    # Strictly increasing timestamps so "updated_at moved" is observable.
    return datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc) + timedelta(seconds=next(_clock))


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class FakeSession:
    """In-memory stand-in for AsyncSession, scoped to what the vote routes do.

    Rows live in self.rows (the "database"); ORM objects live in an identity
    map like SQLAlchemy's, so an object loaded before an upsert stays stale
    until refresh() — exactly the behaviour cast_vote has to handle.
    """

    def __init__(self, available=None):
        # available_games read model: {(night_id, nomination_id)}
        self.available: set[tuple[str, uuid.UUID]] = (
            set(available)
            if available is not None
            else {("n1", g) for g in (GAME_A, GAME_B, GAME_C)}
        )
        self.available_lookups = 0
        self.rows: dict[uuid.UUID, dict] = {}
        self.identity: dict[uuid.UUID, Vote] = {}
        self.pending_deletes: list[Vote] = []
        self.inserts = []
        self.commits = 0
        self.refreshed = []

    # -- helpers ------------------------------------------------------------

    def seed(self, night_id, voter_id, nomination_id):
        ts = _now()
        row = {
            "id": uuid.uuid4(),
            "night_id": night_id,
            "nomination_id": nomination_id,
            "voter_id": voter_id,
            "created_at": ts,
            "updated_at": ts,
        }
        self.rows[row["id"]] = row
        return row

    def votes_of(self, voter_id, night_id="n1"):
        return [
            r for r in self.rows.values() if r["voter_id"] == voter_id and r["night_id"] == night_id
        ]

    def add(self, obj):
        self.available.add((obj.night_id, obj.nomination_id))

    def _load(self, row):
        obj = self.identity.get(row["id"])
        if obj is None:
            obj = Vote(**row)
            self.identity[row["id"]] = obj
        return obj

    @staticmethod
    def _params(stmt):
        return stmt.compile(dialect=postgresql.dialect()).params

    # -- AsyncSession surface ----------------------------------------------

    async def scalar(self, stmt):
        params = self._params(stmt)
        if isinstance(stmt, Insert):
            self.inserts.append(stmt)
            return self._upsert(params)
        if "nomination_id_1" in params:
            # SELECT nomination_id FROM available_games WHERE nomination_id=? AND night_id=?
            self.available_lookups += 1
            key = (params["night_id_1"], params["nomination_id_1"])
            return key[1] if key in self.available else None
        for row in self.rows.values():
            if row["night_id"] == params["night_id_1"] and row["voter_id"] == params["voter_id_1"]:
                return self._load(row)
        return None

    def _upsert(self, params):
        # INSERT ... ON CONFLICT ON CONSTRAINT uq_votes_night_voter DO UPDATE
        for row in self.rows.values():
            if row["night_id"] == params["night_id"] and row["voter_id"] == params["voter_id"]:
                row["nomination_id"] = params["param_1"]
                row["updated_at"] = _now()
                return row["id"]  # RETURNING id yields the EXISTING row's id
        ts = _now()
        row = {key: params[key] for key in ("id", "night_id", "nomination_id", "voter_id")}
        row.update(created_at=ts, updated_at=ts)
        self.rows[row["id"]] = row
        return row["id"]

    async def execute(self, stmt):
        # Only the tally query goes through execute().
        night_id = self._params(stmt)["night_id_1"]
        counts: dict[uuid.UUID, int] = {}
        for row in self.rows.values():
            if row["night_id"] == night_id:
                counts[row["nomination_id"]] = counts.get(row["nomination_id"], 0) + 1
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        return _Result(ordered)

    async def get(self, model, pk):
        row = self.rows.get(pk)
        return self._load(row) if row is not None else None

    async def refresh(self, obj):
        for key in _COLUMNS:
            setattr(obj, key, self.rows[obj.id][key])
        self.refreshed.append(obj)

    async def delete(self, obj):
        self.pending_deletes.append(obj)

    async def commit(self):
        for obj in self.pending_deletes:
            self.rows.pop(obj.id, None)
            self.identity.pop(obj.id, None)
        self.pending_deletes.clear()
        self.commits += 1


class RecordingPublisher:
    """Stands in for RabbitEventPublisher at the app.state boundary."""

    def __init__(self, fail=False):
        self.published = []
        self.fail = fail

    async def publish(self, event_type, night_id, data):
        if self.fail:
            raise ConnectionError("broker gone")
        self.published.append((event_type, night_id, data))
        return None


MEMBER = {"sub": "u1", "preferred_username": "alice", "realm_access": {"roles": ["member"]}}
AUTH = {"Authorization": "Bearer user-token"}
GAME_A = uuid.UUID("00000000-0000-0000-0000-00000000000a")
GAME_B = uuid.UUID("00000000-0000-0000-0000-00000000000b")
GAME_C = uuid.UUID("00000000-0000-0000-0000-00000000000c")


def _make_app(db, claims=MEMBER, publisher=None):
    app = FastAPI()
    app.include_router(votes.router, prefix="/api/votes")
    app.dependency_overrides[votes.get_session] = lambda: db
    app.dependency_overrides[votes.require_member] = lambda: claims
    publisher = publisher or RecordingPublisher()
    app.state.event_publisher = publisher
    return app, publisher


async def _client(app):
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def _cast(app, nomination_id, night_id="n1", headers=AUTH):
    async with await _client(app) as client:
        return await client.post(
            "/api/votes",
            json={"night_id": night_id, "nomination_id": str(nomination_id)},
            headers=headers,
        )


# --- POST /api/votes: casting ------------------------------------------------


async def test_first_vote_persists_and_publishes_vote_cast():
    db = FakeSession()
    app, publisher = _make_app(db)
    r = await _cast(app, GAME_A)

    assert r.status_code == 200, r.text
    body = r.json()
    uuid.UUID(body["id"])
    assert body["night_id"] == "n1"
    assert body["nomination_id"] == str(GAME_A)
    assert "voter_id" not in body
    assert db.commits == 1
    (row,) = db.votes_of("u1")
    assert row["nomination_id"] == GAME_A

    assert publisher.published == [
        (
            votes.VOTE_CAST,
            "n1",
            {
                "nomination_id": str(GAME_A),
                "vote_count": 1,
                "previous_nomination_id": None,
                "previous_vote_count": None,
                "total_votes": 1,
            },
        )
    ]


async def test_voter_comes_from_token_subject():
    db = FakeSession()
    app, _ = _make_app(db, claims={**MEMBER, "sub": "token-user"})
    r = await _cast(app, GAME_A)
    assert r.status_code == 200
    assert len(db.votes_of("token-user")) == 1
    assert db.votes_of("u1") == []


async def test_missing_read_model_entry_is_verified_against_nomination_service(monkeypatch):
    monkeypatch.setattr(votes.settings, "validate_nomination_fallback", True)
    db = FakeSession(available=set())
    monkeypatch.setattr(
        votes,
        "_fetch_nominations",
        AsyncMock(return_value=[{"id": str(GAME_A)}]),
    )
    app, publisher = _make_app(db)

    r = await _cast(app, GAME_A)

    assert r.status_code == 200
    assert ("n1", GAME_A) in db.available
    assert db.commits == 2
    assert len(publisher.published) == 1


@pytest.fixture()
def nomination_service(monkeypatch):
    """Fake nomination-service: the real httpx client runs, only the wire is replaced.

    Set .handler to choose the reply; .requests records what was sent.
    """
    fake = SimpleNamespace(requests=[], handler=lambda request: httpx.Response(200, json=[]))

    def handle(request):
        fake.requests.append(request)
        return fake.handler(request)

    class FakeWireClient(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(handle), **kwargs)

    # Swap the module's httpx reference, not httpx.AsyncClient itself: these
    # tests use the real AsyncClient to call the app.
    fake_httpx = SimpleNamespace(
        AsyncClient=FakeWireClient,
        HTTPError=httpx.HTTPError,
        HTTPStatusError=httpx.HTTPStatusError,
    )
    monkeypatch.setattr(votes, "httpx", fake_httpx)
    monkeypatch.setattr(votes.settings, "validate_nomination_fallback", True)
    monkeypatch.setattr(votes.settings, "nomination_service_url", "http://nominations.test/")
    return fake


async def test_fallback_forwards_callers_token_to_nomination_service(nomination_service):
    nomination_service.handler = lambda request: httpx.Response(200, json=[{"id": str(GAME_A)}])
    app, _ = _make_app(FakeSession(available=set()))

    r = await _cast(app, GAME_A)

    assert r.status_code == 200, r.text
    (request,) = nomination_service.requests
    assert str(request.url) == "http://nominations.test/api/nominations?night_id=n1"
    assert request.headers["Authorization"] == AUTH["Authorization"]


async def test_fallback_404_when_nomination_service_does_not_know_the_game(nomination_service):
    nomination_service.handler = lambda request: httpx.Response(200, json=[{"id": str(GAME_B)}])
    db = FakeSession(available=set())
    app, publisher = _make_app(db)

    r = await _cast(app, GAME_A)

    assert r.status_code == 404
    assert db.rows == {}
    assert publisher.published == []


async def test_fallback_without_authorization_header_401(nomination_service):
    app, _ = _make_app(FakeSession(available=set()))

    r = await _cast(app, GAME_A, headers={})

    assert r.status_code == 401
    assert nomination_service.requests == []


def _refuse_connection(request):
    raise httpx.ConnectError("connection refused", request=request)


@pytest.mark.parametrize(
    "handler, expected_status",
    [
        pytest.param(lambda request: httpx.Response(401), 401, id="token-rejected"),
        pytest.param(lambda request: httpx.Response(403), 403, id="forbidden"),
        pytest.param(lambda request: httpx.Response(500), 503, id="server-error"),
        pytest.param(_refuse_connection, 503, id="unreachable"),
        pytest.param(lambda request: httpx.Response(200, text="<html>"), 503, id="not-json"),
        pytest.param(lambda request: httpx.Response(200, json={}), 502, id="not-a-list"),
    ],
)
async def test_fallback_failure_is_reported_and_stores_no_vote(
    nomination_service, handler, expected_status
):
    nomination_service.handler = handler
    db = FakeSession(available=set())
    app, publisher = _make_app(db)

    r = await _cast(app, GAME_A)

    assert r.status_code == expected_status
    assert db.rows == {}
    assert publisher.published == []


async def test_upsert_targets_one_vote_per_voter_constraint():
    """The one-vote-per-user rule is enforced by the database: the insert must
    upsert on (night_id, voter_id) instead of adding a second row."""
    db = FakeSession()
    app, _ = _make_app(db)
    await _cast(app, GAME_A)

    (stmt,) = db.inserts
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT ON CONSTRAINT uq_votes_night_voter DO UPDATE" in sql
    assert "SET nomination_id = " in sql
    assert "updated_at = now()" in sql


# --- POST /api/votes: changing a vote ------------------------------------------


async def test_changing_vote_moves_it_instead_of_adding_one():
    db = FakeSession()
    existing = db.seed("n1", "u1", GAME_A)
    db.seed("n1", "u2", GAME_A)
    app, publisher = _make_app(db)

    r = await _cast(app, GAME_B)

    assert r.status_code == 200, r.text
    body = r.json()
    # Response reflects the NEW choice (the object loaded before the upsert
    # must be refreshed, not returned stale).
    assert body["nomination_id"] == str(GAME_B)
    # Same row, updated in place.
    assert body["id"] == str(existing["id"])
    assert body["created_at"] == existing["created_at"].isoformat().replace("+00:00", "Z")
    assert body["updated_at"] > body["created_at"]
    (row,) = db.votes_of("u1")
    assert row["nomination_id"] == GAME_B
    assert len(db.rows) == 2  # u1 + u2, still one vote each

    (event,) = publisher.published
    assert event == (
        votes.VOTE_CAST,
        "n1",
        {
            "nomination_id": str(GAME_B),
            "vote_count": 1,
            "previous_nomination_id": str(GAME_A),
            "previous_vote_count": 1,  # u2's vote remains on A
            "total_votes": 2,
        },
    )


async def test_changing_vote_away_from_sole_vote_reports_zero():
    db = FakeSession()
    db.seed("n1", "u1", GAME_A)
    app, publisher = _make_app(db)

    r = await _cast(app, GAME_B)
    assert r.status_code == 200

    _, _, data = publisher.published[0]
    assert data["previous_nomination_id"] == str(GAME_A)
    assert data["previous_vote_count"] == 0  # A dropped out of the tally
    assert data["vote_count"] == 1
    assert data["total_votes"] == 1


async def test_recasting_same_vote_is_idempotent():
    db = FakeSession()
    db.seed("n1", "u1", GAME_A)
    app, publisher = _make_app(db)

    r = await _cast(app, GAME_A)
    assert r.status_code == 200
    assert len(db.rows) == 1

    _, _, data = publisher.published[0]
    assert data["nomination_id"] == data["previous_nomination_id"] == str(GAME_A)
    assert data["vote_count"] == data["previous_vote_count"] == 1
    assert data["total_votes"] == 1


async def test_repeated_votes_by_one_user_never_exceed_one_row():
    db = FakeSession()
    app, publisher = _make_app(db)
    for nomination_id in (GAME_A, GAME_B, GAME_C, GAME_A):
        r = await _cast(app, nomination_id)
        assert r.status_code == 200

    (row,) = db.votes_of("u1")
    assert row["nomination_id"] == GAME_A
    assert [data["total_votes"] for _, _, data in publisher.published] == [1, 1, 1, 1]


async def test_votes_on_different_nights_are_independent():
    db = FakeSession()
    app, publisher = _make_app(db)
    assert (await _cast(app, GAME_A, night_id="n1")).status_code == 200
    db.available.add(("n2", GAME_B))
    assert (await _cast(app, GAME_B, night_id="n2")).status_code == 200

    assert len(db.votes_of("u1", "n1")) == 1
    assert len(db.votes_of("u1", "n2")) == 1
    _, night_id, data = publisher.published[1]
    assert night_id == "n2"
    assert data["previous_nomination_id"] is None  # n1's vote is not "previous"


# --- POST /api/votes: rejections -------------------------------------------------


async def test_nomination_on_other_night_404(monkeypatch):
    monkeypatch.setattr(votes, "_fetch_nominations", AsyncMock(return_value=[]))
    db = FakeSession(available={("n2", GAME_A)})
    app, publisher = _make_app(db)
    r = await _cast(app, GAME_A, night_id="n1")
    assert r.status_code == 404
    assert db.commits == 0
    assert publisher.published == []


async def test_nomination_not_on_this_night_404(monkeypatch):
    monkeypatch.setattr(votes, "_fetch_nominations", AsyncMock(return_value=[]))
    db = FakeSession(available={("n1", GAME_B)})  # only B is nominated
    app, publisher = _make_app(db)
    r = await _cast(app, GAME_A)
    assert r.status_code == 404
    assert r.json()["detail"] == "Nomination not found for this game night"
    assert db.available_lookups == 1
    assert db.inserts == []
    assert db.commits == 0
    assert publisher.published == []


async def test_token_without_subject_401():
    db = FakeSession()
    app, publisher = _make_app(db, claims={"realm_access": {"roles": ["member"]}})
    r = await _cast(app, GAME_A)
    assert r.status_code == 401
    assert r.json()["detail"] == "Token has no subject"
    assert db.available_lookups == 0
    assert publisher.published == []


@pytest.mark.parametrize(
    "body",
    [
        {"night_id": "n1", "nomination_id": str(GAME_A), "voter_id": "someone-else"},
        {"night_id": "n1", "nomination_id": "not-a-uuid"},
        {"night_id": "", "nomination_id": str(GAME_A)},
        {"nomination_id": str(GAME_A)},
    ],
    ids=["extra-field", "bad-uuid", "empty-night", "missing-night"],
)
async def test_cast_validation_422(body):
    db = FakeSession()
    app, publisher = _make_app(db)
    async with await _client(app) as client:
        r = await client.post("/api/votes", json=body, headers=AUTH)
    assert r.status_code == 422
    assert db.commits == 0
    assert publisher.published == []


async def test_publish_failure_does_not_fail_committed_vote(caplog):
    db = FakeSession()
    app, _ = _make_app(db, publisher=RecordingPublisher(fail=True))
    with caplog.at_level(logging.ERROR, logger=votes.logger.name):
        r = await _cast(app, GAME_A)
    # The vote is committed before publishing; a broker hiccup must not turn
    # into a 500 the client would retry.
    assert r.status_code == 200
    assert db.commits == 1
    assert len(db.votes_of("u1")) == 1
    assert "Failed to publish vote.cast for game night n1" in caplog.text


# --- GET /api/votes (tally) -------------------------------------------------------


async def test_tally_counts_and_orders_candidates():
    db = FakeSession()
    for voter in ("u1", "u2", "u3"):
        db.seed("n1", voter, GAME_B)
    for voter in ("u4", "u5"):
        db.seed("n1", voter, GAME_C)
    db.seed("n1", "u6", GAME_A)
    db.seed("n2", "u7", GAME_A)  # other night: excluded
    app, _ = _make_app(db)

    async with await _client(app) as client:
        r = await client.get("/api/votes", params={"night_id": "n1"})

    assert r.status_code == 200
    assert r.json() == {
        "night_id": "n1",
        "total_votes": 6,
        "candidates": [
            {"nomination_id": str(GAME_B), "vote_count": 3},
            {"nomination_id": str(GAME_C), "vote_count": 2},
            {"nomination_id": str(GAME_A), "vote_count": 1},
        ],
    }
    # Anonymous: no voter identities leak into the tally.
    assert "u1" not in r.text


async def test_tally_empty_night():
    app, _ = _make_app(FakeSession())
    async with await _client(app) as client:
        r = await client.get("/api/votes", params={"night_id": "n1"})
    assert r.status_code == 200
    assert r.json() == {"night_id": "n1", "total_votes": 0, "candidates": []}


@pytest.mark.parametrize("params", [{}, {"night_id": ""}, {"night_id": "x" * 101}])
async def test_tally_night_id_validation_422(params):
    app, _ = _make_app(FakeSession())
    async with await _client(app) as client:
        r = await client.get("/api/votes", params=params)
    assert r.status_code == 422


# --- GET /api/votes/me ----------------------------------------------------------


async def test_get_my_vote_returns_own_vote():
    db = FakeSession()
    mine = db.seed("n1", "u1", GAME_A)
    db.seed("n1", "u2", GAME_B)
    app, _ = _make_app(db)
    async with await _client(app) as client:
        r = await client.get("/api/votes/me", params={"night_id": "n1"})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == str(mine["id"])
    assert body["nomination_id"] == str(GAME_A)


async def test_get_my_vote_404_when_only_others_voted():
    db = FakeSession()
    db.seed("n1", "u2", GAME_B)
    db.seed("n2", "u1", GAME_A)  # own vote, but on a different night
    app, _ = _make_app(db)
    async with await _client(app) as client:
        r = await client.get("/api/votes/me", params={"night_id": "n1"})
    assert r.status_code == 404
    assert r.json()["detail"] == "Vote not found"


async def test_get_my_vote_requires_subject():
    app, _ = _make_app(FakeSession(), claims={"realm_access": {"roles": ["member"]}})
    async with await _client(app) as client:
        r = await client.get("/api/votes/me", params={"night_id": "n1"})
    assert r.status_code == 401


# --- DELETE /api/votes ------------------------------------------------------------


async def test_withdraw_204_removes_vote_and_publishes():
    db = FakeSession()
    db.seed("n1", "u1", GAME_A)
    db.seed("n1", "u2", GAME_A)
    db.seed("n1", "u3", GAME_B)
    app, publisher = _make_app(db)

    async with await _client(app) as client:
        r = await client.delete("/api/votes", params={"night_id": "n1"})

    assert r.status_code == 204
    assert r.content == b""
    assert db.votes_of("u1") == []
    assert len(db.rows) == 2  # others' votes untouched
    assert db.commits == 1
    assert publisher.published == [
        (
            votes.VOTE_WITHDRAWN,
            "n1",
            {"nomination_id": str(GAME_A), "vote_count": 1, "total_votes": 2},
        )
    ]


async def test_withdraw_404_when_no_vote():
    db = FakeSession()
    db.seed("n1", "u2", GAME_A)
    app, publisher = _make_app(db)
    async with await _client(app) as client:
        r = await client.delete("/api/votes", params={"night_id": "n1"})
    assert r.status_code == 404
    assert r.json()["detail"] == "Vote not found"
    assert len(db.rows) == 1
    assert db.commits == 0
    assert publisher.published == []


async def test_withdraw_then_vote_again():
    db = FakeSession()
    db.seed("n1", "u1", GAME_A)
    app, publisher = _make_app(db)

    async with await _client(app) as client:
        assert (await client.delete("/api/votes", params={"night_id": "n1"})).status_code == 204
    r = await _cast(app, GAME_B)

    assert r.status_code == 200
    (row,) = db.votes_of("u1")
    assert row["nomination_id"] == GAME_B
    event_type, _, data = publisher.published[-1]
    assert event_type == votes.VOTE_CAST
    assert data["previous_nomination_id"] is None


async def test_withdraw_publish_failure_still_204(caplog):
    db = FakeSession()
    db.seed("n1", "u1", GAME_A)
    app, _ = _make_app(db, publisher=RecordingPublisher(fail=True))
    with caplog.at_level(logging.ERROR, logger=votes.logger.name):
        async with await _client(app) as client:
            r = await client.delete("/api/votes", params={"night_id": "n1"})
    assert r.status_code == 204
    assert db.rows == {}
    assert "Failed to publish vote.withdrawn for game night n1" in caplog.text
