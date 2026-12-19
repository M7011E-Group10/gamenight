"""Keycloak JWT verification via JWKS.

Validates Bearer tokens against the gamenight realm's JSON Web Key Set.
PyJWT fetches and caches the signing keys; per-token key lookup is in-memory.
"""

import logging

import jwt
from fastapi import Depends, Header, HTTPException
from jwt import PyJWKClient

from app.config import settings

logger = logging.getLogger(__name__)

# Sync client (urllib under the hood): it only hits the network once for the
# JWKS set, then serves keys from cache, so event-loop impact is negligible.
if settings.keycloak_url:
    _jwks_client = PyJWKClient(
        settings.keycloak_url.rstrip("/")
        + f"/realms/{settings.keycloak_realm}/protocol/openid-connect/certs",
        cache_jwk_set=True,
    )
else:
    _jwks_client = None


async def get_current_user(authorization: str | None = Header(default=None)) -> dict:
    """FastAPI dependency: require a valid gamenight-realm Bearer token."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if _jwks_client is None:
        raise HTTPException(status_code=503, detail="Auth not configured (KEYCLOAK_URL missing)")
    token = authorization.removeprefix("Bearer ").strip()
    try:
        signing_key = _jwks_client.get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            options={"verify_aud": False},
        )
    except jwt.InvalidTokenError as exc:
        logger.warning("rejected token: %s", exc)
        raise HTTPException(
            status_code=401,
            detail=f"Invalid token: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except Exception:
        logger.exception("could not verify token (Keycloak unreachable?)")
        raise HTTPException(status_code=503, detail="Could not verify token right now")

    # Prefer an explicit issuer override (host-side URL) when provided; the
    # JWKS fetch above still uses the internal KEYCLOAK_URL for signing keys.
    expected_iss = settings.keycloak_issuer or (
        settings.keycloak_url.rstrip("/") + f"/realms/{settings.keycloak_realm}"
    )
    if payload.get("iss") != expected_iss:
        raise HTTPException(
            status_code=401,
            detail="Wrong issuer",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload


async def get_host_user(user: dict = Depends(get_current_user)) -> dict:
    realm_access = user.get("realm_access")
    roles = realm_access.get("roles") if isinstance(realm_access, dict) else None
    if not isinstance(roles, list) or "host" not in roles:
        raise HTTPException(status_code=403, detail="Host role required")
    return user
