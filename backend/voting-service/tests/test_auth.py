"""Unit tests for Keycloak JWT verification.

Tokens are real RS256 JWTs signed with freshly generated RSA keys, so
signature/issuer/audience validation exercises the genuine PyJWT code paths.
The JWKS endpoint is served by a real local HTTP server on 127.0.0.1 — with
both signing (use=sig) and encryption (use=enc) keys, exactly as Keycloak
publishes them — so the fetch path runs over a real socket instead of a
stubbed client.
"""

import asyncio
import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from cryptography.hazmat.primitives.asymmetric import rsa

import jwt as pyjwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

import app.auth as auth

CERTS_PATH = "/realms/gamenight/protocol/openid-connect/certs"


def _b64url_int(value: int) -> str:
    length = (value.bit_length() + 7) // 8
    return base64.urlsafe_b64encode(value.to_bytes(length, "big")).rstrip(b"=").decode()


def _rsa_jwk(pub, kid, use="sig"):
    numbers = pub.public_numbers()
    return {
        "kty": "RSA",
        "use": use,
        "kid": kid,
        "n": _b64url_int(numbers.n),
        "e": _b64url_int(numbers.e),
    }


def _make_handler(jwks):
    state = {"hits": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != CERTS_PATH:
                self.send_response(404)
                self.end_headers()
                return
            state["hits"] += 1
            body = json.dumps(jwks).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler, state


@pytest.fixture(scope="module")
def keypair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return priv, priv.public_key()


@pytest.fixture(scope="module")
def jwks_server(keypair):
    """Real local JWKS endpoint with a sig key (test-sig) and an enc key (test-enc)."""
    _, pub = keypair
    handler, state = _make_handler(
        {"keys": [_rsa_jwk(pub, "test-sig"), _rsa_jwk(pub, "test-enc", use="enc")]}
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_address[1]}", hits=state)
    server.shutdown()
    thread.join(timeout=5)


@pytest.fixture(autouse=True)
def _reset_auth_state():
    # Module-level cache + lock: fresh per test because pytest-asyncio runs
    # each test on its own event loop (asyncio primitives are loop-bound).
    auth._cached_keys = {}
    auth._cache_expires_at = 0.0
    auth._cache_lock = asyncio.Lock()
    yield


def _creds(token):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _make_token(priv, iss, sub="u1", roles=None, aud=None, kid="test-sig"):
    claims = {"iss": iss, "sub": sub, "preferred_username": sub}
    if roles is not None:
        claims["realm_access"] = {"roles": roles}
    if aud is not None:
        claims["aud"] = aud
    return pyjwt.encode(claims, priv, algorithm="RS256", headers={"kid": kid})


def _issuer_of(server_url):
    return f"{server_url}/realms/gamenight"


async def test_valid_token_accepted(keypair, jwks_server, monkeypatch):
    priv, _ = keypair
    monkeypatch.setattr(auth.settings, "keycloak_url", jwks_server.url)
    payload = await auth.require_user(
        credentials=_creds(_make_token(priv, _issuer_of(jwks_server.url), roles=["host"]))
    )
    assert payload["sub"] == "u1"
    assert payload["realm_access"]["roles"] == ["host"]


async def test_encryption_key_skipped_from_cache(keypair, jwks_server, monkeypatch):
    priv, _ = keypair
    monkeypatch.setattr(auth.settings, "keycloak_url", jwks_server.url)
    await auth.require_user(credentials=_creds(_make_token(priv, _issuer_of(jwks_server.url))))
    # Only the signing key is usable; the RSA-OAEP enc key must be skipped.
    assert set(auth._cached_keys) == {"test-sig"}


async def test_jwks_fetched_once_within_ttl_then_again_after_expiry(
    keypair, jwks_server, monkeypatch
):
    priv, _ = keypair
    monkeypatch.setattr(auth.settings, "keycloak_url", jwks_server.url)
    jwks_server.hits["hits"] = 0  # module-scoped server is shared across tests
    token = _make_token(priv, _issuer_of(jwks_server.url))
    await auth.require_user(credentials=_creds(token))
    await auth.require_user(credentials=_creds(token))
    assert jwks_server.hits["hits"] == 1  # served from cache within the TTL

    auth._cache_expires_at = time.monotonic() - 1  # force expiry
    await auth.require_user(credentials=_creds(token))
    assert jwks_server.hits["hits"] == 2


async def test_missing_token_rejected():
    # HTTPBearer(auto_error=True) rejects absent/non-Bearer credentials itself,
    # before require_user ever receives them — so exercise that real boundary.
    request = SimpleNamespace(headers={})
    with pytest.raises(HTTPException) as ei:
        await auth._bearer_scheme(request)
    assert ei.value.status_code == 403
    assert "Not authenticated" in str(ei.value.detail)


async def test_malformed_token_rejected():
    with pytest.raises(HTTPException) as ei:
        await auth.require_user(credentials=_creds("garbage.token.here"))
    assert ei.value.status_code == 401


async def test_bad_signature_rejected(keypair, jwks_server, monkeypatch):
    _, pub = keypair
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(auth.settings, "keycloak_url", jwks_server.url)
    with pytest.raises(HTTPException) as ei:
        await auth.require_user(credentials=_creds(_make_token(other, _issuer_of(jwks_server.url))))
    assert ei.value.status_code == 401


async def test_wrong_issuer_rejected(keypair, jwks_server, monkeypatch):
    priv, _ = keypair
    monkeypatch.setattr(auth.settings, "keycloak_url", jwks_server.url)
    evil_iss = f"{jwks_server.url}/realms/some-other-realm"
    with pytest.raises(HTTPException) as ei:
        await auth.require_user(credentials=_creds(_make_token(priv, evil_iss)))
    assert ei.value.status_code == 401


async def test_unknown_kid_rejected(keypair, jwks_server, monkeypatch):
    priv, _ = keypair
    monkeypatch.setattr(auth.settings, "keycloak_url", jwks_server.url)
    with pytest.raises(HTTPException) as ei:
        await auth.require_user(
            credentials=_creds(_make_token(priv, _issuer_of(jwks_server.url), kid="not-published"))
        )
    assert ei.value.status_code == 401


async def test_unreachable_idp_returns_503(keypair, monkeypatch):
    priv, _ = keypair
    # Well-formed token so header decoding succeeds and the JWKS fetch is
    # actually attempted; port 9 (discard) refuses connections immediately.
    monkeypatch.setattr(auth.settings, "keycloak_url", "http://127.0.0.1:9")
    token = _make_token(priv, "http://unreachable/realms/gamenight")
    with pytest.raises(HTTPException) as ei:
        await auth.require_user(credentials=_creds(token))
    assert ei.value.status_code == 503
    assert "Identity provider is unavailable" in ei.value.detail


async def test_audience_override_honored(keypair, jwks_server, monkeypatch):
    priv, _ = keypair
    monkeypatch.setattr(auth.settings, "keycloak_url", jwks_server.url)
    monkeypatch.setattr(auth.settings, "keycloak_audience", "gamenight-api")
    iss = _issuer_of(jwks_server.url)

    payload = await auth.require_user(
        credentials=_creds(_make_token(priv, iss, aud="gamenight-api"))
    )
    assert payload["aud"] == "gamenight-api"

    with pytest.raises(HTTPException) as ei:
        await auth.require_user(credentials=_creds(_make_token(priv, iss, aud="some-other-api")))
    assert ei.value.status_code == 401


async def test_require_member_rejects_without_role():
    with pytest.raises(HTTPException) as ei:
        await auth.require_member(claims={"sub": "u1"})
    assert ei.value.status_code == 403

    with pytest.raises(HTTPException) as ei:
        await auth.require_member(claims={"sub": "u1", "realm_access": {"roles": ["guest"]}})
    assert ei.value.status_code == 403


@pytest.mark.parametrize("role", ["host", "member"])
async def test_require_member_accepts_allowed_roles(role):
    claims = {"sub": "u1", "realm_access": {"roles": [role]}}
    assert await auth.require_member(claims=claims) is claims
