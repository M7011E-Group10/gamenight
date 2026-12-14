from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas import GameNightCreate, GameNightRead


def test_create_requires_title_and_date():
    with pytest.raises(ValidationError):
        GameNightCreate(title="no date")
    with pytest.raises(ValidationError):
        GameNightCreate(date=datetime.now(timezone.utc))


def test_create_optional_fields_default_none():
    p = GameNightCreate(title="t", date=datetime(2026, 12, 8, 18, 0))
    assert p.location is None
    assert p.host is None
    assert p.description is None


def test_read_from_attributes():
    class NS:
        pass

    n = NS()
    n.id = uuid4()
    n.title = "Friday night"
    n.date = datetime(2026, 12, 12, 18, 0)
    n.location = "Basement"
    n.host = "Alice"
    n.description = "Bring snacks"
    n.created_at = datetime(2026, 12, 8, 17, 0)
    r = GameNightRead.model_validate(n)
    assert r.id == n.id
    assert r.title == "Friday night"
    assert r.created_at == n.created_at


def test_read_requires_id_and_created_at():
    with pytest.raises(ValidationError):
        GameNightRead(title="t", date=datetime(2026, 12, 8, 18, 0))
