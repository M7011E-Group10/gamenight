from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    service_name: str = "service"
    api_prefix: str = "/api"
    database_url: str | None = None
    db_schema: str | None = None
    keycloak_url: str = "http://keycloak:8080/auth"
    keycloak_realm: str = "gamenight"
    rabbitmq_url: str = "amqp://guest:guest@rabbitmq:5672/"
    rabbitmq_exchange: str = "gamenight.events"


settings = Settings()
