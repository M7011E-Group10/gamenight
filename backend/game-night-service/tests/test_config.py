from app.config import Settings


def test_defaults(monkeypatch):
    # Remove the vars pinned by conftest so we see the true config defaults.
    for var in (
        "SERVICE_NAME",
        "API_PREFIX",
        "DB_SCHEMA",
        "RUN_MIGRATIONS",
        "DATABASE_URL",
        "KEYCLOAK_ISSUER",
        "RABBITMQ_URL",
        "RABBITMQ_EXCHANGE",
    ):
        monkeypatch.delenv(var, raising=False)
    s = Settings()
    assert s.service_name == "service"
    assert s.api_prefix == "/api"
    assert s.keycloak_realm == "gamenight"
    assert s.keycloak_issuer is None
    assert s.rabbitmq_exchange == "gamenight.events"
    assert s.database_url is None
    assert s.db_schema is None
    assert s.run_migrations is True


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("SERVICE_NAME", "custom-service")
    monkeypatch.setenv("KEYCLOAK_ISSUER", "http://localhost:9090/realms/gamenight")
    monkeypatch.setenv("DB_SCHEMA", "nights")
    monkeypatch.setenv("RUN_MIGRATIONS", "false")
    s = Settings()
    assert s.service_name == "custom-service"
    assert s.keycloak_issuer == "http://localhost:9090/realms/gamenight"
    assert s.db_schema == "nights"
    assert s.run_migrations is False
