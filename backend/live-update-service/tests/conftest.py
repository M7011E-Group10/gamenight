"""Test bootstrap: pin environment variables BEFORE any app.* import happens.

pytest imports this conftest before collecting test modules, so the env vars
exist when app.config instantiates Settings. This service has no database —
its state is an in-memory EventHub fed by RabbitMQ — so there is no
DATABASE_URL to pin; nothing connects at import time and the unit layer stays
free of Docker/network dependencies.
"""

import os

os.environ.setdefault("SERVICE_NAME", "live-update-service")
os.environ.setdefault("API_PREFIX", "/api/live")
os.environ.setdefault("KEYCLOAK_URL", "http://keycloak:8080")
os.environ.setdefault("KEYCLOAK_REALM", "gamenight")
os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
os.environ.setdefault("RABBITMQ_EXCHANGE", "gamenight.events")
