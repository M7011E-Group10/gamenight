import asyncio
import time
from typing import Any

import httpx
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWK

from app.config import settings

_bearer_scheme = HTTPBearer(auto_error=True)
_cache_lock = asyncio.Lock()
_cached_keys: dict[str, PyJWK] = {}
_cache_expires_at = 0.0
_CACHE_SECONDS = 300


def _realm_url() -> str:
    return f"{settings.keycloak_url.rstrip('/')}/realms/{settings.keycloak_realm}"


def _parse_signing_keys(key_data_list: list[Any]) -> dict[str, PyJWK]:
    # Keycloak publishes both signing (use=sig) and encryption (use=enc,
    # e.g. RSA-OAEP) keys on the certs endpoint; PyJWT can only construct
    # the signing ones, so skip everything else instead of failing the fetch.
    keys: dict[str, PyJWK] = {}
    for item in key_data_list:
        if not isinstance(item, dict) or not isinstance(item.get("kid"), str):
            continue
        if item.get("use", "sig") != "sig":
            continue
        try:
            keys[item["kid"]] = PyJWK.from_dict(item)
        except jwt.PyJWKError:
            continue
    return keys


async def _get_signing_key(token: str) -> PyJWK:
    global _cache_expires_at, _cached_keys

    header = jwt.get_unverified_header(token)
    key_id = header.get("kid")
    if not isinstance(key_id, str):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid access token")

    async with _cache_lock:
        if _cache_expires_at <= time.monotonic() or key_id not in _cached_keys:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.get(
                        f"{_realm_url()}/protocol/openid-connect/certs"
                    )
                    response.raise_for_status()
                    jwks = response.json()
                if not isinstance(jwks, dict):
                    raise ValueError("JWKS response must be an object")
                key_data_list = jwks.get("keys", [])
                if not isinstance(key_data_list, list):
                    raise ValueError("JWKS keys must be a list")
                keys = _parse_signing_keys(key_data_list)
            except (httpx.HTTPError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Identity provider is unavailable",
                ) from exc

            _cached_keys = keys
            _cache_expires_at = time.monotonic() + _CACHE_SECONDS

    signing_key = _cached_keys.get(key_id)
    if signing_key is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid access token")
    return signing_key


async def require_user(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer_scheme),
) -> dict[str, Any]:
    token = credentials.credentials
    try:
        signing_key = await _get_signing_key(token)
        issuer = settings.keycloak_issuer or _realm_url()
        audience = settings.keycloak_audience or None
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=audience,
            options={"verify_aud": audience is not None},
        )
    except HTTPException:
        raise
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def _realm_roles(claims: dict[str, Any]) -> set[str]:
    realm_access = claims.get("realm_access")
    roles = realm_access.get("roles") if isinstance(realm_access, dict) else None
    if not isinstance(roles, list):
        return set()
    return {role for role in roles if isinstance(role, str)}


async def require_member(
    claims: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    if not _realm_roles(claims) & settings.allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing required role",
        )
    return claims