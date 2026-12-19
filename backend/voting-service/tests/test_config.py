from app.config import Settings


def test_defaults(monkeypatch):
    # Remove the vars pinned by conftest so we see the true config defaults.
    for var in (
        "SERVICE_NAME",
        "API_PREFIX",
        "DB_SCHEMA",
        "DATABASE_URL",
        "RUN_MIGRATIONS",
        "KEYCLOAK_URL",
        "KEYCLOAK_REALM",
        "RABBITMQ_URL",
        "RABBITMQ_EXCHANGE",
        "RABBITMQ_NOMINATIONS_QUEUE",
        "VALIDATE_NOMINATION_FALLBACK",
    ):
        monkeypatch.delenv(var, raising=False)
    s = Settings()
    assert s.service_name == "voting-service"
    assert s.api_prefix == "/api/votes"
    assert s.database_url is None
    assert s.db_schema == "votes"
    assert s.run_migrations is True
    assert s.keycloak_url == "http://keycloak:8080"
    assert s.keycloak_realm == "gamenight"
    assert s.keycloak_issuer is None
    assert s.keycloak_audience is None
    assert s.required_roles == "host,member"
    assert s.rabbitmq_url is None
    assert s.rabbitmq_exchange == "gamenight.events"
    assert s.rabbitmq_connect_attempts == 10
    assert s.rabbitmq_connect_max_delay_seconds == 10.0
    assert s.rabbitmq_nominations_queue == "voting-service.nominations"
    assert s.validate_nomination_fallback is False


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("SERVICE_NAME", "custom-service")
    monkeypatch.setenv("DB_SCHEMA", "votes_test")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/otherdb")
    monkeypatch.setenv("RUN_MIGRATIONS", "false")
    monkeypatch.setenv("KEYCLOAK_ISSUER", "http://localhost:9090/realms/gamenight")
    monkeypatch.setenv("RABBITMQ_NOMINATIONS_QUEUE", "votes.test")
    monkeypatch.setenv("VALIDATE_NOMINATION_FALLBACK", "true")
    s = Settings()
    assert s.service_name == "custom-service"
    assert s.db_schema == "votes_test"
    assert s.database_url == "postgresql+asyncpg://u:p@localhost:5432/otherdb"
    assert s.run_migrations is False
    assert s.keycloak_issuer == "http://localhost:9090/realms/gamenight"
    assert s.rabbitmq_nominations_queue == "votes.test"
    assert s.validate_nomination_fallback is True


def test_allowed_roles_parsed_from_comma_separated():
    s = Settings(required_roles="host, member ,admin,,")
    assert s.allowed_roles == frozenset({"host", "member", "admin"})


def test_allowed_roles_default():
    s = Settings()
    assert s.allowed_roles == frozenset({"host", "member"})
