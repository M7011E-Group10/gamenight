import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

class Nomination(Base):
    __tablename__ = "nominations"
    __table_args__ = (
        # A game can only be nominated once per game night.
        UniqueConstraint("night_id", "steam_app_id", name="uq_nominations_night_game"),
        Index("ix_nominations_night_id", "night_id"),
        Index("ix_nominations_nominated_by", "nominated_by"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    night_id: Mapped[str] = mapped_column(String(100))
    steam_app_id: Mapped[int] = mapped_column(Integer)
    game_name: Mapped[str] = mapped_column(String(300))
    image_url: Mapped[str | None] = mapped_column(String(500))
    nominated_by: Mapped[str] = mapped_column(String(100))
    nominated_by_name: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
