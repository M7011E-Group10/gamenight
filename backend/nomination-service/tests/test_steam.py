"""Unit tests for the Steam store client.

The real httpx.AsyncClient runs over a real socket against the local fake
Steam server from conftest — so response interpretation (filtering, type
checks, failure mapping) is exercised exactly as in production, without any
dependence on the live Steam API.
"""
import pytest

from app import steam
from app.schemas import GameOut


@pytest.fixture(autouse=True)
def _point_at_local_steam(steam_server, monkeypatch):
    monkeypatch.setattr(steam.settings, "steam_store_url", steam_server.url)
    yield


def _search_items(*items):
    return {"items": list(items)}


async def test_search_happy_path(steam_server):
    steam_server.state["responses"]["/api/storesearch/"] = (
        200,
        _search_items(
            {"type": "app", "id": 271590, "name": "Elden Ring", "tiny_image": "img/elden.jpg"},
            {"type": "app", "id": 1245620, "name": "Baldur's Gate 3", "tiny_image": "img/bg3.jpg"},
        ),
    )
    games = await steam.search_games("elden ring", 10)
    assert games == [
        GameOut(steam_app_id=271590, name="Elden Ring", image_url="img/elden.jpg"),
        GameOut(steam_app_id=1245620, name="Baldur's Gate 3", image_url="img/bg3.jpg"),
    ]


async def test_search_sends_country_language_and_term(steam_server):
    steam_server.state["responses"]["/api/storesearch/"] = (200, _search_items())
    await steam.search_games("cyberpunk", 10)
    path, query = steam_server.state["requests"][0]
    assert path == "/api/storesearch/"
    assert query == {"cc": ["SE"], "l": ["english"], "term": ["cyberpunk"]}


async def test_search_filters_non_apps_and_malformed_items(steam_server):
    steam_server.state["responses"]["/api/storesearch/"] = (
        200,
        _search_items(
            {"type": "app", "id": 570, "name": "Counter-Strike 2", "tiny_image": "ok.jpg"},
            {"type": "dlc", "id": 111, "name": "Some DLC"},          # not an app
            {"type": "app", "id": "not-an-int", "name": "Bad id"},    # id must be int
            {"type": "app", "id": 222},                               # missing name
            {"type": "app", "id": 333, "name": 444},                  # name not str
            "just-a-string",                                          # item not a dict
            {"type": "app", "id": 777, "name": "No image key"},       # tiny_image absent
            {"type": "app", "id": 888, "name": "Bad image", "tiny_image": 9},
        ),
    )
    games = await steam.search_games("filter me", 25)
    assert [g.steam_app_id for g in games] == [570, 777, 888]
    assert games[0].image_url == "ok.jpg"
    assert games[1].image_url is None
    assert games[2].image_url is None


async def test_search_truncates_to_limit(steam_server):
    items = [
        {"type": "app", "id": i, "name": f"Game {i}", "tiny_image": f"img/{i}.jpg"}
        for i in range(1, 6)
    ]
    steam_server.state["responses"]["/api/storesearch/"] = (200, _search_items(*items))
    games = await steam.search_games("limit", 3)
    assert [g.steam_app_id for g in games] == [1, 2, 3]


async def test_search_missing_items_key_returns_empty(steam_server):
    steam_server.state["responses"]["/api/storesearch/"] = (200, {"total": 0})
    assert await steam.search_games("nothing", 10) == []


async def test_get_game_known_game(steam_server):
    steam_server.state["responses"]["/api/appdetails"] = (
        200,
        {
            "271590": {
                "success": True,
                "data": {
                    "type": "game",
                    "name": "Elden Ring",
                    "header_image": "img/header_elden.jpg",
                },
            }
        },
    )
    game = await steam.get_game(271590)
    assert game == GameOut(
        steam_app_id=271590, name="Elden Ring", image_url="img/header_elden.jpg"
    )
    path, query = steam_server.state["requests"][0]
    assert path == "/api/appdetails"
    assert query == {"cc": ["SE"], "l": ["english"], "appids": ["271590"]}


async def test_get_game_unknown_app_returns_none(steam_server):
    # Steam answers success=false for app ids it does not know.
    steam_server.state["responses"]["/api/appdetails"] = (
        200,
        {"999999999": {"success": False, "error": "The specified application is unavailable."}},
    )
    assert await steam.get_game(999999999) is None


async def test_get_game_payload_missing_entry_returns_none(steam_server):
    steam_server.state["responses"]["/api/appdetails"] = (200, {})
    assert await steam.get_game(12345) is None


async def test_get_game_non_game_type_returns_none(steam_server):
    for data_type in ("dlc", "sub", "demo"):
        steam_server.state["responses"]["/api/appdetails"] = (
            200,
            {"555": {"success": True, "data": {"type": data_type, "name": "Not a game"}}},
        )
        assert await steam.get_game(555) is None


async def test_get_game_missing_name_returns_none(steam_server):
    steam_server.state["responses"]["/api/appdetails"] = (
        200,
        {"666": {"success": True, "data": {"type": "game"}}},
    )
    assert await steam.get_game(666) is None


async def test_get_game_image_optional(steam_server):
    steam_server.state["responses"]["/api/appdetails"] = (
        200,
        {"777": {"success": True, "data": {"type": "game", "name": "Headerless"}}},
    )
    game = await steam.get_game(777)
    assert game.name == "Headerless"
    assert game.image_url is None


async def test_http_500_raises_catalog_unavailable(steam_server):
    steam_server.state["responses"]["/api/storesearch/"] = (500, {"error": "boom"})
    with pytest.raises(steam.GameCatalogUnavailable):
        await steam.search_games("down", 10)

    steam_server.state["responses"]["/api/appdetails"] = (500, {"error": "boom"})
    with pytest.raises(steam.GameCatalogUnavailable):
        await steam.get_game(1)


async def test_connection_refused_raises_catalog_unavailable(monkeypatch):
    # Port 9 (discard) refuses connections immediately — no live Steam needed.
    monkeypatch.setattr(steam.settings, "steam_store_url", "http://127.0.0.1:9")
    with pytest.raises(steam.GameCatalogUnavailable):
        await steam.search_games("refused", 10)
    with pytest.raises(steam.GameCatalogUnavailable):
        await steam.get_game(1)


async def test_bad_json_raises_catalog_unavailable(steam_server):
    steam_server.state["responses"]["/api/storesearch/"] = (200, b"this is not json{")
    with pytest.raises(steam.GameCatalogUnavailable):
        await steam.search_games("garbled", 10)