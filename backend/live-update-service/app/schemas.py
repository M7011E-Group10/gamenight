from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class LiveEvent(BaseModel):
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
