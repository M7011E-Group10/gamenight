import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import APIRouter, FastAPI, HTTPException
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.routers import nights

_SERVICE_ROOT = Path(__file__).resolve().parent.parent


def _run_migrations() -> None:
    config = Config(str(_SERVICE_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    config.attributes["configure_logging"] = False
    command.upgrade(config, "head")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.run_migrations:
        await asyncio.to_thread(_run_migrations)
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(title=settings.service_name, lifespan=lifespan)
router = APIRouter(prefix=settings.api_prefix)


@app.get("/healthz")
@router.get("/healthz")
async def healthz():
    try:
        async with engine.connect() as connection:
            table_exists = await connection.scalar(
                text(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = :schema_name AND table_name = 'game_nights'"
                    ")"
                ),
                {"schema_name": settings.db_schema},
            )
        if not table_exists:
            raise HTTPException(status_code=503, detail="game_nights table is unavailable")
        async with engine.connect() as connection:
            await connection.execute(
                text(f'SELECT 1 FROM "{settings.db_schema}".game_nights LIMIT 1')
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database is unavailable") from exc
    return {"status": "ok", "service": settings.service_name}


@router.get("/info")
async def root():
    return {
        "service": settings.service_name,
        "prefix": settings.api_prefix,
        "schema": settings.db_schema,
    }


app.include_router(router)
app.include_router(nights.router, prefix=settings.api_prefix)
