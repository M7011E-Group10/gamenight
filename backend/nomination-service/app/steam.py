"""Thin client for the public (key-less) Steam store API."""

from typing import Any

import httpx

from app.config import settings
from app.schemas import GameOut


class GameCatalogUnavailable(Exception):
    pass


def _params(**extra: Any) -> dict[str, Any]:
    return {"cc": settings.steam_country_code, "l": settings.steam_language, **extra}


async def _get_json(path: str, params: dict[str, Any]) -> Any:
    try:
        async with httpx.AsyncClient(timeout=settings.steam_timeout_seconds) as client:
            response = await client.get(f"{settings.steam_store_url}{path}", params=params)
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise GameCatalogUnavailable("Steam store is unavailable") from exc


async def search_games(query: str, limit: int) -> list[GameOut]:
    payload = await _get_json("/api/storesearch/", _params(term=query))
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    games: list[GameOut] = []
    for item in items:
        if not isinstance(item, dict) or item.get("type") != "app":
            continue
        app_id, name = item.get("id"), item.get("name")
        if not isinstance(app_id, int) or not isinstance(name, str):
            continue
        image = item.get("tiny_image")
        games.append(
            GameOut(
                steam_app_id=app_id, name=name, image_url=image if isinstance(image, str) else None
            )
        )
        if len(games) >= limit:
            break
    return games


async def get_game(app_id: int) -> GameOut | None:
    """Look up a single app. Returns None if Steam does not know it or it is not a game."""
    payload = await _get_json("/api/appdetails", _params(appids=app_id))
    entry = payload.get(str(app_id)) if isinstance(payload, dict) else None
    if not isinstance(entry, dict) or not entry.get("success"):
        return None
    data = entry.get("data")
    if not isinstance(data, dict) or data.get("type") != "game":
        return None
    name = data.get("name")
    if not isinstance(name, str):
        return None
    image = data.get("header_image")
    return GameOut(
        steam_app_id=app_id, name=name, image_url=image if isinstance(image, str) else None
    )
