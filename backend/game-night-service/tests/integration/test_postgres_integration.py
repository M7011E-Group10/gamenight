"""Postgres-backed integration tests for /api/nights.

Real database, real migration, real rows — see conftest.py for what stays
stubbed and how to point the layer at a different Postgres.
"""

import uuid
from datetime import datetime, timezone


async def test_migration_creates_schema_matching_model_metadata(
    integration_engine, migrated_schema
):
    """`alembic upgrade head` built the throwaway schema; verify version + shape."""
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text

    from app.models import Base, GameNight

    expected_revision = "0003"

    async with integration_engine.connect() as conn:
        version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
        assert version == expected_revision

        # All reflection must happen inside run_sync: the inspector runs its
        # queries lazily, and IO outside the sync context raises MissingGreenlet.
        def _reflect(sync_conn):
            inspector = sa_inspect(sync_conn)
            return (
                inspector.get_table_names(),
                {
                    column["name"]: column
                    for column in inspector.get_columns("game_nights", schema=migrated_schema)
                },
                inspector.get_pk_constraint("game_nights", schema=migrated_schema),
            )

        tables, migrated, pk = await conn.run_sync(_reflect)
        assert "game_nights" in tables

        model_columns = Base.metadata.tables[GameNight.__table__.key].columns
        # No missing or extra columns, and nullability matches the ORM model.
        assert set(migrated) == set(model_columns.keys())
        for name, column in model_columns.items():
            assert migrated[name]["nullable"] == column.nullable, name

        assert pk["constrained_columns"] == ["id"]


async def test_list_orders_by_date_desc(nights_client):
    """Seed three nights with distinct dates; GET /api/nights must return date DESC."""
    client = nights_client.client

    # One night through the real create route (proves it persists); two via direct inserts.
    created = await client.post(
        "/api/nights",
        json={"title": "middle", "date": "2026-12-12T18:00:00+00:00"},
    )
    assert created.status_code == 201, created.text

    from app.models import GameNight

    async with nights_client.session_factory() as session:
        session.add(
            GameNight(
                id=uuid.uuid4(),
                title="earliest",
                date=datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc),
            )
        )
        session.add(
            GameNight(
                id=uuid.uuid4(),
                title="latest",
                date=datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc),
            )
        )
        await session.commit()

    listing = await client.get("/api/nights")
    assert listing.status_code == 200, listing.text
    assert [item["title"] for item in listing.json()] == ["latest", "middle", "earliest"]


PAYLOAD = {
    "title": "Friday night",
    "date": "2026-12-12T18:00:00+01:00",
    "location": "LTU",
}


async def test_created_night_can_be_fetched_by_id(nights_client):
    created = await nights_client.client.post("/api/nights", json=PAYLOAD)
    assert created.status_code == 201, created.text

    fetched = await nights_client.client.get(f"/api/nights/{created.json()['id']}")

    assert fetched.status_code == 200, fetched.text
    assert fetched.json() == created.json()
    assert fetched.json()["title"] == "Friday night"
    assert fetched.json()["location"] == "LTU"


async def test_get_unknown_night_returns_404(nights_client):
    missing = await nights_client.client.get(f"/api/nights/{uuid.uuid4()}")

    assert missing.status_code == 404
    assert missing.json()["detail"] == "Game night not found"


async def test_create_publishes_game_night_created_event(nights_client):
    created = await nights_client.client.post("/api/nights", json=PAYLOAD)

    # Recorded by the fixture, not sent to the broker.
    ((event_type, event_night_id, data),) = nights_client.published
    assert event_type == "game.night.created"
    assert event_night_id == uuid.UUID(created.json()["id"])
    assert data["title"] == "Friday night"


async def test_longest_allowed_unicode_values_fit_the_real_columns(nights_client):
    """The API limits must match the VARCHAR sizes, counted in characters."""
    payload = {**PAYLOAD, "title": "🎲" * 200, "location": "å" * 300}

    created = await nights_client.client.post("/api/nights", json=payload)

    assert created.status_code == 201, created.text
    assert created.json()["title"] == payload["title"]
    assert created.json()["location"] == payload["location"]
