from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    service_name: str = "live-update-service"
    api_prefix: str = "/api/live"
    keycloak_url: str = "http://keycloak:8080"
    keycloak_realm: str = "gamenight"
    keycloak_issuer: str | None = None
    keycloak_audience: str | None = None
    # Comma-separated Keycloak realm roles allowed to open a stream.
    required_roles: str = "host,member"
    rabbitmq_url: str = "amqp://guest:guest@rabbitmq:5672/"
    rabbitmq_exchange: str = "gamenight.events"
    rabbitmq_connect_attempts: int = 10
    rabbitmq_connect_max_delay_seconds: float = 10.0
    max_streams_total: int = 1000
    max_streams_per_user: int = 5
    replay_buffer_size: int = 100

    @property
    def allowed_roles(self) -> frozenset[str]:
        return frozenset(role.strip() for role in self.required_roles.split(",") if role.strip())


settings = Settings()
