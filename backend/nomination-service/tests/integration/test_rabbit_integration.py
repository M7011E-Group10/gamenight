"""RabbitMQ-backed integration tests for /api/nominations (publisher side).

Real broker, real exchange, real wire: the GENUINE RabbitEventPublisher runs
against a live broker while the routes drive real Postgres sessions, and these
tests consume from their own exclusive queues bound per routing key to verify
exactly what arrives — envelope, routing key, content type, delivery mode,
message id. Skips cleanly when the broker is unreachable (see conftest.py).
"""
import asyncio
import json
from types import SimpleNamespace

import aio_pika
import pytest
from sqlalchemy import func, select

from app.models import Nomination

NIGHT_ID = "n-rabbit-1"
ELDEN_APP_ID = 271590


@pytest.fixture()
async def wire_consumer(rabbit_client):
    """Our own channel on the shared topic exchange — the same path any other
    service uses to read events this one publishes."""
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
    try:
        message = await asyncio.wait_for(queue.get(), timeout=timeout)
    except asyncio.TimeoutError:
        pytest.fail(f"no {routing_key} message arrived on the exchange within {timeout}s")
    if message is None:
        pytest.fail(f"queue for {routing_key} closed before a message arrived")
    return message


def _assert_envelope_properties(message, payload):
    """Wire-level guarantees live-update-service relies on when consuming."""
    assert message.routing_key == payload["event_type"]
    assert message.content_type == "application/json"
    assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT
    assert message.message_id == payload["event_id"]
    assert message.type == payload["event_type"]


async def test_create_publishes_game_nominated_on_real_exchange(rabbit_client, wire_consumer):
    client = rabbit_client.client
    queue = await _bind_queue(wire_consumer.channel, wire_consumer.exchange, "game.nominated")

    r = await client.post(
        "/api/nominations", json={"night_id": NIGHT_ID, "steam_app_id": ELDEN_APP_ID}
    )
    assert r.status_code == 201
    row = r.json()

    message = await _wait_for(queue, "game.nominated")
    payload = json.loads(message.body.decode())
    _assert_envelope_properties(message, payload)

    # Shared LiveEvent envelope (must stay compatible with live-update-service).
    assert payload["event_type"] == "game.nominated"
    assert payload["night_id"] == NIGHT_ID
    assert isinstance(payload["event_id"], str) and payload["event_id"]
    # pydantic v2 serializes UTC datetimes with a Z suffix.
    assert payload["occurred_at"].replace("Z", "+00:00").endswith("+00:00")
    data = payload["data"]
    assert data["id"] == row["id"]
    assert data["night_id"] == NIGHT_ID
    assert data["steam_app_id"] == ELDEN_APP_ID
    assert data["game_name"] == "Elden Ring"
    assert data["image_url"] == "img/elden.jpg"
    assert data["nominated_by"] == "integration"
    assert data["nominated_by_name"] == "alice"

    # The event corresponds to a real row in Postgres.
    async with rabbit_client.session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(Nomination))
    assert count == 1


async def test_withdraw_publishes_nomination_withdrawn_on_real_exchange(rabbit_client, wire_consumer):
    client = rabbit_client.client
    queue = await _bind_queue(
        wire_consumer.channel, wire_consumer.exchange, "nomination.withdrawn"
    )

    r = await client.post(
        "/api/nominations", json={"night_id": NIGHT_ID, "steam_app_id": ELDEN_APP_ID}
    )
    assert r.status_code == 201
    nomination_id = r.json()["id"]

    r = await client.delete(f"/api/nominations/{nomination_id}")
    assert r.status_code == 204

    message = await _wait_for(queue, "nomination.withdrawn")
    payload = json.loads(message.body.decode())
    _assert_envelope_properties(message, payload)

    assert payload["event_type"] == "nomination.withdrawn"
    assert payload["night_id"] == NIGHT_ID
    data = payload["data"]
    assert data["id"] == nomination_id
    assert data["game_name"] == "Elden Ring"
    assert data["nominated_by"] == "integration"

    # The withdrawal really removed the row.
    async with rabbit_client.session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(Nomination))
    assert count == 0
