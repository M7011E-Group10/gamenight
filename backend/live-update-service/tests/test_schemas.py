"""LiveEvent schema validation (real Pydantic)."""

import pytest
from pydantic import ValidationError

from app.schemas import LiveEvent


def test_minimal_event_ok():
    ev = LiveEvent(event_type="vote.cast")
    assert ev.event_id is None
    assert ev.night_id is None
    assert ev.occurred_at is None
    assert ev.data == {}


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        LiveEvent(event_type="vote.cast", surprise=1)


@pytest.mark.parametrize("bad", ["-leading", "_underscore", ".dot", " space"])
def test_event_type_first_char_must_be_alphanumeric(bad):
    with pytest.raises(ValidationError):
        LiveEvent(event_type=bad)


def test_event_type_allows_inner_chars():
    event = LiveEvent(event_type="a-b_c.d0")
    assert event.event_type == "a-b_c.d0"


def test_event_type_requires_nonempty():
    with pytest.raises(ValidationError):
        LiveEvent(event_type="")


def test_event_id_rejects_cr_lf():
    # SSE framing would break if an id carried line terminators.
    with pytest.raises(ValidationError):
        LiveEvent(event_type="vote.cast", event_id="a\rb")
    with pytest.raises(ValidationError):
        LiveEvent(event_type="vote.cast", event_id="a\nb")


def test_event_id_max_length_200():
    LiveEvent(event_type="vote.cast", event_id="x" * 200)
    with pytest.raises(ValidationError):
        LiveEvent(event_type="vote.cast", event_id="x" * 201)


def test_occurred_at_parses_datetime():
    ev = LiveEvent(event_type="vote.cast", occurred_at="2026-12-08T18:00:00Z")
    assert ev.occurred_at.hour == 18
