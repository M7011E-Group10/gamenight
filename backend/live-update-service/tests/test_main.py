"""Full-app wiring tests for /api/live.

healthz() runs directly against real EventHub state (no broker needed); route
registration is verified on the module app without starting the RabbitMQ
consumer — that happens in the integration layer.
"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.main as main
from app.events import EventHub


def _fake_request(consumer):
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(event_hub=EventHub(), rabbit_consumer=consumer)
        )
    )


class _ConnectedConsumer:
    is_connected = True


class _DisconnectedConsumer:
    is_connected = False


async def test_healthz_ok_when_connected():
    body = await main.healthz(_fake_request(_ConnectedConsumer()))
    assert body["status"] == "ok"
    assert body["service"] == "live-update-service"
    assert body["subscribers"] == 0
    assert body["dropped_events"] == 0


async def test_healthz_503_when_disconnected():
    with pytest.raises(HTTPException) as ei:
        await main.healthz(_fake_request(_DisconnectedConsumer()))
    assert ei.value.status_code == 503
    assert "not connected" in ei.value.detail


def test_route_paths_registered():
    paths = {route.path for route in main.app.routes}
    assert "/api/live/stream" in paths
    assert "/api/live/healthz" in paths
    assert "/healthz" in paths
    assert "/api/live" in paths