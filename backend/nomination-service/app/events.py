import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import aio_pika

from app.config import settings
from app.schemas import LiveEvent

logger = logging.getLogger(__name__)


class RabbitEventPublisher:
    """Publishes LiveEvent envelopes to the shared topic exchange, routed by event_type."""

    def __init__(self) -> None:
        self._connection: Any = None
        self._exchange: Any = None

    async def start(self) -> None:
        self._connection = await self._connect_with_retry()
        channel = await self._connection.channel()
        self._exchange = await channel.declare_exchange(
            settings.rabbitmq_exchange,
            aio_pika.ExchangeType.TOPIC,
            durable=True,
        )
        logger.info("Publishing events to RabbitMQ exchange %s", settings.rabbitmq_exchange)

    async def _connect_with_retry(self) -> Any:
        attempts = max(1, settings.rabbitmq_connect_attempts)
        delay = 0.5
        for attempt in range(1, attempts + 1):
            try:
                return await aio_pika.connect_robust(settings.rabbitmq_url)
            except (aio_pika.exceptions.AMQPException, OSError) as exc:
                if attempt == attempts:
                    raise
                logger.warning(
                    "RabbitMQ not reachable (attempt %d/%d): %s; retrying in %.1fs",
                    attempt,
                    attempts,
                    exc,
                    delay,
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, settings.rabbitmq_connect_max_delay_seconds)

    async def stop(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None
            self._exchange = None

    @property
    def is_connected(self) -> bool:
        return self._connection is not None and not self._connection.is_closed

    async def publish(self, event_type: str, night_id: str, data: dict[str, Any]) -> LiveEvent:
        if self._exchange is None:
            raise RuntimeError("RabbitMQ publisher is not started")
        event = LiveEvent(
            event_id=str(uuid.uuid4()),
            event_type=event_type,
            night_id=night_id,
            occurred_at=datetime.now(timezone.utc),
            data=data,
        )
        message = aio_pika.Message(
            body=event.model_dump_json().encode(),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=event.event_id,
            type=event_type,
        )
        await self._exchange.publish(message, routing_key=event_type)
        return event
