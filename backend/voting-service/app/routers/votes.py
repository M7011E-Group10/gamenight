import logging
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_member
from app.config import settings
from app.database import get_session
from app.events import RabbitEventPublisher
from app.models import Vote
from app.schemas import CandidateTally, VoteCast, VoteOut, VoteTally

logger = logging.getLogger(__name__)
router = APIRouter()

VOTE_CAST = "vote.cast"
VOTE_WITHDRAWN = "vote.withdrawn"

def _user_id(claims: dict[str, Any]) -> str:
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has no subject")
    return subject

async def _require_nomination(
    nomination_id: uuid.UUID, night_id: str, authorization: str | None
) -> None:
    if authorization is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authorization header",
        )
    try:
        async with httpx.AsyncClient(timeout=settings.nomination_timeout_seconds) as client:
            response = await client.get(
                f"{settings.nomination_service_url.rstrip('/')}/api/nominations",
                params={"night_id": night_id},
                headers={"Authorization": authorization},
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403):
            raise HTTPException(
                status_code=exc.response.status_code,
                detail="Nomination service rejected the access token",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Nomination service is unavailable",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Nomination service is unavailable",
        ) from exc

    try:
        nominations = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Nomination service returned an invalid response",
        ) from exc
    if not isinstance(nominations, list):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Nomination service returned an invalid response",
        )
    if not any(item.get("id") == str(nomination_id) for item in nominations if isinstance(item, dict)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Nomination not found for this game night",
        )

async def _tally(session: AsyncSession, night_id: str) -> VoteTally:
    rows = (
        await session.execute(
            select(Vote.nomination_id, func.count(Vote.id).label("vote_count"))
            .where(Vote.night_id == night_id)
            .group_by(Vote.nomination_id)
            .order_by(func.count(Vote.id).desc(), Vote.nomination_id)
        )
    ).all()
    candidates = [
        CandidateTally(nomination_id=nomination_id, vote_count=vote_count)
        for nomination_id, vote_count in rows
    ]
    return VoteTally(
        night_id=night_id,
        total_votes=sum(candidate.vote_count for candidate in candidates),
        candidates=candidates,
    )

def _count_for(tally: VoteTally, nomination_id: uuid.UUID) -> int:
    return next(
        (
            candidate.vote_count
            for candidate in tally.candidates
            if candidate.nomination_id == nomination_id
        ),
        0,
    )

async def _publish(
    request: Request, event_type: str, night_id: str, data: dict[str, Any]
) -> None:
    publisher: RabbitEventPublisher = request.app.state.event_publisher
    try:
        await publisher.publish(event_type, night_id, data)
    except Exception:
        logger.exception("Failed to publish %s for game night %s", event_type, night_id)

@router.get("", response_model=VoteTally, summary="Get anonymous vote totals for a game night")
async def get_tally(
    night_id: str = Query(min_length=1, max_length=100),
    session: AsyncSession = Depends(get_session),
    _claims: dict[str, Any] = Depends(require_member),
) -> VoteTally:
    return await _tally(session, night_id)

@router.get("/me", response_model=VoteOut, summary="Get the current user's vote")
async def get_my_vote(
    night_id: str = Query(min_length=1, max_length=100),
    session: AsyncSession = Depends(get_session),
    claims: dict[str, Any] = Depends(require_member),
) -> Vote:
    vote = await session.scalar(
        select(Vote).where(Vote.night_id == night_id, Vote.voter_id == _user_id(claims))
    )
    if vote is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vote not found")
    return vote

@router.post(
    "",
    response_model=VoteOut,
    summary="Cast or change the current user's vote",
    responses={
        404: {"description": "Nomination does not belong to the game night"},
        503: {"description": "Nomination service unavailable"},
    },
)
async def cast_vote(
    body: VoteCast,
    request: Request,
    session: AsyncSession = Depends(get_session),
    claims: dict[str, Any] = Depends(require_member),
) -> Vote:
    voter_id = _user_id(claims)
    await _require_nomination(
        body.nomination_id,
        body.night_id,
        request.headers.get("Authorization"),
    )

    previous = await session.scalar(
        select(Vote).where(Vote.night_id == body.night_id, Vote.voter_id == voter_id)
    )
    previous_nomination_id = previous.nomination_id if previous is not None else None

    vote_insert = (
        insert(Vote)
        .values(
            id=uuid.uuid4(),
            night_id=body.night_id,
            nomination_id=body.nomination_id,
            voter_id=voter_id,
        )
        .on_conflict_do_update(
            constraint="uq_votes_night_voter",
            set_={
                "nomination_id": body.nomination_id,
                "updated_at": func.now(),
            },
        )
        .returning(Vote.id)
    )
    vote_id = await session.scalar(vote_insert)
    await session.commit()
    if vote_id is None:
        raise RuntimeError("Database did not return a committed vote id")
    vote = await session.get(Vote, vote_id)
    if vote is None:
        raise RuntimeError("Committed vote could not be reloaded")
    await session.refresh(vote)

    tally = await _tally(session, body.night_id)
    await _publish(
        request,
        VOTE_CAST,
        body.night_id,
        {
            "nomination_id": str(body.nomination_id),
            "vote_count": _count_for(tally, body.nomination_id),
            "previous_nomination_id": (
                str(previous_nomination_id) if previous_nomination_id else None
            ),
            "previous_vote_count": (
                _count_for(tally, previous_nomination_id)
                if previous_nomination_id is not None
                else None
            ),
            "total_votes": tally.total_votes,
        },
    )
    return vote

@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Withdraw the current user's vote",
    responses={404: {"description": "No current vote"}},
)
async def withdraw_vote(
    request: Request,
    night_id: str = Query(min_length=1, max_length=100),
    session: AsyncSession = Depends(get_session),
    claims: dict[str, Any] = Depends(require_member),
) -> Response:
    vote = await session.scalar(
        select(Vote).where(Vote.night_id == night_id, Vote.voter_id == _user_id(claims))
    )
    if vote is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vote not found")
    nomination_id = vote.nomination_id
    await session.delete(vote)
    await session.commit()

    tally = await _tally(session, night_id)
    await _publish(
        request,
        VOTE_WITHDRAWN,
        night_id,
        {
            "nomination_id": str(nomination_id),
            "vote_count": _count_for(tally, nomination_id),
            "total_votes": tally.total_votes,
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)