"""RabbitMQ-backed integration layer for /api/live.

Answers "does it work against a real broker?": runs the REAL app including
its lifespan, so the genuine RabbitEventConsumer connects, declares the topic
exchange, binds '#' on an exclusive queue and consumes. Events are published
to the real exchange over our own channel — the same path every other service
uses to feed this one.

Skips cleanly when the broker is unreachable (a real aio_pika probe, not just
a TCP check), so the unit layer remains runnable without Docker.

Environment overrides:
  INTEGRATION_RABBITMQ_URL  default amqp://ablin:janqvist@localhost:5672/
                            (matches gamenight-rabbitmq' published port in docker-compose.yml)
"""

import asyncio
import json
import os
from types import SimpleNamespace

import httpx
import pytest


def _skip_or_fail(reason: str):
    """Skip when infrastructure is missing locally, but FAIL in CI.

    CI sets REQUIRE_INTEGRATION=1 so a broken Postgres/RabbitMQ service
    container turns the build red instead of silently skipping every test.
    """
    if os.environ.get("REQUIRE_INTEGRATION") == "1":
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


_DEFAULT_URL = "amqp://ablin:janqvist@localhost:5672/"


def _broker_url() -> str:
    return os.environ.get("INTEGRATION_RABBITMQ_URL", _DEFAULT_URL)


# The app's consumer must target exactly the broker the probe checks; the
# compose hostname (rabbitmq) does not resolve from the host machine. Set
# before app.config is imported so settings.rabbitmq_url picks it up.
os.environ["RABBITMQ_URL"] = _broker_url()


@pytest.fixture(scope="session")
def rabbitmq_available():
    """Real connect probe; skips the whole layer if we can't reach the broker."""
    try:
        import aio_pika
    except ImportError as exc:
        _skip_or_fail(f"aio-pika not installed in this environment ({exc}).")

    async def probe():
        conn = await asyncio.wait_for(aio_pika.connect_robust(_broker_url()), timeout=5)
        await conn.close()

    try:
        asyncio.run(probe())
    except Exception as exc:
        _skip_or_fail(
            f"RabbitMQ unreachable at {_broker_url()} ({exc.__class__.__name__}). "
            "Start the stack (docker compose up gamenight-rabbitmq) or point "
            "INTEGRATION_RABBITMQ_URL at a live broker."
        )
    return True


@pytest.fixture()
async def live_client(rabbitmq_available):
    """Real app + real RabbitEventConsumer, one fresh consumer queue per test.

    Function-scoped on purpose: pytest-asyncio uses function-scoped loops here,
    so each test reconnects and gets its own exclusive auto-delete queue.
    """
    from app.auth import require_member
    from app.config import settings
    from app.main import app

    url = _broker_url()
    async with app.router.lifespan_context(app):  # starts the real consumer
        app.dependency_overrides[require_member] = lambda: {
            "sub": "integration",
            "realm_access": {"roles": ["host"]},
        }
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield SimpleNamespace(
                client=client,
                hub=app.state.event_hub,
                consumer=app.state.rabbit_consumer,
                url=url,
                exchange=settings.rabbitmq_exchange,
            )
        app.dependency_overrides.pop(require_member, None)


@pytest.fixture()
def publish_event(live_client):
    """Publish to the REAL exchange over our own channel (cross-service path)."""
    import aio_pika

    async def _publish(event: dict | bytes, routing_key: str | None = None):
        body = event if isinstance(event, bytes) else json.dumps(event).encode()
        connection = await aio_pika.connect_robust(live_client.url)
        try:
            channel = await connection.channel()
            exchange = await channel.declare_exchange(
                live_client.exchange, aio_pika.ExchangeType.TOPIC, durable=True
            )
            message = aio_pika.Message(body=body)
            # The consumer binds '#' so any key routes; use an explicit
            # non-empty key when the caller does not supply one.
            await exchange.publish(message, routing_key or "live.event")
        finally:
            await connection.close()

    return _publish
