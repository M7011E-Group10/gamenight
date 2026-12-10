import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import aio_pika
from aio_pika.abc import AbstractIncomingMessage
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.database import SessionLocal
from app.models import AvailableGame
from app.schemas import LiveEvent

logger = logging.getLogger(__name__)

GAME_NOMINATED = "game.nominated"
NOMINATION_WITHDRAWN = "nomination.withdrawn"
NOMINATION_EVENTS = (GAME_NOMINATED, NOMINATION_WITHDRAWN)

# Pause before requeueing a message whose handling failed (e.g. DB down), so
# a persistent failure doesn't turn into a hot redelivery loop.
_REQUEUE_DELAY_SECONDS = 1.0


async def _connect_with_retry() -> Any:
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


class RabbitEventPublisher:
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
        return await _connect_with_retry()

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


class NominationConsumer:
    """Keeps the local available_games table in sync with nomination events.

    Uses a durable named queue so nominations published while this service is
    down are delivered once it is back. prefetch_count=1 keeps handling in
    publish order (a withdrawal must not be overtaken by its own nomination).
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] = SessionLocal) -> None:
        self._session_factory = session_factory
        self._connection: Any = None

    async def start(self) -> None:
        self._connection = await _connect_with_retry()
        channel = await self._connection.channel()
        await channel.set_qos(prefetch_count=1)
        exchange = await channel.declare_exchange(
            settings.rabbitmq_exchange,
            aio_pika.ExchangeType.TOPIC,
            durable=True,
        )
        queue = await channel.declare_queue(settings.rabbitmq_nominations_queue, durable=True)
        for routing_key in NOMINATION_EVENTS:
            await queue.bind(exchange, routing_key=routing_key)
        await queue.consume(self._on_message)
        logger.info("Consuming nomination events on queue %s", settings.rabbitmq_nominations_queue)

    async def stop(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    @property
    def is_connected(self) -> bool:
        return self._connection is not None and not self._connection.is_closed

    async def _on_message(self, message: AbstractIncomingMessage) -> None:
        try:
            event = LiveEvent.model_validate_json(message.body)
            nomination_id = uuid.UUID(str(event.data["id"]))
            night_id = event.night_id or event.data["night_id"]
            if not isinstance(night_id, str) or not night_id:
                raise ValueError("missing night_id")
        except (ValueError, KeyError, TypeError) as exc:
            # Malformed: retrying can never succeed, so drop it.
            logger.warning("Discarding invalid nomination event: %s", exc)
            await message.reject(requeue=False)
            return

        try:
            await self.apply(event.event_type, nomination_id, night_id, event.data)
        except Exception:
            logger.exception(
                "Failed to apply %s for nomination %s", event.event_type, nomination_id
            )
            await asyncio.sleep(_REQUEUE_DELAY_SECONDS)
            await message.nack(requeue=True)
            return
        await message.ack()

    async def apply(
        self, event_type: str, nomination_id: uuid.UUID, night_id: str, data: dict[str, Any]
    ) -> None:
        """Idempotent: redelivered events leave the table in the same state."""
        if event_type == GAME_NOMINATED:
            steam_app_id = data.get("steam_app_id")
            game_name = data.get("game_name")
            stmt = (
                insert(AvailableGame)
                .values(
                    nomination_id=nomination_id,
                    night_id=night_id[:100],
                    steam_app_id=steam_app_id if isinstance(steam_app_id, int) else None,
                    game_name=game_name[:300] if isinstance(game_name, str) else None,
                )
                .on_conflict_do_nothing(index_elements=["nomination_id"])
            )
        elif event_type == NOMINATION_WITHDRAWN:
            stmt = delete(AvailableGame).where(AvailableGame.nomination_id == nomination_id)
        else:
            logger.debug("Ignoring unrelated event %s", event_type)
            return

        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()
