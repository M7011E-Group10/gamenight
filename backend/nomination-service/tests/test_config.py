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
    ):
        monkeypatch.delenv(var, raising=False)
    s = Settings()
    assert s.service_name == "nomination-service"
    assert s.api_prefix == "/api/nominations"
    assert s.database_url == "postgresql+asyncpg://elias:jahlmar@postgres:5432/gamenight"
    assert s.db_schema == "nominations"
    assert s.run_migrations is True
    assert s.keycloak_url == "http://keycloak:8080"
    assert s.keycloak_realm == "gamenight"
    assert s.keycloak_issuer is None
    assert s.keycloak_audience is None
    assert s.required_roles == "host,member"
    assert s.host_role == "host"
    assert s.rabbitmq_url == "amqp://guest:guest@rabbitmq:5672/"
    assert s.rabbitmq_exchange == "gamenight.events"
    assert s.rabbitmq_connect_attempts == 10
    assert s.rabbitmq_connect_max_delay_seconds == 10.0
    assert s.max_nominations_per_user == 3
    assert s.steam_store_url == "https://store.steampowered.com"
    assert s.steam_country_code == "SE"
    assert s.steam_language == "english"
    assert s.steam_timeout_seconds == 5.0


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("SERVICE_NAME", "custom-service")
    monkeypatch.setenv("DB_SCHEMA", "nominations_test")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/otherdb"
    )
    monkeypatch.setenv("MAX_NOMINATIONS_PER_USER", "5")
    monkeypatch.setenv("RUN_MIGRATIONS", "false")
    monkeypatch.setenv("KEYCLOAK_ISSUER", "http://localhost:9090/realms/gamenight")
    s = Settings()
    assert s.service_name == "custom-service"
    assert s.db_schema == "nominations_test"
    assert s.database_url == "postgresql+asyncpg://u:p@localhost:5432/otherdb"
    assert s.max_nominations_per_user == 5
    assert s.run_migrations is False
    assert s.keycloak_issuer == "http://localhost:9090/realms/gamenight"


def test_allowed_roles_parsed_from_comma_separated():
    s = Settings(required_roles="host, member ,admin,,")
    assert s.allowed_roles == frozenset({"host", "member", "admin"})


def test_allowed_roles_default():
    s = Settings()
    assert s.allowed_roles == frozenset({"host", "member"})