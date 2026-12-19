from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    service_name: str = "voting-service"
    api_prefix: str = "/api/votes"
    database_url: str | None = None
    db_schema: str = "votes"
    run_migrations: bool = True
    keycloak_url: str = "http://keycloak:8080"
    keycloak_realm: str = "gamenight"
    keycloak_issuer: str | None = None
    keycloak_audience: str | None = None
    required_roles: str = "host,member"
    rabbitmq_url: str | None = None
    rabbitmq_exchange: str = "gamenight.events"
    rabbitmq_connect_attempts: int = 10
    rabbitmq_connect_max_delay_seconds: float = 10.0
    # Durable queue fed with nomination events to maintain available_games.
    rabbitmq_nominations_queue: str = "voting-service.nominations"
    nomination_service_url: str = "http://nomination-service:8000"
    nomination_timeout_seconds: float = 5.0
    validate_nomination_fallback: bool = False

    @property
    def allowed_roles(self) -> frozenset[str]:
        return frozenset(role.strip() for role in self.required_roles.split(",") if role.strip())


settings = Settings()
