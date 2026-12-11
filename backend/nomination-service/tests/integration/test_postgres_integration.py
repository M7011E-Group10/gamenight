"""Postgres-backed integration tests for /api/nominations.

Real database, real migration, real rows — see conftest.py for what stays
stubbed (auth identity, publisher recording) and how to point the layer at a
different Postgres.
"""

import uuid
from datetime import datetime, timezone


async def test_migration_creates_schema_matching_model_metadata(integration_engine):
    """`alembic upgrade head` built the throwaway schema; verify version + shape."""
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text

    expected_revision = "0001"  # alembic/versions/0001_create_nominations.py

    from app.models import Nomination

    model_table = Nomination.__table__

    async with integration_engine.connect() as conn:
        version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
        assert version == expected_revision

        def _reflect(sync_conn):
            inspector = sa_inspect(sync_conn)
            return (
                inspector.get_table_names(),
                {c["name"]: c for c in inspector.get_columns("nominations")},
                inspector.get_pk_constraint("nominations"),
                {uc["name"]: uc for uc in inspector.get_unique_constraints("nominations")},
                {ix["name"]: ix for ix in inspector.get_indexes("nominations")},
            )

        tables, migrated, pk, ucs, indexes = await conn.run_sync(_reflect)
        assert "nominations" in tables

        # No missing or extra columns, and nullability matches the ORM model.
        assert set(migrated) == set(model_table.columns.keys())
        for name, column in model_table.columns.items():
            assert migrated[name]["nullable"] == column.nullable, name
        assert pk["constrained_columns"] == ["id"]

        # One game per night: the unique constraint must exist on (night_id, steam_app_id).
        uq = ucs.get("uq_nominations_night_game")
        assert uq is not None
        assert sorted(uq["column_names"]) == ["night_id", "steam_app_id"]
        assert "ix_nominations_night_id" in indexes
        assert "ix_nominations_nominated_by" in indexes


async def test_list_orders_by_created_at_then_id(nominations_client):
    """Rows with distinct timestamps order by created_at ASC; equal timestamps
    fall back to id (the route's exact ORDER BY)."""
    client = nominations_client.client
    from app.models import Nomination

    base = datetime(2026, 12, 8, tzinfo=timezone.utc)
    rows = [
        Nomination(
            id=uuid.uuid4(),
            night_id="n1",
            steam_app_id=11,
            game_name="late",
            nominated_by="seed",
            created_at=base.replace(hour=11),
        ),
        Nomination(
            id=uuid.uuid4(),
            night_id="n1",
            steam_app_id=12,
            game_name="early",
            nominated_by="seed",
            created_at=base.replace(hour=9),
        ),
        Nomination(
            id=uuid.uuid4(),
            night_id="n1",
            steam_app_id=13,
            game_name="tie-a",
            nominated_by="seed",
            created_at=base.replace(hour=10),
        ),
    ]
    # A same-timestamp pair whose expected order we compute on (created_at, id).
    tie_ts = base.replace(hour=10)
    rows.append(
        Nomination(
            id=uuid.uuid4(),
            night_id="n1",
            steam_app_id=14,
            game_name="tie-b",
            nominated_by="seed",
            created_at=tie_ts,
        )
    )

    async with nominations_client.session_factory() as session:
        session.add_all(rows)
        await session.commit()

    listing = await client.get("/api/nominations", params={"night_id": "n1"})
    assert listing.status_code == 200, listing.text
    got = [(item["created_at"], uuid.UUID(item["id"])) for item in listing.json()]
    # Postgres orders uuids lexicographically — the same total order Python's
    # sort gives us here, so the expectation is exact.
    assert got == sorted(got)
    # Postgres orders uuids lexicographically - the same total order as their
    # string form - so the exact expectation can be computed from the seeds.
    expected = [row.game_name for row in sorted(rows, key=lambda r: (r.created_at, str(r.id)))]
    assert [item["game_name"] for item in listing.json()] == expected
    # Distinct timestamps sit where created_at alone decides.
    assert expected[0] == "early"
    assert expected[-1] == "late"


async def test_create_persists_and_publishes_full_event(nominations_client):
    client = nominations_client.client
    created = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    assert created.status_code == 201, created.text
    body = created.json()
    nomination_id = uuid.UUID(body["id"])
    # Game resolved server-side from the (local fake) Steam store.
    assert body["game_name"] == "Elden Ring"
    assert body["image_url"] == "img/elden.jpg"
    assert body["nominated_by"] == "integration"
    assert body["nominated_by_name"] == "alice"

    # The row really exists in Postgres.
    from app.models import Nomination

    async with nominations_client.session_factory() as session:
        row = await session.get(Nomination, nomination_id)
        assert row is not None
        assert row.game_name == "Elden Ring"

    # And the route emitted a game.nominated event carrying the full payload.
    assert len(nominations_client.published) == 1
    event_type, night_id, data = nominations_client.published[0]
    assert event_type == "game.nominated"
    assert night_id == "n1"
    assert data["id"] == str(nomination_id)
    assert data["game_name"] == "Elden Ring"
    assert data["steam_app_id"] == 271590
    assert data["nominated_by"] == "integration"


async def test_duplicate_game_same_night_409(nominations_client):
    client = nominations_client.client
    first = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    assert first.status_code == 201, first.text
    second = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    assert second.status_code == 409
    assert second.json()["detail"] == "This game is already nominated for this night"
    # Same game on a DIFFERENT night is allowed (unique key is per-night).
    other = await client.post("/api/nominations", json={"night_id": "n2", "steam_app_id": 271590})
    assert other.status_code == 201, other.text


async def test_per_user_limit_409(nominations_client):
    from app.config import settings

    client = nominations_client.client
    for app_id in (271590, 1245620, 1086940):
        r = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": app_id})
        assert r.status_code == 201, r.text
    over = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 570})
    assert over.status_code == 409
    assert f"at most {settings.max_nominations_per_user}" in over.json()["detail"]


async def test_delete_own_204_row_gone_and_event_recorded(nominations_client):
    client = nominations_client.client
    created = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    nomination_id = uuid.UUID(created.json()["id"])

    deleted = await client.delete(f"/api/nominations/{nomination_id}")
    assert deleted.status_code == 204

    from app.models import Nomination

    async with nominations_client.session_factory() as session:
        assert await session.get(Nomination, nomination_id) is None

    withdrawn = [e for e in nominations_client.published if e[0] == "nomination.withdrawn"]
    assert len(withdrawn) == 1
    _, night_id, data = withdrawn[0]
    assert night_id == "n1"
    assert data["id"] == str(nomination_id)
    assert data["game_name"] == "Elden Ring"


async def test_delete_missing_404(nominations_client):
    r = await nominations_client.client.delete(f"/api/nominations/{uuid.uuid4()}")
    assert r.status_code == 404


async def test_delete_other_users_nomination_403(nominations_client):
    client = nominations_client.client
    created = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    nomination_id = uuid.UUID(created.json()["id"])

    nominations_client.identity["claims"] = {
        "sub": "other-user",
        "preferred_username": "mallory",
        "realm_access": {"roles": ["member"]},
    }
    r = await client.delete(f"/api/nominations/{nomination_id}")
    assert r.status_code == 403
    assert r.json()["detail"] == "Not your nomination"


async def test_host_can_delete_any_nomination(nominations_client):
    client = nominations_client.client
    created = await client.post("/api/nominations", json={"night_id": "n1", "steam_app_id": 271590})
    nomination_id = uuid.UUID(created.json()["id"])

    nominations_client.identity["claims"] = {
        "sub": "host-user",
        "preferred_username": "bob",
        "realm_access": {"roles": ["host"]},
    }
    r = await client.delete(f"/api/nominations/{nomination_id}")
    assert r.status_code == 204
