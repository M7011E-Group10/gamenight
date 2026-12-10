"""Unit tests for database wiring (no real Postgres)."""

import pytest

import app.database as database
from app.config import settings


def test_metadata_is_bound_to_service_schema():
    # Every table lives in the service's own schema, never in public.
    assert database.Base.metadata.schema == settings.db_schema


def test_sessions_do_not_expire_on_commit():
    # Routes read attributes of committed objects after commit; with
    # expire_on_commit=True that would trigger lazy IO in an async context.
    assert database.SessionLocal.kw["expire_on_commit"] is False


async def test_get_session_yields_session_from_factory(monkeypatch):
    sentinel = object()
    exited = []

    class Ctx:
        async def __aenter__(self):
            return sentinel

        async def __aexit__(self, *exc):
            exited.append(True)
            return False

    monkeypatch.setattr(database, "SessionLocal", lambda *a, **k: Ctx())
    gen = database.get_session()
    assert await gen.__anext__() is sentinel
    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()
    assert exited == [True]  # session is closed when the request ends
