"""Unit tests for EventHub and RabbitEventConsumer.

The hub is pure asyncio — real queues, real history deque, zero stubs. The
consumer is exercised with fake incoming messages (real LiveEvent validation)
and a monkeypatched aio_pika.connect_robust (the only broker-bound boundary).
"""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import aio_pika
import pytest

from app.config import settings
from app.events import EventHub, RabbitEventConsumer, StreamLimitExceeded
from app.schemas import LiveEvent


def _event(event_id=None, night_id="n1", event_type="vote.cast"):
    return LiveEvent(event_type=event_type, night_id=night_id, event_id=event_id)


# --- EventHub ---------------------------------------------------------------


async def test_subscribe_context_manager_publish_and_close():
    hub = EventHub()
    async with hub.subscribe("n1") as queue:
        await hub.publish(_event("e1"))
        assert (await queue.get()).event_id == "e1"
    assert hub.subscriber_count == 0


async def test_night_scoped_subscriber_only_gets_own_night():
    hub = EventHub()
    sub_a = hub.open("n1")
    sub_b = hub.open("n2")
    await hub.publish(_event("a1", "n1"))
    await hub.publish(_event("b1", "n2"))
    await hub.publish(_event("x1", None))  # event without a night
    assert (await sub_a.queue.get()).night_id == "n1"
    assert (await sub_b.queue.get()).night_id == "n2"
    assert sub_a.queue.empty()
    assert sub_b.queue.empty()


async def test_broadcast_subscriber_receives_everything():
    hub = EventHub()
    sub = hub.open(None)
    await hub.publish(_event("a1", "n1"))
    await hub.publish(_event("b1", "n2"))
    await hub.publish(_event("x1", None))
    for expected in ("a1", "b1", "x1"):
        assert (await sub.queue.get()).event_id == expected


async def test_replay_returns_only_newer_events_for_night():
    hub = EventHub()
    await hub.publish(_event("e1", "n1"))
    await hub.publish(_event("e2", "n1"))
    await hub.publish(_event("f1", "n2"))
    await hub.publish(_event("e3", "n1"))

    sub = hub.open("n1", last_event_id="e2")
    assert [sub.queue.get_nowait().event_id] == ["e3"]  # e2 itself and n2's f1 are not replayed

    unknown = hub.open("n1", last_event_id="never-seen")
    assert unknown.queue.empty()

    no_header = hub.open("n1", last_event_id=None)
    assert no_header.queue.empty()


async def test_history_evicts_oldest_beyond_replay_size():
    hub = EventHub(replay_size=3)
    for i in range(1, 6):
        await hub.publish(_event(f"e{i}"))
    assert len(hub._history) == 3
    # Evicted id is unknown: nothing to replay.
    assert hub.open("n1", last_event_id="e1").queue.empty()
    # A surviving id still replays its successors.
    assert [hub.open("n1", last_event_id="e4").queue.get_nowait().event_id] == ["e5"]


async def test_close_puts_shutdown_marker_in_all_queues():
    hub = EventHub()
    s1, s2 = hub.open("n1"), hub.open(None)
    hub.close()
    assert await s1.queue.get() is None
    assert await s2.queue.get() is None


async def test_slow_subscriber_drops_oldest_and_counts():
    hub = EventHub()
    sub = hub.open("n1")
    for i in range(1, 102):  # queue maxsize is 100; the 101st publish drops e1
        await hub.publish(_event(f"e{i}"))
    assert hub.dropped_events == 1
    first = await sub.queue.get()
    assert first.event_id == "e2"


async def test_stream_limit_total_and_per_user():
    total_limited = EventHub(max_total=1)
    total_limited.open("n1")
    with pytest.raises(StreamLimitExceeded, match="Too many open streams"):
        total_limited.open("n2")

    user_limited = EventHub(max_per_user=1)
    user_limited.open("n1", "u1")
    with pytest.raises(StreamLimitExceeded, match="for this user"):
        user_limited.open("n1", "u1")
    user_limited.open("n1", "u2")  # other users are unaffected


# --- RabbitEventConsumer ----------------------------------------------------


class FakeIncomingMessage:
    """Just enough of aio_pika's AbstractIncomingMessage for _on_message."""

    def __init__(self, body: bytes):
        self.body = body

    @asynccontextmanager
    async def process(self, requeue: bool = True):
        yield


async def test_on_message_valid_body_published_to_hub():
    hub = EventHub()
    consumer = RabbitEventConsumer(hub)
    sub = hub.open("n1")
    body = json.dumps({"event_type": "vote.cast", "night_id": "n1", "event_id": "e1"}).encode()
    await consumer._on_message(FakeIncomingMessage(body))
    assert (await asyncio.wait_for(sub.queue.get(), timeout=1)).event_id == "e1"


async def test_on_message_invalid_json_discarded_without_crash():
    hub = EventHub()
    consumer = RabbitEventConsumer(hub)
    sub = hub.open("n1")
    await consumer._on_message(FakeIncomingMessage(b"not json at all"))
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(sub.queue.get(), timeout=0.2)


async def test_on_message_schema_rejected_discarded():
    # Valid JSON but not a LiveEvent (missing event_type): must not crash the consumer.
    hub = EventHub()
    consumer = RabbitEventConsumer(hub)
    sub = hub.open("n1")
    await consumer._on_message(FakeIncomingMessage(json.dumps({"night_id": "n1"}).encode()))
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(sub.queue.get(), timeout=0.2)


async def test_connect_succeeds_first_attempt(monkeypatch):
    conn = SimpleNamespace(is_closed=False)
    calls = []

    async def fake_connect(url):
        calls.append(url)
        return conn

    monkeypatch.setattr(aio_pika, "connect_robust", fake_connect)
    consumer = RabbitEventConsumer(EventHub())
    assert await consumer._connect_with_retry() is conn
    assert calls == [settings.rabbitmq_url]


async def test_connect_retries_until_success_and_backs_off(monkeypatch):
    conn = SimpleNamespace(is_closed=False)
    attempts = {"n": 0}
    sleeps = []

    async def fake_connect(url):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise aio_pika.exceptions.AMQPException("connection refused")
        return conn

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(aio_pika, "connect_robust", fake_connect)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(settings, "rabbitmq_connect_attempts", 5)

    consumer = RabbitEventConsumer(EventHub())
    assert await consumer._connect_with_retry() is conn
    assert attempts["n"] == 3
    assert sleeps == [0.5, 1.0]  # exponential backoff starting at 0.5s


async def test_connect_delay_capped_by_max_delay(monkeypatch):
    attempts = {"n": 0}
    sleeps = []

    async def fake_connect(url):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise OSError("network unreachable")
        return SimpleNamespace(is_closed=False)

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(aio_pika, "connect_robust", fake_connect)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(settings, "rabbitmq_connect_attempts", 4)
    monkeypatch.setattr(settings, "rabbitmq_connect_max_delay_seconds", 0.75)

    consumer = RabbitEventConsumer(EventHub())
    await consumer._connect_with_retry()
    assert sleeps == [0.5, 0.75]  # second delay capped at the configured max


async def test_connect_raises_after_max_attempts(monkeypatch):
    calls = {"n": 0}
    sleeps = []

    async def fake_connect(url):
        calls["n"] += 1
        raise aio_pika.exceptions.AMQPException("down for good")

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(aio_pika, "connect_robust", fake_connect)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(settings, "rabbitmq_connect_attempts", 3)

    consumer = RabbitEventConsumer(EventHub())
    with pytest.raises(aio_pika.exceptions.AMQPException):
        await consumer._connect_with_retry()
    assert calls["n"] == 3
    assert sleeps == [0.5, 1.0]  # no sleep after the final failure


async def test_is_connected_reflects_connection_state():
    consumer = RabbitEventConsumer(EventHub())
    assert not consumer.is_connected
    consumer._connection = SimpleNamespace(is_closed=False)
    assert consumer.is_connected
    consumer._connection = SimpleNamespace(is_closed=True)
    assert not consumer.is_connected


async def test_stop_closes_connection_and_resets():
    closed = []

    class _Conn:
        is_closed = False

        async def close(self):
            closed.append(True)
            self.is_closed = True

    consumer = RabbitEventConsumer(EventHub())
    consumer._connection = _Conn()
    await consumer.stop()
    assert closed == [True]
    assert consumer._connection is None
    await consumer.stop()  # idempotent
