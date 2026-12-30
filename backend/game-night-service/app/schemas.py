from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class GameNightCreate(BaseModel):
    # Limits match the column sizes in app/models.py: longer values would be
    # rejected by Postgres and surface as a 500 instead of a 422.
    title: str = Field(max_length=200)
    date: datetime
    location: str | None = Field(default=None, max_length=300)
    host: str | None = None
    description: str | None = None


class GameNightRead(GameNightCreate):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
