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
        data = {"game_name": "Elden Ring", "steam_app_id": 271590}
        event = await publisher.publish("game.nominated", "night-1", data)

        message, routing_key = publisher._exchange.published[0]
        body = json.loads(message.body)
        # Shared LiveEvent envelope consumed by live-update-service.
        assert routing_key == "game.nominated"
        assert body["event_type"] == "game.nominated"
        assert body["night_id"] == "night-1"
        assert body["data"] == data
        uuid.UUID(body["event_id"])  # must be a valid UUID
        # pydantic v2 serializes UTC datetimes with a Z suffix.
        assert body["occurred_at"].replace("Z", "+00:00").endswith("+00:00")
        assert message.content_type == "application/json"
        assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT
        assert message.message_id == event.event_id
        assert message.type == "game.nominated"
        # The returned envelope is exactly what went on the wire.
        assert json.loads(event.model_dump_json()) == body
    finally:
        await publisher.stop()


async def test_publish_without_start_raises(monkeypatch):
    publisher = events.RabbitEventPublisher()
    with pytest.raises(RuntimeError, match="not started"):
        await publisher.publish("game.nominated", "n1", {})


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
