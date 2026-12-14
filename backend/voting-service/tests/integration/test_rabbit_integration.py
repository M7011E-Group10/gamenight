"""RabbitMQ-backed integration tests for /api/votes (publisher side).

Real broker, real exchange, real wire: the GENUINE RabbitEventPublisher runs
against a live broker while the routes drive real Postgres sessions, and these
tests consume from their own exclusive queues bound per routing key to verify
exactly what arrives — envelope, routing key, content type, delivery mode,
message id. These are the messages live-update-service consumes. Skips cleanly
when the broker is unreachable (see conftest.py).
"""

import asyncio
import json
import uuid
from types import SimpleNamespace

import aio_pika
import pytest
from sqlalchemy import func, select

from app.models import Vote

GAME_A = uuid.UUID("00000000-0000-0000-0000-00000000000a")
GAME_B = uuid.UUID("00000000-0000-0000-0000-00000000000b")  # both seeded into available_games

NIGHT_ID = "n1"


@pytest.fixture()
async def wire_consumer(rabbit_client):
    """Our own channel on the shared topic exchange — the same path
    live-update-service uses to read events this service publishes."""
    connection = await aio_pika.connect_robust(rabbit_client.url)
    try:
        channel = await connection.channel()
        exchange = await channel.declare_exchange(
            rabbit_client.exchange, aio_pika.ExchangeType.TOPIC, durable=True
        )
        yield SimpleNamespace(channel=channel, exchange=exchange)
    finally:
        await connection.close()


async def _bind_queue(channel, exchange, routing_key):
    """Exclusive auto-delete queue bound to ONE routing key, before we trigger
    the route (a topic exchange drops messages with no matching binding)."""
    queue = await channel.declare_queue(exclusive=True, auto_delete=True)
    await queue.bind(exchange, routing_key=routing_key)
    return queue


async def _wait_for(queue, routing_key, timeout=10):
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        message = await queue.get(fail=False)
        if message is not None:
            await message.ack()
            return message
        if asyncio.get_running_loop().time() > deadline:
            pytest.fail(f"no {routing_key} message arrived on the exchange within {timeout}s")
        await asyncio.sleep(0.05)


def _assert_envelope_properties(message, payload):
    """Wire-level guarantees live-update-service relies on when consuming."""
    assert message.routing_key == payload["event_type"]
    assert message.content_type == "application/json"
    assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT
    assert message.message_id == payload["event_id"]
    assert message.type == payload["event_type"]


async def _cast(client, nomination_id):
    return await client.post(
        "/api/votes", json={"night_id": NIGHT_ID, "nomination_id": str(nomination_id)}
    )


async def test_cast_publishes_vote_cast_on_real_exchange(rabbit_client, wire_consumer):
    queue = await _bind_queue(wire_consumer.channel, wire_consumer.exchange, "vote.cast")

    r = await _cast(rabbit_client.client, GAME_A)
    assert r.status_code == 200, r.text

    message = await _wait_for(queue, "vote.cast")
    payload = json.loads(message.body.decode())
    _assert_envelope_properties(message, payload)

    # Shared LiveEvent envelope (must stay compatible with live-update-service).
    assert payload["event_type"] == "vote.cast"
    assert payload["night_id"] == NIGHT_ID
    assert isinstance(payload["event_id"], str) and payload["event_id"]
    # pydantic v2 serializes UTC datetimes with a Z suffix.
    assert payload["occurred_at"].replace("Z", "+00:00").endswith("+00:00")
    assert payload["data"] == {
        "nomination_id": str(GAME_A),
        "vote_count": 1,
        "previous_nomination_id": None,
        "previous_vote_count": None,
        "total_votes": 1,
    }

    # The event corresponds to a real row in Postgres.
    async with rabbit_client.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 1


async def test_changed_vote_publishes_previous_choice(rabbit_client, wire_consumer):
    queue = await _bind_queue(wire_consumer.channel, wire_consumer.exchange, "vote.cast")

    assert (await _cast(rabbit_client.client, GAME_A)).status_code == 200
    assert (await _cast(rabbit_client.client, GAME_B)).status_code == 200

    first = json.loads((await _wait_for(queue, "vote.cast")).body.decode())
    second = json.loads((await _wait_for(queue, "vote.cast")).body.decode())
    assert first["data"]["nomination_id"] == str(GAME_A)
    assert first["event_id"] != second["event_id"]
    assert second["data"] == {
        "nomination_id": str(GAME_B),
        "vote_count": 1,
        "previous_nomination_id": str(GAME_A),
        "previous_vote_count": 0,
        "total_votes": 1,
    }


async def test_withdraw_publishes_vote_withdrawn_on_real_exchange(rabbit_client, wire_consumer):
    queue = await _bind_queue(wire_consumer.channel, wire_consumer.exchange, "vote.withdrawn")

    assert (await _cast(rabbit_client.client, GAME_A)).status_code == 200
    r = await rabbit_client.client.delete("/api/votes", params={"night_id": NIGHT_ID})
    assert r.status_code == 204

    message = await _wait_for(queue, "vote.withdrawn")
    payload = json.loads(message.body.decode())
    _assert_envelope_properties(message, payload)
    assert payload["event_type"] == "vote.withdrawn"
    assert payload["night_id"] == NIGHT_ID
    assert payload["data"] == {
        "nomination_id": str(GAME_A),
        "vote_count": 0,
        "total_votes": 0,
    }

    # The withdrawal really removed the row.
    async with rabbit_client.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 0


# --- consumer side: nomination events -> available_games -> votes -----------


async def _wait_until(predicate, timeout=10):
    deadline = asyncio.get_running_loop().time() + timeout
    while not await predicate():
        if asyncio.get_running_loop().time() > deadline:
            pytest.fail(f"condition not met within {timeout}s")
        await asyncio.sleep(0.05)


def _nomination_message(event_type, nomination_id, night_id=NIGHT_ID):
    """Same envelope nomination-service publishes for its nominations."""
    body = {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "night_id": night_id,
        "occurred_at": "2026-12-10T18:00:00Z",
        "data": {
            "id": str(nomination_id),
            "night_id": night_id,
            "steam_app_id": 620,
            "game_name": "Portal 2",
            "image_url": None,
            "nominated_by": "host",
            "nominated_by_name": "Host",
            "created_at": "2026-12-10T18:00:00Z",
        },
    }
    return aio_pika.Message(
        body=json.dumps(body).encode(),
        content_type="application/json",
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        message_id=body["event_id"],
        type=event_type,
    )


@pytest.fixture()
async def nomination_consumer(rabbit_client, wire_consumer, monkeypatch):
    """The GENUINE NominationConsumer on its own throwaway durable queue."""
    from app import events

    queue_name = f"voting-service.nominations.test-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(events.settings, "rabbitmq_nominations_queue", queue_name)
    consumer = events.NominationConsumer(session_factory=rabbit_client.session_factory)
    await consumer.start()
    try:
        yield consumer
    finally:
        await consumer.stop()
        await wire_consumer.channel.queue_delete(queue_name)


async def test_nomination_events_drive_which_games_can_be_voted_on(
    rabbit_client, wire_consumer, nomination_consumer
):
    from app.models import AvailableGame

    new_game = uuid.uuid4()

    async def available():
        async with rabbit_client.session_factory() as session:
            return await session.get(AvailableGame, new_game)

    # Not nominated yet: voting for it is refused.
    assert (await _cast(rabbit_client.client, new_game)).status_code == 404

    await wire_consumer.exchange.publish(
        _nomination_message("game.nominated", new_game), routing_key="game.nominated"
    )
    await _wait_until(lambda: _is_not_none(available))
    row = await available()
    assert (row.night_id, row.steam_app_id, row.game_name) == (NIGHT_ID, 620, "Portal 2")
    assert (await _cast(rabbit_client.client, new_game)).status_code == 200

    await wire_consumer.exchange.publish(
        _nomination_message("nomination.withdrawn", new_game), routing_key="nomination.withdrawn"
    )
    await _wait_until(lambda: _is_none(available))
    assert (await _cast(rabbit_client.client, new_game)).status_code == 404


async def _is_not_none(fetch):
    return await fetch() is not None


async def _is_none(fetch):
    return await fetch() is None
