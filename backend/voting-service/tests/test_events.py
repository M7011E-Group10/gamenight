"""Unit tests for RabbitMQ publishing (broker replaced by stubs).

The message-building logic (LiveEvent envelope, routing key, delivery mode,
message id) runs for real; only the broker connection is stubbed. Wire-level
delivery is proven in tests/integration against a real broker.
"""

import json
import uuid

import aio_pika
import pytest

import app.events as events


class StubExchange:
    def __init__(self):
        self.published = []

    async def publish(self, message, routing_key=None):
        self.published.append((message, routing_key))


class StubChannel:
    def __init__(self, declared):
        self._declared = declared

    async def declare_exchange(self, name, ex_type, durable=False):
        self._declared.update(name=name, type=ex_type, durable=durable)
        return StubExchange()


class StubConnection:
    def __init__(self, declared):
        self._declared = declared
        self.is_closed = False
        self.closed = False

    async def channel(self):
        return StubChannel(self._declared)

    async def close(self):
        self.is_closed = True
        self.closed = True


async def _started_publisher(monkeypatch, url="amqp://stub"):
    """Run the genuine start() with a stubbed connect_robust."""
    declared = {}

    async def fake_connect(url_arg):
        declared["url"] = url_arg
        return StubConnection(declared)

    monkeypatch.setattr(aio_pika, "connect_robust", fake_connect)
    monkeypatch.setattr(events.settings, "rabbitmq_url", url)
    publisher = events.RabbitEventPublisher()
    await publisher.start()
    return publisher, declared


async def test_start_declares_durable_topic_exchange(monkeypatch):
    publisher, declared = await _started_publisher(monkeypatch)
    try:
        assert declared["url"] == "amqp://stub"
        assert declared["name"] == "gamenight.events"
        assert declared["type"] == aio_pika.ExchangeType.TOPIC
        assert declared["durable"] is True
        assert publisher.is_connected is True
    finally:
        await publisher.stop()


async def test_publish_envelope_shape_and_message_properties(monkeypatch):
    publisher, _ = await _started_publisher(monkeypatch)
    try:
        data = {"nomination_id": str(uuid.uuid4()), "vote_count": 2, "total_votes": 3}
        event = await publisher.publish("vote.cast", "night-1", data)

        message, routing_key = publisher._exchange.published[0]
        body = json.loads(message.body)
        # Shared LiveEvent envelope consumed by live-update-service.
        assert routing_key == "vote.cast"
        assert body["event_type"] == "vote.cast"
        assert body["night_id"] == "night-1"
        assert body["data"] == data
        uuid.UUID(body["event_id"])  # must be a valid UUID
        # pydantic v2 serializes UTC datetimes with a Z suffix.
        assert body["occurred_at"].replace("Z", "+00:00").endswith("+00:00")
        assert message.content_type == "application/json"
        assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT
        assert message.message_id == event.event_id
        assert message.type == "vote.cast"
        # The returned envelope is exactly what went on the wire.
        assert json.loads(event.model_dump_json()) == body
    finally:
        await publisher.stop()


async def test_publish_without_start_raises(monkeypatch):
    publisher = events.RabbitEventPublisher()
    with pytest.raises(RuntimeError, match="not started"):
        await publisher.publish("vote.cast", "n1", {})


async def test_stop_closes_connection_and_resets_exchange(monkeypatch):
    publisher, _ = await _started_publisher(monkeypatch)
    connection = publisher._connection
    await publisher.stop()
    assert connection.closed is True
    assert publisher._connection is None
    assert publisher._exchange is None
    assert publisher.is_connected is False
    # Stopping twice must be harmless.
    await publisher.stop()


async def test_is_connected_false_when_underlying_connection_closed(monkeypatch):
    publisher, _ = await _started_publisher(monkeypatch)
    publisher._connection.is_closed = True
    assert publisher.is_connected is False
    await publisher.stop()


# --- _connect_with_retry backoff -------------------------------------------


async def _retry_behavior(monkeypatch, attempts, max_delay, failures):
    """Run _connect_with_retry with a flaky connect; capture sleep delays."""
    sleeps = []
    calls = {"n": 0}

    async def fake_connect(url):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise OSError("connection refused")
        return StubConnection({})

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(aio_pika, "connect_robust", fake_connect)
    monkeypatch.setattr(events.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(events.settings, "rabbitmq_connect_attempts", attempts)
    monkeypatch.setattr(events.settings, "rabbitmq_connect_max_delay_seconds", max_delay)

    publisher = events.RabbitEventPublisher()
    try:
        conn = await publisher._connect_with_retry()
        return conn, calls["n"], sleeps
    except OSError as exc:
        return None, calls["n"], (exc, sleeps)


async def test_connect_retries_then_succeeds_with_doubling_backoff(monkeypatch):
    conn, calls, sleeps = await _retry_behavior(monkeypatch, attempts=5, max_delay=10.0, failures=2)
    assert conn is not None
    assert calls == 3  # two failures + one success
    assert sleeps == [0.5, 1.0]  # initial delay doubles each retry


async def test_connect_raises_after_final_attempt_without_extra_sleep(monkeypatch):
    result = await _retry_behavior(monkeypatch, attempts=3, max_delay=10.0, failures=99)
    conn, calls, tail = result
    assert conn is None
    exc, sleeps = tail
    assert isinstance(exc, OSError)
    assert calls == 3
    assert sleeps == [0.5, 1.0]  # no sleep after the last failed attempt


async def test_connect_backoff_capped_at_max_delay(monkeypatch):
    result = await _retry_behavior(monkeypatch, attempts=5, max_delay=0.75, failures=99)
    _, calls, tail = result
    exc, sleeps = tail
    assert calls == 5
    assert sleeps == [0.5, 0.75, 0.75, 0.75]


# --- NominationConsumer -------------------------------------------------------
#
# Keeps available_games in sync from nomination events. The broker and the DB
# session are stubbed at their boundaries; the real insert/delete statements
# are compiled for Postgres so their SQL can be asserted.

from sqlalchemy.dialects import postgresql  # noqa: E402

NOMINATION_ID = uuid.UUID("00000000-0000-0000-0000-00000000000a")


class StubQueue:
    def __init__(self, declared):
        self._declared = declared

    async def bind(self, exchange, routing_key=None):
        self._declared.setdefault("bindings", []).append(routing_key)

    async def consume(self, callback):
        self._declared["callback"] = callback


class StubConsumerChannel(StubChannel):
    async def set_qos(self, prefetch_count=None):
        self._declared["prefetch_count"] = prefetch_count

    async def declare_queue(self, name=None, durable=False, **kwargs):
        self._declared.update(queue=name, queue_durable=durable, queue_kwargs=kwargs)
        return StubQueue(self._declared)


class StubConsumerConnection(StubConnection):
    async def channel(self):
        return StubConsumerChannel(self._declared)


class RecordingSession:
    def __init__(self, log, fail=False):
        self._log = log
        self._fail = fail

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, stmt):
        if self._fail:
            raise OSError("db down")
        self._log["statements"].append(stmt)

    async def commit(self):
        self._log["commits"] += 1


def _session_factory(fail=False):
    log = {"statements": [], "commits": 0}
    return (lambda: RecordingSession(log, fail=fail)), log


class StubMessage:
    def __init__(self, body):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.outcome = None

    async def ack(self):
        self.outcome = "ack"

    async def nack(self, requeue=True):
        self.outcome = ("nack", requeue)

    async def reject(self, requeue=False):
        self.outcome = ("reject", requeue)


def _event(event_type, **data):
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "night_id": "n1",
        "occurred_at": "2026-12-10T18:00:00Z",
        "data": {
            "id": str(NOMINATION_ID),
            "night_id": "n1",
            "steam_app_id": 620,
            "game_name": "Portal 2",
            **data,
        },
    }


def _sql(stmt):
    return str(stmt.compile(dialect=postgresql.dialect()))


async def test_consumer_start_binds_durable_queue_to_nomination_events(monkeypatch):
    declared = {}

    async def fake_connect(url):
        return StubConsumerConnection(declared)

    monkeypatch.setattr(aio_pika, "connect_robust", fake_connect)
    consumer = events.NominationConsumer(session_factory=_session_factory()[0])
    await consumer.start()
    try:
        assert declared["name"] == "gamenight.events"
        assert declared["durable"] is True
        # Named + durable: nominations published while we're down are kept.
        assert declared["queue"] == "voting-service.nominations"
        assert declared["queue_durable"] is True
        assert sorted(declared["bindings"]) == ["game.nominated", "nomination.withdrawn"]
        assert declared["prefetch_count"] == 1
        assert declared["callback"] == consumer._on_message
        assert consumer.is_connected is True
    finally:
        await consumer.stop()
    assert consumer.is_connected is False
    await consumer.stop()  # idempotent


async def test_game_nominated_upserts_available_game():
    factory, log = _session_factory()
    consumer = events.NominationConsumer(session_factory=factory)
    message = StubMessage(_event("game.nominated"))

    await consumer._on_message(message)

    assert message.outcome == "ack"
    assert log["commits"] == 1
    (stmt,) = log["statements"]
    sql = _sql(stmt)
    assert f"INSERT INTO {events.settings.db_schema}.available_games" in sql
    assert "ON CONFLICT (nomination_id) DO NOTHING" in sql  # redelivery-safe
    params = stmt.compile(dialect=postgresql.dialect()).params
    assert params["nomination_id"] == NOMINATION_ID
    assert params["night_id"] == "n1"
    assert params["steam_app_id"] == 620
    assert params["game_name"] == "Portal 2"


async def test_nomination_withdrawn_deletes_available_game():
    factory, log = _session_factory()
    consumer = events.NominationConsumer(session_factory=factory)
    message = StubMessage(_event("nomination.withdrawn"))

    await consumer._on_message(message)

    assert message.outcome == "ack"
    (stmt,) = log["statements"]
    assert _sql(stmt).startswith(f"DELETE FROM {events.settings.db_schema}.available_games")
    assert NOMINATION_ID in stmt.compile(dialect=postgresql.dialect()).params.values()


async def test_night_id_falls_back_to_payload():
    factory, log = _session_factory()
    consumer = events.NominationConsumer(session_factory=factory)
    body = _event("game.nominated", night_id="n9")
    body["night_id"] = None
    await consumer._on_message(StubMessage(body))
    (stmt,) = log["statements"]
    assert stmt.compile(dialect=postgresql.dialect()).params["night_id"] == "n9"


async def test_game_nominated_fits_values_to_columns():
    """Oversized or wrongly typed fields must be coerced to fit the table; a
    value the DB rejects would otherwise be requeued forever (poison message)."""
    factory, log = _session_factory()
    consumer = events.NominationConsumer(session_factory=factory)
    body = _event("game.nominated", steam_app_id="620", game_name="x" * 400)
    body["night_id"] = "n" * 150
    await consumer._on_message(StubMessage(body))

    params = log["statements"][0].compile(dialect=postgresql.dialect()).params
    assert params["night_id"] == "n" * 100  # String(100)
    assert params["game_name"] == "x" * 300  # String(300)
    assert params["steam_app_id"] is None  # not an int -> dropped, not crashed


async def test_game_nominated_without_optional_fields():
    factory, log = _session_factory()
    consumer = events.NominationConsumer(session_factory=factory)
    body = _event("game.nominated")
    del body["data"]["steam_app_id"], body["data"]["game_name"]
    message = StubMessage(body)
    await consumer._on_message(message)

    assert message.outcome == "ack"
    params = log["statements"][0].compile(dialect=postgresql.dialect()).params
    assert params["steam_app_id"] is None
    assert params["game_name"] is None


async def test_unrelated_event_is_acked_without_db_work():
    factory, log = _session_factory()
    consumer = events.NominationConsumer(session_factory=factory)
    message = StubMessage(_event("vote.cast"))
    await consumer._on_message(message)
    assert message.outcome == "ack"
    assert log["statements"] == []


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        {"event_type": "game.nominated", "night_id": "n1", "data": {}},
        {"event_type": "game.nominated", "night_id": "n1", "data": {"id": "nope"}},
        {"event_type": "game.nominated", "data": {"id": str(NOMINATION_ID)}},
        {"event_type": "game.nominated", "data": {"id": str(NOMINATION_ID), "night_id": ""}},
        {"event_type": "game.nominated", "data": {"id": str(NOMINATION_ID), "night_id": 42}},
        {"event_type": "not a valid type", "night_id": "n1", "data": {"id": str(NOMINATION_ID)}},
    ],
    ids=[
        "undecodable",
        "missing-id",
        "bad-uuid",
        "missing-night",
        "empty-night",
        "non-string-night",
        "bad-event-type",
    ],
)
async def test_malformed_event_is_rejected_without_requeue(body):
    factory, log = _session_factory()
    consumer = events.NominationConsumer(session_factory=factory)
    message = StubMessage(body)
    await consumer._on_message(message)
    assert message.outcome == ("reject", False)
    assert log["statements"] == []


async def test_db_failure_requeues_after_delay(monkeypatch):
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(events.asyncio, "sleep", fake_sleep)
    factory, _ = _session_factory(fail=True)
    consumer = events.NominationConsumer(session_factory=factory)
    message = StubMessage(_event("game.nominated"))

    await consumer._on_message(message)

    assert message.outcome == ("nack", True)
    assert sleeps == [events._REQUEUE_DELAY_SECONDS]
