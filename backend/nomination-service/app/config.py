from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    service_name: str = "nomination-service"
    api_prefix: str = "/api/nominations"
    database_url: str = "postgresql+asyncpg://elias:jahlmar@postgres:5432/gamenight"
    db_schema: str = "nominations"
    # Run Alembic migrations on startup. Disable if migrations are run separately.
    run_migrations: bool = True
    keycloak_url: str = "http://keycloak:8080"
    keycloak_realm: str = "gamenight"
    keycloak_issuer: str | None = None
    keycloak_audience: str | None = None
    # Comma-separated Keycloak realm roles allowed to use the API.
    required_roles: str = "host,member"
    # Realm role that may withdraw anyone's nomination.
    host_role: str = "host"
    rabbitmq_url: str = "amqp://guest:guest@rabbitmq:5672/"
    rabbitmq_exchange: str = "gamenight.events"
    rabbitmq_connect_attempts: int = 10
    rabbitmq_connect_max_delay_seconds: float = 10.0
    max_nominations_per_user: int = 3
    steam_store_url: str = "https://store.steampowered.com"
    steam_country_code: str = "SE"
    steam_language: str = "english"
    steam_timeout_seconds: float = 5.0

    @property
    def allowed_roles(self) -> frozenset[str]:
        return frozenset(role.strip() for role in self.required_roles.split(",") if role.strip())


settings = Settings()
