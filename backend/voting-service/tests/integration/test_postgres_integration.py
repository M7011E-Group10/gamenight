"""Postgres-backed integration tests for /api/votes.

Real database, real migration, real rows — see conftest.py for what stays
stubbed (auth identity, seeded available_games, publisher recording) and how to
point the layer at a different Postgres.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models import Vote

GAME_A = uuid.UUID("00000000-0000-0000-0000-00000000000a")
GAME_B = uuid.UUID("00000000-0000-0000-0000-00000000000b")
GAME_C = uuid.UUID("00000000-0000-0000-0000-00000000000c")
N2_GAME = uuid.UUID("00000000-0000-0000-0000-0000000000d2")  # nominated on n2


def claims(sub="integration", name="alice", roles=("member",)):
    return {"sub": sub, "preferred_username": name, "realm_access": {"roles": list(roles)}}


async def _cast(client, nomination_id, night_id="n1"):
    return await client.post(
        "/api/votes", json={"night_id": night_id, "nomination_id": str(nomination_id)}
    )


async def _rows(session_factory, night_id="n1"):
    async with session_factory() as session:
        return list(await session.scalars(select(Vote).where(Vote.night_id == night_id)))


async def test_migration_creates_schema_matching_model_metadata(integration_engine):
    """`alembic upgrade head` built the throwaway schema; verify version + shape."""
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text

    expected_revision = "0002"  # alembic/versions/0002_create_available_games.py
    model_table = Vote.__table__

    async with integration_engine.connect() as conn:
        version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
        assert version == expected_revision

        def _reflect(sync_conn):
            inspector = sa_inspect(sync_conn)
            return (
                inspector.get_table_names(),
                {c["name"]: c for c in inspector.get_columns("votes")},
                inspector.get_pk_constraint("votes"),
                {uc["name"]: uc for uc in inspector.get_unique_constraints("votes")},
                {ix["name"]: ix for ix in inspector.get_indexes("votes")},
            )

        tables, migrated, pk, ucs, indexes = await conn.run_sync(_reflect)
        assert "votes" in tables
        assert "available_games" in tables

        # No missing or extra columns, and nullability matches the ORM model.
        assert set(migrated) == set(model_table.columns.keys())
        for name, column in model_table.columns.items():
            assert migrated[name]["nullable"] == column.nullable, name
        assert pk["constrained_columns"] == ["id"]

        # One vote per user per night: the upsert targets this constraint by name.
        uq = ucs.get("uq_votes_night_voter")
        assert uq is not None
        assert sorted(uq["column_names"]) == ["night_id", "voter_id"]
        assert indexes["ix_votes_night_nomination"]["column_names"] == ["night_id", "nomination_id"]


async def test_database_rejects_second_vote_row_for_same_voter(votes_client):
    """The rule holds at the storage layer even if a code path skips the upsert."""
    async with votes_client.session_factory() as session:
        session.add(Vote(night_id="n1", nomination_id=GAME_A, voter_id="u1"))
        await session.commit()
        session.add(Vote(night_id="n1", nomination_id=GAME_B, voter_id="u1"))
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_cast_persists_and_publishes(votes_client):
    r = await _cast(votes_client.client, GAME_A)
    assert r.status_code == 200, r.text
    vote_id = uuid.UUID(r.json()["id"])

    (row,) = await _rows(votes_client.session_factory)
    assert row.id == vote_id
    assert row.voter_id == "integration"
    assert row.nomination_id == GAME_A
    assert row.created_at is not None

    assert votes_client.published == [
        (
            "vote.cast",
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


async def test_changing_vote_updates_the_same_row(votes_client):
    client = votes_client.client
    first = await _cast(client, GAME_A)
    assert first.status_code == 200, first.text

    second = await _cast(client, GAME_B)
    assert second.status_code == 200, second.text
    body = second.json()
    # Same row, now pointing at B — and the response is not the stale pre-upsert object.
    assert body["id"] == first.json()["id"]
    assert body["nomination_id"] == str(GAME_B)
    assert body["created_at"] == first.json()["created_at"]

    (row,) = await _rows(votes_client.session_factory)
    assert row.nomination_id == GAME_B

    _, _, data = votes_client.published[-1]
    assert data == {
        "nomination_id": str(GAME_B),
        "vote_count": 1,
        "previous_nomination_id": str(GAME_A),
        "previous_vote_count": 0,
        "total_votes": 1,
    }


async def test_change_vote_bumps_updated_at(votes_client):
    client = votes_client.client
    first = (await _cast(client, GAME_A)).json()
    # now() is the transaction start time; separate requests are separate
    # transactions, so a short pause guarantees a strictly later timestamp.
    await asyncio.sleep(0.01)
    second = (await _cast(client, GAME_B)).json()
    assert second["updated_at"] > first["updated_at"]
    assert second["created_at"] == first["created_at"]


async def test_concurrent_casts_by_one_user_leave_one_vote(votes_client):
    """Races between two requests from the same user (double-click, two tabs)
    must still end with exactly one vote, thanks to ON CONFLICT."""
    client = votes_client.client
    responses = await asyncio.gather(
        *(_cast(client, game) for game in (GAME_A, GAME_B, GAME_C, GAME_A, GAME_B))
    )
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]

    rows = await _rows(votes_client.session_factory)
    assert len(rows) == 1
    assert len({r.json()["id"] for r in responses}) == 1


async def test_tally_reflects_votes_from_many_users(votes_client):
    client = votes_client.client
    for voter, game in [
        ("u1", GAME_B),
        ("u2", GAME_B),
        ("u3", GAME_A),
        ("u4", GAME_B),
        ("u5", GAME_C),
    ]:
        votes_client.identity["claims"] = claims(sub=voter)
        assert (await _cast(client, game)).status_code == 200
    # u3 changes their mind: A -> C.
    votes_client.identity["claims"] = claims(sub="u3")
    assert (await _cast(client, GAME_C)).status_code == 200
    # A vote on another night must not leak into n1's tally.
    votes_client.identity["claims"] = claims(sub="u6")
    assert (await _cast(client, N2_GAME, night_id="n2")).status_code == 200

    r = await client.get("/api/votes", params={"night_id": "n1"})
    assert r.status_code == 200
    assert r.json() == {
        "night_id": "n1",
        "total_votes": 5,
        "candidates": [
            {"nomination_id": str(GAME_B), "vote_count": 3},
            {"nomination_id": str(GAME_C), "vote_count": 2},
        ],
    }


async def test_tally_ties_break_on_nomination_id(votes_client):
    client = votes_client.client
    for voter, game in [("u1", GAME_C), ("u2", GAME_A), ("u3", GAME_B)]:
        votes_client.identity["claims"] = claims(sub=voter)
        assert (await _cast(client, game)).status_code == 200

    r = await client.get("/api/votes", params={"night_id": "n1"})
    assert [c["nomination_id"] for c in r.json()["candidates"]] == [
        str(GAME_A),
        str(GAME_B),
        str(GAME_C),
    ]


async def test_get_my_vote_is_per_user(votes_client):
    client = votes_client.client
    await _cast(client, GAME_A)
    votes_client.identity["claims"] = claims(sub="someone-else")
    await _cast(client, GAME_B)

    r = await client.get("/api/votes/me", params={"night_id": "n1"})
    assert r.status_code == 200
    assert r.json()["nomination_id"] == str(GAME_B)

    votes_client.identity["claims"] = claims(sub="has-not-voted")
    r = await client.get("/api/votes/me", params={"night_id": "n1"})
    assert r.status_code == 404


async def test_withdraw_deletes_row_and_publishes(votes_client):
    client = votes_client.client
    await _cast(client, GAME_A)
    votes_client.identity["claims"] = claims(sub="other")
    await _cast(client, GAME_A)
    votes_client.identity["claims"] = claims()

    r = await client.delete("/api/votes", params={"night_id": "n1"})
    assert r.status_code == 204

    rows = await _rows(votes_client.session_factory)
    assert [row.voter_id for row in rows] == ["other"]
    assert votes_client.published[-1] == (
        "vote.withdrawn",
        "n1",
        {"nomination_id": str(GAME_A), "vote_count": 1, "total_votes": 1},
    )

    again = await client.delete("/api/votes", params={"night_id": "n1"})
    assert again.status_code == 404


async def test_unknown_nomination_is_not_stored(votes_client):
    r = await _cast(votes_client.client, uuid.uuid4())
    assert r.status_code == 404
    async with votes_client.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 0
    assert votes_client.published == []


# --- NominationConsumer.apply against the real available_games table --------


async def test_consumer_apply_is_idempotent_on_real_table(votes_client):
    """RabbitMQ delivers at-least-once, so the same event can arrive twice.
    Re-applying must neither fail nor change the outcome."""
    from app.events import NominationConsumer
    from app.models import AvailableGame

    consumer = NominationConsumer(session_factory=votes_client.session_factory)
    game = uuid.uuid4()
    data = {"id": str(game), "steam_app_id": 620, "game_name": "Portal 2"}

    async def stored():
        async with votes_client.session_factory() as session:
            return await session.get(AvailableGame, game)

    await consumer.apply("game.nominated", game, "n1", data)
    # Redelivery (even with different contents) keeps the first row: DO NOTHING.
    await consumer.apply("game.nominated", game, "n1", {**data, "game_name": "changed"})
    row = await stored()
    assert (row.night_id, row.steam_app_id, row.game_name) == ("n1", 620, "Portal 2")
    assert row.created_at is not None

    # Once applied, the nomination is votable through the real route.
    assert (await _cast(votes_client.client, game)).status_code == 200

    await consumer.apply("nomination.withdrawn", game, "n1", data)
    await consumer.apply("nomination.withdrawn", game, "n1", data)  # redelivered: no-op
    assert await stored() is None
    assert (await _cast(votes_client.client, game)).status_code == 404


async def test_consumer_apply_truncated_values_fit_real_columns(votes_client):
    """The consumer's truncation lengths must match the migrated column sizes,
    otherwise Postgres rejects the insert and the message is requeued forever."""
    from app.events import NominationConsumer
    from app.models import AvailableGame

    consumer = NominationConsumer(session_factory=votes_client.session_factory)
    game = uuid.uuid4()
    await consumer.apply(
        "game.nominated", game, "n" * 150, {"steam_app_id": "620", "game_name": "x" * 400}
    )
    async with votes_client.session_factory() as session:
        row = await session.get(AvailableGame, game)
    assert row.night_id == "n" * 100
    assert row.game_name == "x" * 300
    assert row.steam_app_id is None
