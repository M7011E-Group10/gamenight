"""Settings defaults and realm-role parsing."""

from app.config import Settings


def test_defaults_match_env_example():
    s = Settings()
    assert s.service_name == "live-update-service"
    assert s.api_prefix == "/api/live"
    assert s.keycloak_url == "http://keycloak:8080"
    assert s.keycloak_realm == "gamenight"
    assert s.keycloak_issuer is None
    assert s.keycloak_audience is None
    assert s.rabbitmq_exchange == "gamenight.events"
    assert s.max_streams_total == 1000
    assert s.max_streams_per_user == 5
    assert s.replay_buffer_size == 100


def test_allowed_roles_parses_comma_list():
    s = Settings(required_roles="host,member")
    assert s.allowed_roles == frozenset({"host", "member"})


def test_allowed_roles_strips_whitespace_and_empty_entries():
    s = Settings(required_roles=" host ,  member ,, ")
    assert s.allowed_roles == frozenset({"host", "member"})
