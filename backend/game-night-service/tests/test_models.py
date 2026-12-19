from app.models import Base, GameNight


def test_tablename_and_registry():
    assert GameNight.__tablename__ == "game_nights"
    assert f"{GameNight.__table__.schema}.game_nights" in Base.metadata.tables


def test_instantiation_before_flush_has_no_defaults_applied():
    # Column defaults (uuid4 / now()) apply at flush time, not construction.
    g = GameNight(title="t", date=None)  # type: ignore[arg-type]
    assert g.id is None
    assert g.created_at is None
