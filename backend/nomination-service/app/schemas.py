import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class NominationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    night_id: str = Field(min_length=1, max_length=100)
    steam_app_id: int = Field(gt=0, lt=2**31)


class NominationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    night_id: str
    steam_app_id: int
    game_name: str
    image_url: str | None
    nominated_by: str
    nominated_by_name: str | None
    created_at: datetime


class GameOut(BaseModel):
    steam_app_id: int
    name: str
    image_url: str | None = None


class LiveEvent(BaseModel):
    """Event envelope shared with live-update-service (must stay compatible)."""

    model_config = ConfigDict(extra="forbid")

    event_id: str | None = Field(default=None, max_length=200, pattern=r"^[^\r\n]*$")
    event_type: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$",
    )
    night_id: str | None = None
    occurred_at: datetime | None = None
    data: dict[str, Any] = Field(default_factory=dict)
