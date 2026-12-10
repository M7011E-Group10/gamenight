"""Test bootstrap: pin environment variables BEFORE any app.* import happens.

pytest imports this conftest before collecting test modules, so the env vars
exist when app.config instantiates Settings and app.database builds the engine.
The asyncpg engine is created lazily (no connection at import time), which is
exactly what keeps the unit layer free of Docker/network dependencies.

RUN_MIGRATIONS is pinned false so that even an accidental lifespan execution
never shells out to Alembic against a database that may not exist here.
"""
import os

os.environ.setdefault("SERVICE_NAME", "nomination-service")
os.environ.setdefault("API_PREFIX", "/api/nominations")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://test:test@localhost:5432/gamenight"
)
os.environ.setdefault("DB_SCHEMA", "nominations")
os.environ.setdefault("RUN_MIGRATIONS", "false")
os.environ.setdefault("KEYCLOAK_URL", "http://keycloak:8080")
os.environ.setdefault("KEYCLOAK_REALM", "gamenight")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
os.environ.setdefault("RABBITMQ_EXCHANGE", "gamenight.events")

# ---------------------------------------------------------------------------
# Shared local fake of the public Steam store API.
#
# The interesting code in app.steam is response interpretation (filtering,
# type checks, failure mapping), so tests run the REAL httpx.AsyncClient over
# a real socket against this ThreadingHTTPServer on 127.0.0.1 instead of
# depending on the live Steam API or stubbing the client.
#
# Canned responses are set per test via state["responses"]:
#   state["responses"]["/api/storesearch/"] = (status_code, payload)
#   state["responses"]["/api/appdetails"]   = (status_code, payload)
# where payload is a JSON-encodable object, or raw bytes/str to serve an
# undecodable body. state["requests"] records every (path, query) received so
# tests can assert the genuine query-parameter flow (cc/l/term/appids).
# ---------------------------------------------------------------------------
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest


def _make_steam_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlsplit(self.path)
            state["requests"].append((parsed.path, parse_qs(parsed.query)))
            canned = state["responses"].get(parsed.path)
            if canned is None:
                self.send_response(404)
                self.end_headers()
                return
            status_code, payload = canned
            body = (
                payload
                if isinstance(payload, (bytes, bytearray))
                else json.dumps(payload).encode()
            )
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


@pytest.fixture(scope="module")
def steam_server():
    """Real local HTTP server standing in for store.steampowered.com."""
    state = {"responses": {}, "requests": []}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_steam_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_address[1]}", state=state)
    server.shutdown()
    thread.join(timeout=5)


@pytest.fixture(autouse=True)
def _reset_steam_state(steam_server):
    # Module-scoped server is shared across tests; clear its canned responses
    # and request log so no test inherits another test's Steam world.
    steam_server.state["responses"].clear()
    steam_server.state["requests"].clear()
    yield