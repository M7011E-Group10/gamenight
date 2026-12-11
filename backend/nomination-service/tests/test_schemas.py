from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas import GameOut, LiveEvent, NominationCreate, NominationOut


def test_create_requires_night_id_and_app_id():
    with pytest.raises(ValidationError):
        NominationCreate(night_id="n1")
    with pytest.raises(ValidationError):
        NominationCreate(steam_app_id=271590)


def test_create_rejects_invalid_app_id():
    with pytest.raises(ValidationError):
        NominationCreate(night_id="n1", steam_app_id=0)
    with pytest.raises(ValidationError):
        NominationCreate(night_id="n1", steam_app_id=-5)
    with pytest.raises(ValidationError):
        NominationCreate(night_id="n1", steam_app_id=2**31)


def test_create_rejects_extra_fields():
    # Clients cannot inject names/images — resolution happens server-side.
    with pytest.raises(ValidationError):
        NominationCreate(night_id="n1", steam_app_id=271590, game_name="Elden Ring")


def test_out_from_attributes():
    class NS:
        pass

    n = NS()
    n.id = uuid4()
    n.night_id = "n1"
    n.steam_app_id = 271590
    n.game_name = "Elden Ring"
    n.image_url = "https://cdn/elden.jpg"
    n.nominated_by = "u1"
    n.nominated_by_name = "alice"
    n.created_at = datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc)
    r = NominationOut.model_validate(n)
    assert r.id == n.id
    assert r.game_name == "Elden Ring"
    assert r.created_at == n.created_at


def test_out_requires_all_fields():
    with pytest.raises(ValidationError):
        NominationOut(
            night_id="n1",
            steam_app_id=271590,
            game_name="Elden Ring",
            nominated_by="u1",
            created_at=datetime.now(timezone.utc),
        )  # missing id


def test_game_out_image_defaults_none():
    g = GameOut(steam_app_id=570, name="Counter-Strike 2")
    assert g.image_url is None


def _event(**overrides):
    base = {
        "event_type": "game.nominated",
        "night_id": "n1",
        "occurred_at": datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc),
        "data": {"game_name": "Elden Ring"},
    }
    base.update(overrides)
    return LiveEvent(**base)


def test_live_event_envelope_shape():
    e = _event(event_id=str(uuid4()))
    body = e.model_dump_json()
    parsed = LiveEvent.model_validate_json(body)
    assert parsed.event_type == "game.nominated"
    assert parsed.night_id == "n1"
    assert parsed.data == {"game_name": "Elden Ring"}
    assert parsed.occurred_at is not None


def test_live_event_data_defaults_empty_dict():
    e = LiveEvent(event_type="nomination.withdrawn")
    assert e.data == {}
    assert e.event_id is None
    assert e.night_id is None
    assert e.occurred_at is None


def test_live_event_rejects_invalid_event_type():
    # Shared envelope contract with live-update-service: dotted identifier only.
    for bad in (".leading-dot", "has space", "emoji-🎮", ""):
        with pytest.raises(ValidationError):
            LiveEvent(event_type=bad)


def test_live_event_rejects_newline_in_event_id():
    with pytest.raises(ValidationError):
        LiveEvent(event_type="game.nominated", event_id="id\r\ninjected")
