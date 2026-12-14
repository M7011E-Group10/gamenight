from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas import CandidateTally, LiveEvent, VoteCast, VoteOut, VoteTally


def test_cast_requires_night_id_and_nomination_id():
    with pytest.raises(ValidationError):
        VoteCast(night_id="n1")
    with pytest.raises(ValidationError):
        VoteCast(nomination_id=uuid4())


def test_cast_rejects_invalid_night_id_length():
    with pytest.raises(ValidationError):
        VoteCast(night_id="", nomination_id=uuid4())
    with pytest.raises(ValidationError):
        VoteCast(night_id="x" * 101, nomination_id=uuid4())
    assert VoteCast(night_id="x" * 100, nomination_id=uuid4()).night_id == "x" * 100


def test_cast_rejects_non_uuid_nomination_id():
    with pytest.raises(ValidationError):
        VoteCast(night_id="n1", nomination_id="not-a-uuid")


def test_cast_parses_uuid_string():
    nomination_id = uuid4()
    assert VoteCast(night_id="n1", nomination_id=str(nomination_id)).nomination_id == nomination_id


def test_cast_rejects_extra_fields():
    # Clients cannot choose whose vote it is — the voter comes from the token.
    with pytest.raises(ValidationError):
        VoteCast(night_id="n1", nomination_id=uuid4(), voter_id="someone-else")


def test_out_from_attributes_does_not_expose_voter():
    class NS:
        pass

    v = NS()
    v.id = uuid4()
    v.night_id = "n1"
    v.nomination_id = uuid4()
    v.voter_id = "u1"
    v.created_at = datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc)
    v.updated_at = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)
    out = VoteOut.model_validate(v)
    assert out.id == v.id
    assert out.nomination_id == v.nomination_id
    assert out.updated_at == v.updated_at
    assert "voter_id" not in out.model_dump()


def test_tally_shape():
    a, b = uuid4(), uuid4()
    tally = VoteTally(
        night_id="n1",
        total_votes=3,
        candidates=[
            CandidateTally(nomination_id=a, vote_count=2),
            CandidateTally(nomination_id=b, vote_count=1),
        ],
    )
    dumped = tally.model_dump(mode="json")
    assert dumped["total_votes"] == 3
    assert dumped["candidates"][0] == {"nomination_id": str(a), "vote_count": 2}


def _event(**overrides):
    base = {
        "event_type": "vote.cast",
        "night_id": "n1",
        "occurred_at": datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc),
        "data": {"nomination_id": str(uuid4()), "vote_count": 1, "total_votes": 1},
    }
    base.update(overrides)
    return LiveEvent(**base)


def test_live_event_envelope_round_trip():
    e = _event(event_id=str(uuid4()))
    parsed = LiveEvent.model_validate_json(e.model_dump_json())
    assert parsed == e


def test_live_event_data_defaults_empty_dict():
    e = LiveEvent(event_type="vote.withdrawn")
    assert e.data == {}
    assert e.event_id is None
    assert e.night_id is None
    assert e.occurred_at is None


def test_live_event_accepts_vote_event_types():
    for event_type in ("vote.cast", "vote.withdrawn"):
        assert LiveEvent(event_type=event_type).event_type == event_type


def test_live_event_rejects_invalid_event_type():
    # Shared envelope contract with live-update-service: dotted identifier only.
    for bad in (".leading-dot", "has space", "emoji-🎮", ""):
        with pytest.raises(ValidationError):
            LiveEvent(event_type=bad)


def test_live_event_rejects_newline_in_event_id():
    with pytest.raises(ValidationError):
        LiveEvent(event_type="vote.cast", event_id="id\r\ninjected")


def test_live_event_rejects_extra_fields():
    with pytest.raises(ValidationError):
        _event(unexpected="x")
