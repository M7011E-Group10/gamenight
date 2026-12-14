import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import steam
from app.auth import _realm_roles, require_member
from app.config import settings
from app.database import get_session
from app.events import RabbitEventPublisher
from app.models import Nomination
from app.schemas import GameOut, NominationCreate, NominationOut

logger = logging.getLogger(__name__)
router = APIRouter()

GAME_NOMINATED = "game.nominated"
NOMINATION_WITHDRAWN = "nomination.withdrawn"


def _user_id(claims: dict[str, Any]) -> str:
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has no subject")
    return sub


def _user_name(claims: dict[str, Any]) -> str | None:
    for claim in ("preferred_username", "name"):
        value = claims.get(claim)
        if isinstance(value, str) and value:
            return value[:200]
    return None


def _event_data(nomination: Nomination) -> dict[str, Any]:
    return NominationOut.model_validate(nomination).model_dump(mode="json")


async def _publish(request: Request, event_type: str, nomination: Nomination) -> None:
    # The row is already committed; a lost event must not fail the request.
    # TODO: replace with a transactional outbox if delivery guarantees are needed.
    publisher: RabbitEventPublisher = request.app.state.event_publisher
    try:
        await publisher.publish(event_type, nomination.night_id, _event_data(nomination))
    except Exception:
        logger.exception("Failed to publish %s for nomination %s", event_type, nomination.id)


@router.get("", response_model=list[NominationOut], summary="List nominations for a game night")
async def list_nominations(
    night_id: str = Query(min_length=1, max_length=100),
    session: AsyncSession = Depends(get_session),
    _claims: dict[str, Any] = Depends(require_member),
) -> list[Nomination]:
    result = await session.scalars(
        select(Nomination)
        .where(Nomination.night_id == night_id)
        .order_by(Nomination.created_at, Nomination.id)
    )
    return list(result)


@router.post(
    "",
    response_model=NominationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Nominate a Steam game for a game night",
    responses={
        404: {"description": "Steam app does not exist or is not a game"},
        409: {"description": "Game already nominated, or user reached the nomination limit"},
        502: {"description": "Steam store unavailable"},
    },
)
async def create_nomination(
    body: NominationCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    claims: dict[str, Any] = Depends(require_member),
) -> Nomination:
    user_id = _user_id(claims)

    user_count = await session.scalar(
        select(func.count())
        .select_from(Nomination)
        .where(Nomination.night_id == body.night_id, Nomination.nominated_by == user_id)
    )
    if (user_count or 0) >= settings.max_nominations_per_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You can nominate at most {settings.max_nominations_per_user} games per night",
        )

    # Resolve the game server-side so clients cannot inject arbitrary names/images.
    try:
        game = await steam.get_game(body.steam_app_id)
    except steam.GameCatalogUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    if game is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown Steam game")

    nomination = Nomination(
        night_id=body.night_id,
        steam_app_id=game.steam_app_id,
        game_name=game.name[:300],
        image_url=game.image_url[:500] if game.image_url else None,
        nominated_by=user_id,
        nominated_by_name=_user_name(claims),
    )
    session.add(nomination)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This game is already nominated for this night",
        ) from exc
    await session.refresh(nomination)

    await _publish(request, GAME_NOMINATED, nomination)
    return nomination


@router.delete(
    "/{nomination_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Withdraw a nomination (own nominations, or any as host)",
    responses={403: {"description": "Not your nomination"}, 404: {"description": "Not found"}},
)
async def delete_nomination(
    nomination_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
    claims: dict[str, Any] = Depends(require_member),
) -> Response:
    nomination = await session.get(Nomination, nomination_id)
    if nomination is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nomination not found")
    is_host = settings.host_role in _realm_roles(claims)
    if nomination.nominated_by != _user_id(claims) and not is_host:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not your nomination")

    await session.delete(nomination)
    await session.commit()
    await _publish(request, NOMINATION_WITHDRAWN, nomination)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/games/search",
    response_model=list[GameOut],
    summary="Search the Steam store for games that can be nominated",
    responses={502: {"description": "Steam store unavailable"}},
)
async def search_games(
    q: str = Query(min_length=2, max_length=100),
    limit: int = Query(default=10, ge=1, le=25),
    _claims: dict[str, Any] = Depends(require_member),
) -> list[GameOut]:
    try:
        return await steam.search_games(q, limit)
    except steam.GameCatalogUnavailable as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
