"""Unit tests for Keycloak JWT verification.

The PyJWKClient (network-bound) is replaced by a stub; tokens are real RS256
JWTs signed with freshly generated RSA keys, so signature/issuer validation
exercises the genuine PyJWT code paths.
"""

from cryptography.hazmat.primitives.asymmetric import rsa

import jwt as pyjwt
import pytest
from fastapi import HTTPException

import app.auth as auth

# Matches the config defaults: KEYCLOAK_URL http://keycloak:8080/auth + realm.
DEFAULT_ISS = "http://keycloak:8080/auth/realms/gamenight"


@pytest.fixture(scope="module")
def keypair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return priv, priv.public_key()


class StubJwksClient:
    def __init__(self, signing_key=None, exc=None):
        self.signing_key = signing_key
        self.exc = exc
        self.requested_tokens = []

    def get_signing_key_from_jwt(self, token):
        self.requested_tokens.append(token)
        if self.exc is not None:
            raise self.exc
        return self.signing_key


def _make_token(priv, iss):
    return pyjwt.encode(
        {"iss": iss, "sub": "u1", "preferred_username": "u1"},
        priv,
        algorithm="RS256",
    )


async def test_missing_token_rejected():
    with pytest.raises(HTTPException) as ei:
        await auth.get_current_user(authorization=None)
    assert ei.value.status_code == 401


async def test_non_bearer_scheme_rejected():
    with pytest.raises(HTTPException) as ei:
        await auth.get_current_user(authorization="Basic abc")
    assert ei.value.status_code == 401


async def test_unconfigured_auth_returns_503(monkeypatch):
    monkeypatch.setattr(auth, "_jwks_client", None)
    with pytest.raises(HTTPException) as ei:
        await auth.get_current_user(authorization="Bearer x")
    assert ei.value.status_code == 503


async def test_valid_token_accepted(keypair, monkeypatch):
    priv, pub = keypair
    stub = StubJwksClient(signing_key=pub)
    monkeypatch.setattr(auth, "_jwks_client", stub)
    payload = await auth.get_current_user(authorization=f"Bearer {_make_token(priv, DEFAULT_ISS)}")
    assert payload["sub"] == "u1"
    assert len(stub.requested_tokens) == 1


async def test_bad_signature_rejected(keypair, monkeypatch):
    priv, _ = keypair
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    stub = StubJwksClient(signing_key=other.public_key())
    monkeypatch.setattr(auth, "_jwks_client", stub)
    with pytest.raises(HTTPException) as ei:
        await auth.get_current_user(authorization=f"Bearer {_make_token(priv, DEFAULT_ISS)}")
    assert ei.value.status_code == 401


async def test_wrong_issuer_rejected(keypair, monkeypatch):
    priv, pub = keypair
    stub = StubJwksClient(signing_key=pub)
    monkeypatch.setattr(auth, "_jwks_client", stub)
    with pytest.raises(HTTPException) as ei:
        await auth.get_current_user(
            authorization=f"Bearer {_make_token(priv, 'http://evil/realms/gamenight')}"
        )
    assert ei.value.status_code == 401
    assert "issuer" in ei.value.detail.lower()


async def test_issuer_override_honored(keypair, monkeypatch):
    priv, pub = keypair
    stub = StubJwksClient(signing_key=pub)
    monkeypatch.setattr(auth, "_jwks_client", stub)
    host_side_iss = "http://localhost:9090/realms/gamenight"
    monkeypatch.setattr(auth.settings, "keycloak_issuer", host_side_iss)
    payload = await auth.get_current_user(
        authorization=f"Bearer {_make_token(priv, host_side_iss)}"
    )
    assert payload["iss"] == host_side_iss


async def test_verification_error_returns_503(monkeypatch):
    stub = StubJwksClient(exc=RuntimeError("keycloak unreachable"))
    monkeypatch.setattr(auth, "_jwks_client", stub)
    with pytest.raises(HTTPException) as ei:
        await auth.get_current_user(authorization="Bearer garbage.token.here")
    assert ei.value.status_code == 503


async def test_host_role_required():
    with pytest.raises(HTTPException) as ei:
        await auth.get_host_user({"realm_access": {"roles": ["member"]}})
    assert ei.value.status_code == 403

    host = {"realm_access": {"roles": ["member", "host"]}}
    assert await auth.get_host_user(host) is host
