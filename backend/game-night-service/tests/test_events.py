"""Unit tests for RabbitMQ publishing (broker replaced by stubs)."""
import json
import uuid

import aio_pika

import app.events as events


class StubExchange:
    def __init__(self, fail=False):
        self.fail = fail
        self.published = []

    async def publish(self, message, routing_key=None):
        if self.fail:
            raise RuntimeError("broker down")
        self.published.append((message, routing_key))


async def test_publish_without_broker_url_skips(monkeypatch):
    monkeypatch.setattr(events.settings, "rabbitmq_url", "")
    assert await events.publish_live_event("x.y", None, {}) is False


async def test_publish_success_envelope_shape(monkeypatch):
    night_id = uuid.uuid4()
    stub = StubExchange()
    monkeypatch.setattr(events, "_exchange", stub)
    ok = await events.publish_live_event(
        "game.night.created", night_id, {"title": "Friday night"}
    )
    assert ok is True
    message, routing_key = stub.published[0]
    body = json.loads(message.body)
    # Shared LiveEvent envelope consumed by live-update-service.
    assert routing_key == "game.night.created"
    assert body["event_type"] == "game.night.created"
    assert body["night_id"] == str(night_id)
    assert body["data"] == {"title": "Friday night"}
    uuid.UUID(body["event_id"])  # must be a valid UUID
    assert body["occurred_at"].endswith("+00:00")
    assert message.content_type == "application/json"
    assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT


async def test_publish_with_none_night_id(monkeypatch):
    stub = StubExchange()
    monkeypatch.setattr(events, "_exchange", stub)
    ok = await events.publish_live_event("some.event", None, {})
    assert ok is True
    body = json.loads(stub.published[0][0].body)
    assert body["night_id"] is None


async def test_publish_failure_resets_cached_connection(monkeypatch):
    monkeypatch.setattr(events, "_connection", object())
    monkeypatch.setattr(events, "_exchange", StubExchange(fail=True))
    ok = await events.publish_live_event("a.b", None, {})
    assert ok is False
    assert events._connection is None
    assert events._exchange is None


async def test_get_exchange_lazy_init_and_cache(monkeypatch):
    declared = {}

    class StubChannel:
        async def declare_exchange(self, name, ex_type, durable=False):
            declared.update(name=name, type=ex_type, durable=durable)
            return "EXCHANGE-MARKER"

    class StubConnection:
        async def channel(self):
            return StubChannel()

    async def fake_connect(url):
        declared["url"] = url
        return StubConnection()

    monkeypatch.setattr(events, "connect_robust", fake_connect)
    monkeypatch.setattr(events, "_connection", None)
    monkeypatch.setattr(events, "_exchange", None)

    ex1 = await events._get_exchange()
    assert ex1 == "EXCHANGE-MARKER"
    assert declared["name"] == "gamenight.events"
    assert declared["type"] == aio_pika.ExchangeType.TOPIC
    assert declared["durable"] is True
    # Second call reuses the cached exchange without a new connection.
    ex2 = await events._get_exchange()
    assert ex2 is ex1