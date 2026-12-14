import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class VoteCast(BaseModel):
    model_config = ConfigDict(extra="forbid")

    night_id: str = Field(min_length=1, max_length=100)
    nomination_id: uuid.UUID


class VoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    night_id: str
    nomination_id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class CandidateTally(BaseModel):
    nomination_id: uuid.UUID
    vote_count: int


class VoteTally(BaseModel):
    night_id: str
    total_votes: int
    candidates: list[CandidateTally]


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
