"""Test bootstrap: pin environment variables BEFORE any app.* import happens.

pytest imports this conftest before collecting test modules, so the env vars
exist when app.config instantiates Settings and app.database builds the engine.
The asyncpg engine is created lazily (no connection at import time), which is
exactly what keeps the unit layer free of Docker/network dependencies.
"""
import os

os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://test:test@localhost:5432/gamenight"
)
os.environ.setdefault("DB_SCHEMA", "nights")
os.environ.setdefault("SERVICE_NAME", "game-night-service")
os.environ.setdefault("API_PREFIX", "/api/nights")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
os.environ.setdefault("RABBITMQ_EXCHANGE", "gamenight.events")
# KEYCLOAK_URL stays at its config default (http://keycloak:8080/auth). Auth
# unit tests replace the JWKS client with a stub, so nothing hits the network.
