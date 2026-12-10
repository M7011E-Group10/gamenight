"""Test bootstrap: pin environment variables BEFORE any app.* import happens.

pytest imports this conftest before collecting test modules, so the env vars
exist when app.config instantiates Settings and app.database builds the engine.
The asyncpg engine is created lazily (no connection at import time), which is
exactly what keeps the unit layer free of Docker/network dependencies.

RUN_MIGRATIONS is pinned false so that even an accidental lifespan execution
never shells out to Alembic against a database that may not exist here.
"""
import os

os.environ.setdefault("SERVICE_NAME", "voting-service")
os.environ.setdefault("API_PREFIX", "/api/votes")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://test:test@localhost:5432/gamenight"
)
os.environ.setdefault("DB_SCHEMA", "votes")
os.environ.setdefault("RUN_MIGRATIONS", "false")
os.environ.setdefault("KEYCLOAK_URL", "http://keycloak:8080")
os.environ.setdefault("KEYCLOAK_REALM", "gamenight")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
os.environ.setdefault("RABBITMQ_EXCHANGE", "gamenight.events")
