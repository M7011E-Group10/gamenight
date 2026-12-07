import asyncio
import logging
from collections import deque
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import aio_pika
from aio_pika.abc import AbstractIncomingMessage

from app.config import settings
from app.schemas import LiveEvent

logger = logging.getLogger(__name__)
_QUEUE_SIZE = 100

class StreamLimitExceeded(Exception):
    pass

class Subscription:
    """A registered stream. A None item on the queue signals service shutdown."""

    def __init__(
        self,
        hub: "EventHub",
        queue: asyncio.Queue[LiveEvent | None],
        night_id: str | None,
        user_id: str | None,
    ) -> None:
        self._hub = hub
        self.queue = queue
        self.night_id = night_id
        self.user_id = user_id

    def close(self) -> None:
        self._hub._remove(self)

class EventHub:
    def __init__(
        self,
        max_total: int | None = None,
        max_per_user: int | None = None,
        replay_size: int | None = None,
    ) -> None:
        self._max_total = settings.max_streams_total if max_total is None else max_total
        self._max_per_user = settings.max_streams_per_user if max_per_user is None else max_per_user
        self._subscriptions: set[Subscription] = set()
        self._history: deque[LiveEvent] = deque(
            maxlen=settings.replay_buffer_size if replay_size is None else replay_size
        )
        self.dropped_events = 0

    def open(
        self,
        night_id: str | None = None,
        user_id: str | None = None,
        last_event_id: str | None = None,
    ) -> Subscription:
        """Register a stream, optionally replaying events newer than last_event_id.

        Registration and replay happen without awaiting, so no event can be missed
        or delivered twice between the two.
        """
        if len(self._subscriptions) >= self._max_total:
            raise StreamLimitExceeded("Too many open streams")
        if user_id is not None and (
            sum(1 for sub in self._subscriptions if sub.user_id == user_id)
            >= self._max_per_user
        ):
            raise StreamLimitExceeded("Too many open streams for this user")

        queue: asyncio.Queue[LiveEvent | None] = asyncio.Queue(maxsize=_QUEUE_SIZE)
        for event in self._replay(last_event_id, night_id)[-_QUEUE_SIZE:]:
            queue.put_nowait(event)
        subscription = Subscription(self, queue, night_id, user_id)
        self._subscriptions.add(subscription)
        return subscription

    @asynccontextmanager
    async def subscribe(
        self,
        night_id: str | None = None,
        user_id: str | None = None,
        last_event_id: str | None = None,
    ) -> AsyncGenerator[asyncio.Queue[LiveEvent | None], None]:
        subscription = self.open(night_id, user_id, last_event_id)
        try:
            yield subscription.queue
        finally:
            subscription.close()

    async def publish(self, event: LiveEvent) -> None:
        if event.event_id is not None:
            self._history.append(event)
        for subscription in tuple(self._subscriptions):
            if subscription.night_id is not None and subscription.night_id != event.night_id:
                continue
            queue = subscription.queue
            if queue.full():
                queue.get_nowait()
                self.dropped_events += 1
                logger.warning(
                    "Dropped oldest event for a slow subscriber (total dropped: %d)",
                    self.dropped_events,
                )
            queue.put_nowait(event)

    def close(self) -> None:
        """Tell every open stream to finish so shutdown does not hang on them."""
        for subscription in tuple(self._subscriptions):
            queue = subscription.queue
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(None)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscriptions)

    def _remove(self, subscription: Subscription) -> None:
        self._subscriptions.discard(subscription)

    def _replay(self, last_event_id: str | None, night_id: str | None) -> list[LiveEvent]:
        if last_event_id is None:
            return []
        history = list(self._history)
        for index in range(len(history) - 1, -1, -1):
            if history[index].event_id == last_event_id:
                return [
                    event
                    for event in history[index + 1 :]
                    if night_id is None or event.night_id == night_id
                ]
        # The id is unknown (e.g. evicted or service restarted): nothing to replay.
        return []

class RabbitEventConsumer:
    def __init__(self, hub: EventHub) -> None:
        self._hub = hub
        self._connection: Any = None

    async def start(self) -> None:
        self._connection = await self._connect_with_retry()
        channel = await self._connection.channel()
        exchange = await channel.declare_exchange(
            settings.rabbitmq_exchange,
            aio_pika.ExchangeType.TOPIC,
            durable=True,
        )
        queue = await channel.declare_queue(exclusive=True, auto_delete=True)
        await queue.bind(exchange, routing_key="#")
        await queue.consume(self._on_message)
        logger.info("Consuming events from RabbitMQ exchange %s", settings.rabbitmq_exchange)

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

    @property
    def is_connected(self) -> bool:
        return self._connection is not None and not self._connection.is_closed

    async def _on_message(self, message: AbstractIncomingMessage) -> None:
        async with message.process(requeue=False):
            try:
                event = LiveEvent.model_validate_json(message.body)
            except ValueError as exc:
                logger.warning("Discarding invalid RabbitMQ event: %s", exc)
                return
            await self._hub.publish(event)