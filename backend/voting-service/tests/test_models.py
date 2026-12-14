from sqlalchemy import UniqueConstraint

from app.config import settings
from app.database import Base
from app.models import AvailableGame, Vote


def test_tablename_and_registry():
    assert Vote.__tablename__ == "votes"
    assert f"{settings.db_schema}.votes" in Base.metadata.tables


def test_one_vote_per_user_per_night_constraint():
    # The upsert in cast_vote targets this constraint by name; renaming it or
    # changing its columns would silently break "change your vote".
    uniques = {
        c.name: sorted(col.name for col in c.columns)
        for c in Vote.__table__.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert uniques == {"uq_votes_night_voter": ["night_id", "voter_id"]}


def test_tally_index_covers_night_and_nomination():
    indexes = {ix.name: [col.name for col in ix.columns] for ix in Vote.__table__.indexes}
    assert indexes["ix_votes_night_nomination"] == ["night_id", "nomination_id"]


def test_required_columns_not_nullable():
    for name in ("night_id", "nomination_id", "voter_id", "created_at", "updated_at"):
        assert Vote.__table__.c[name].nullable is False, name


def test_instantiation_before_flush_has_no_defaults_applied():
    # Column defaults (uuid4 / now()) apply at flush time, not construction.
    v = Vote(night_id="n1", voter_id="u1")
    assert v.id is None
    assert v.created_at is None


def test_available_games_keyed_by_nomination_and_indexed_by_night():
    table = AvailableGame.__table__
    assert f"{settings.db_schema}.available_games" in Base.metadata.tables
    assert [c.name for c in table.primary_key.columns] == ["nomination_id"]
    indexes = {ix.name: [col.name for col in ix.columns] for ix in table.indexes}
    assert indexes == {"ix_available_games_night": ["night_id"]}
    assert table.c.night_id.nullable is False
