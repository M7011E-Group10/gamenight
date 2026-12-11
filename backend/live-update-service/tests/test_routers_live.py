"""Route tests for /api/live/stream over real EventHub state.

Auth is overridden (its own suite covers Keycloak); SSE framing, replay via
Last-Event-ID, and stream limits all run against the genuine router + hub. The
ASGI app is driven with a small streaming driver (see asgi_stream.py) because
httpx.ASGITransport buffers responses and can never return for an endless SSE
stream.
"""

import json

from fastapi import FastAPI

from app.auth import require_member
from app.events import EventHub
from app.routers.live import router as live_router
from app.schemas import LiveEvent
from tests.asgi_stream import StreamDriver

_CLAIMS = {"sub": "u1", "realm_access": {"roles": ["host"]}}


def _make_app(hub: EventHub | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(live_router, prefix="/api/live")
    app.state.event_hub = hub or EventHub()
    app.dependency_overrides[require_member] = lambda: _CLAIMS
    return app


async def test_stream_connected_first_then_live_sse_framing():
    hub = EventHub()
    driver = await StreamDriver(_make_app(hub), "/api/live/stream?night_id=n1").start()
    assert driver.status == 200
    assert driver.response_headers["content-type"].startswith("text/event-stream")
    assert driver.response_headers["cache-control"] == "no-cache"
    assert driver.response_headers["x-accel-buffering"] == "no"
    event = LiveEvent(event_type="vote.cast", night_id="n1", event_id="e1", data={"game": "g1"})
    await hub.publish(event)  # same loop as the queue → delivered immediately
    lines = await driver.lines_until_data()
    await driver.finish()

    assert lines[0] == ": connected"
    assert "event: vote.cast" in lines
    assert "id: e1" in lines
    data_line = next(line for line in lines if line.startswith("data:"))
    payload = json.loads(data_line[len("data: ") :])
    assert payload["event_type"] == "vote.cast"
    assert payload["event_id"] == "e1"
    assert payload["night_id"] == "n1"
    assert payload["data"] == {"game": "g1"}


async def test_last_event_id_replays_newer_events_without_new_publish():
    hub = EventHub()
    await hub.publish(LiveEvent(event_type="vote.cast", night_id="n1", event_id="e1"))
    await hub.publish(LiveEvent(event_type="result.decided", night_id="n1", event_id="e2"))
    driver = await StreamDriver(
        _make_app(hub), "/api/live/stream?night_id=n1", headers=[("Last-Event-ID", "e1")]
    ).start()
    lines = await driver.lines_until_data()  # replayed on open; nothing new is published
    await driver.finish()

    assert "id: e2" in lines
    assert "id: e1" not in lines  # the known id itself is not resent
    data_line = next(line for line in lines if line.startswith("data:"))
    assert json.loads(data_line[len("data: ") :])["event_id"] == "e2"


async def test_second_stream_beyond_limit_returns_429():
    hub = EventHub(max_total=1)
    app = _make_app(hub)
    first = await StreamDriver(app, "/api/live/stream?night_id=n1").start()
    rejected = await StreamDriver(app, "/api/live/stream?night_id=n2").start()
    body = await rejected.finish()
    await first.finish()
    assert rejected.status == 429
    assert "Too many open streams" in json.loads(body)["detail"]


async def test_night_id_is_required_query_param():
    driver = await StreamDriver(_make_app(), "/api/live/stream").start()
    await driver.finish()
    assert driver.status == 422
