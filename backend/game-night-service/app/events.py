"""RabbitMQ domain-event publishing (aio-pika).

Publishes the shared LiveEvent envelope to the gamenight.events topic exchange
(the same shape consumed by live-update-service):
{"event_id": ..., "event_type": ..., "night_id": ..., "occurred_at": ..., "data": {...}}

Best-effort by design: if the broker is unreachable the request still succeeds
and the failure is logged (at-most-once delivery for now).
"""
import json
import logging
import uuid
from datetime import datetime, timezone

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message, connect_robust

from app.config import settings

logger = logging.getLogger(__name__)

_connection: aio_pika.RobustConnection | None = None
_exchange: aio_pika.Exchange | None = None


async def _get_exchange() -> aio_pika.Exchange:
    """Lazily open the connection and declare (idempotently) the topic exchange."""
    global _connection, _exchange
    if _exchange is None:
        _connection = await connect_robust(settings.rabbitmq_url)
        channel = await _connection.channel()
        _exchange = await channel.declare_exchange(
            settings.rabbitmq_exchange, ExchangeType.TOPIC, durable=True
        )
    return _exchange


async def publish_live_event(
    event_type: str, night_id: uuid.UUID | None, data: dict
) -> bool:
    """Publish one domain event using the shared LiveEvent envelope.

    Returns True on success, False (logged) on failure.
    """
    global _connection, _exchange
    if not settings.rabbitmq_url:
        logger.warning("RABBITMQ_URL not set; skipping publish of %s", event_type)
        return False
    envelope = {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "night_id": str(night_id) if night_id is not None else None,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }
    try:
        exchange = await _get_exchange()
        message = Message(
            body=json.dumps(envelope).encode(),
            content_type="application/json",
            delivery_mode=DeliveryMode.PERSISTENT,
        )
        await exchange.publish(message, routing_key=event_type)
        logger.info("published %s", event_type)
        return True
    except Exception:
        logger.exception("failed to publish %s", event_type)
        # Drop cached connection so the next call reconnects fresh.
        _connection, _exchange = None, None
        return False
