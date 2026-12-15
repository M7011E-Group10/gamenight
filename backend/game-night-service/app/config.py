from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    service_name: str = "service"
    api_prefix: str = "/api"
    database_url: str | None = None
    db_schema: str | None = None
    run_migrations: bool = True
    keycloak_url: str = "http://keycloak:8080/auth"
    keycloak_realm: str = "gamenight"
    # Optional override for the token issuer claim (host-side URL), e.g.
    # http://localhost:9090/realms/gamenight when Keycloak is published on a
    # host port different from the in-cluster KEYCLOAK_URL used for JWKS.
    keycloak_issuer: str | None = None
    rabbitmq_url: str = "amqp://guest:guest@rabbitmq:5672/"
    rabbitmq_exchange: str = "gamenight.events"


settings = Settings()
