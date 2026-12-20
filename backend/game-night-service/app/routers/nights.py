import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.events import publish_live_event
from app.models import GameNight
from app.schemas import GameNightCreate, GameNightRead

# Every /api/nights route requires a valid gamenight-realm Bearer token.
router = APIRouter(dependencies=[Depends(get_current_user)])


@router.post(
    "",
    response_model=GameNightRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_game_night(
    payload: GameNightCreate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    values = payload.model_dump()
    values["host"] = user.get("preferred_username") or user.get("sub")
    game_night = GameNight(**values)
    db.add(game_night)
    await db.commit()
    await db.refresh(game_night)
    # Tell the other services a night was created (best-effort publish) using
    # the shared LiveEvent envelope consumed by live-update-service.
    data = GameNightRead.model_validate(game_night).model_dump(mode="json")
    await publish_live_event("game.night.created", game_night.id, data)
    return game_night


@router.get("", response_model=list[GameNightRead])
async def list_game_nights(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(GameNight).order_by(GameNight.date.desc()))
    return result.scalars().all()


@router.get("/{night_id}", response_model=GameNightRead)
async def get_game_night(night_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(GameNight).where(GameNight.id == night_id))
    game_night = result.scalar_one_or_none()
    if game_night is None:
        raise HTTPException(status_code=404, detail="Game night not found")
    return game_night
