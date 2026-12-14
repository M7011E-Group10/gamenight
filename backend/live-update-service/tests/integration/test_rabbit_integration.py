"""RabbitMQ-backed integration tests for /api/live.

Real broker, real consumer, real SSE round-trip — see conftest.py for what
stays stubbed and how to point the layer at a different RabbitMQ.
"""

import asyncio
import json


async def test_sse_stream_receives_event_from_real_exchange(live_client, publish_event):
    """An event published to the shared topic exchange by 'another service'
    must arrive on the night's SSE stream with correct framing.

    Driven with StreamDriver (tests/asgi_stream.py): httpx.ASGITransport
    buffers whole responses and can never yield for an endless SSE stream.
    """
    from app.main import app
    from tests.asgi_stream import StreamDriver

    event = {
        "event_type": "vote.cast",
        "night_id": "n1",
        "event_id": "e-int-1",
        "data": {"game": "g1", "voter": "u9"},
    }
    driver = await StreamDriver(app, "/api/live/stream?night_id=n1").start()
    assert driver.status == 200
    # The subscription is open (headers sent); now feed it through the broker.
    await publish_event(event)
    lines = await asyncio.wait_for(driver.lines_until_data(), timeout=15)
    await driver.finish()

    assert lines[0] == ": connected"
    assert "event: vote.cast" in lines
    assert "id: e-int-1" in lines
    data_line = next(line for line in lines if line.startswith("data:"))
    payload = json.loads(data_line[len("data: ") :])
    assert payload["event_id"] == "e-int-1"
    assert payload["night_id"] == "n1"
    assert payload["data"] == {"game": "g1", "voter": "u9"}


async def test_healthz_ok_with_real_consumer(live_client):
    r = await live_client.client.get("/api/live/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["service"] == "live-update-service"
    assert isinstance(body["subscribers"], int)
    assert isinstance(body["dropped_events"], int)

    r_root = await live_client.client.get("/healthz")
    assert r_root.status_code == 200


async def test_invalid_broker_message_does_not_break_service(live_client, publish_event):
    """Garbage on the shared exchange is discarded; the consumer keeps serving."""
    await publish_event(b"this is not json", routing_key="vote.cast")
    await asyncio.sleep(1.0)  # give the consumer time to process (and survive)
    r = await live_client.client.get("/api/live/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
