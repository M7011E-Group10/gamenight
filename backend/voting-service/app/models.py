import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

class Vote(Base):
    __tablename__ = "votes"
    __table_args__ = (
        UniqueConstraint("night_id", "voter_id", name="uq_votes_night_voter"),
        Index("ix_votes_night_nomination", "night_id", "nomination_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    night_id: Mapped[str] = mapped_column(String(100))
    nomination_id: Mapped[uuid.UUID]
    voter_id: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=func.now()
    )

class AvailableGame(Base):
    """Local read model of nominations, kept in sync from nomination-service's
    game.nominated / nomination.withdrawn events. Lets cast_vote validate a
    nomination without calling nomination-service."""

    __tablename__ = "available_games"
    __table_args__ = (Index("ix_available_games_night", "night_id"),)

    nomination_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    night_id: Mapped[str] = mapped_column(String(100))
    steam_app_id: Mapped[int | None]
    game_name: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
