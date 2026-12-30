"""Unit tests for database wiring (no real Postgres)."""

import pytest

import app.database as database


class FakeCursor:
    def __init__(self):
        self.executed = []

    def execute(self, sql):
        self.executed.append(sql)

    def close(self):
        pass


class FakeDbapiConn:
    def __init__(self):
        self.cursor_obj = FakeCursor()

    def cursor(self):
        return self.cursor_obj


def test_schema_listener_creates_schema_and_sets_search_path(monkeypatch):
    monkeypatch.setattr(database, "_schema", "nights")
    conn = FakeDbapiConn()
    database._setup_schema(conn, None)
    sqls = conn.cursor_obj.executed
    assert 'CREATE SCHEMA IF NOT EXISTS "nights"' in sqls[0]
    assert 'SET search_path TO "nights", public' in sqls[1]


async def test_get_db_yields_session_from_factory(monkeypatch):
    sentinel = object()

    class Ctx:
        async def __aenter__(self):
            return sentinel

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(database, "async_session", lambda *a, **k: Ctx())
    gen = database.get_db()
    assert await gen.__anext__() is sentinel
    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()
