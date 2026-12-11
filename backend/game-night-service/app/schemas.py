from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class GameNightCreate(BaseModel):
    title: str
    date: datetime
    location: str | None = None
    host: str | None = None
    description: str | None = None


class GameNightRead(GameNightCreate):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
