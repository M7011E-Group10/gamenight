import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from app.auth import require_member
from app.events import StreamLimitExceeded
from app.schemas import LiveEvent

router = APIRouter()

def format_sse(event: LiveEvent) -> str:
    lines = [f"event: {event.event_type}"]
    if event.event_id is not None:
        lines.append(f"id: {event.event_id}")
    lines.append(f"data: {json.dumps(event.model_dump(mode='json'), separators=(',', ':'))}")
    return "\n".join(lines) + "\n\n"

@router.get(
    "/stream",
    response_class=StreamingResponse,
    summary="Stream live events for one game night (Server-Sent Events)",
    description=(
        "Streams `text/event-stream`. The SSE event name is the event's `event_type` "
        "(`phase.changed`, `game.nominated`, `vote.cast`, `result.decided`) and `data` "
        "is the JSON-encoded event. Send `Last-Event-ID` to replay recent missed events."
    ),
    responses={
        200: {"description": "Event stream", "content": {"text/event-stream": {}}},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Token lacks a required role (host or member)"},
        422: {"description": "Missing or invalid night_id"},
        429: {"description": "Too many open streams"},
        503: {"description": "Identity provider unavailable"},
    },
)
async def stream_events(
    request: Request,
    night_id: str = Query(min_length=1, max_length=100),
    last_event_id: str | None = Header(default=None, max_length=200),
    claims: dict[str, Any] = Depends(require_member),
) -> StreamingResponse:
    hub = request.app.state.event_hub
    user_id = claims.get("sub")
    try:
        subscription = hub.open(
            night_id,
            user_id if isinstance(user_id, str) else None,
            last_event_id,
        )
    except StreamLimitExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
        ) from exc

    async def event_stream() -> AsyncIterator[str]:
        try:
            yield ": connected\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(subscription.queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        return
                    yield ": keep-alive\n\n"
                    continue
                if event is None:
                    return
                yield format_sse(event)
        finally:
            subscription.close()

    # close() is idempotent; the background task covers streams that never start iterating.
    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        background=BackgroundTask(subscription.close),
    )