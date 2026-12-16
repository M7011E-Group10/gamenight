import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import APIRouter, FastAPI

from app.config import settings
from app.database import engine
from app.routers import nights

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
_SERVICE_ROOT = Path(__file__).resolve().parent.parent


def _run_migrations() -> None:
    config = Config(str(_SERVICE_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_SERVICE_ROOT / "alembic"))
    config.attributes["configure_logging"] = False
    command.upgrade(config, "head")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        if settings.run_migrations:
            await asyncio.to_thread(_run_migrations)
    except Exception:
        logger.exception("Startup failed")
        raise
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(title=settings.service_name, lifespan=lifespan)
router = APIRouter(prefix=settings.api_prefix)


@app.get("/healthz")
@router.get("/healthz")
async def healthz():
    return {"status": "ok", "service": settings.service_name}


@router.get("")
async def root():
    return {
        "service": settings.service_name,
        "prefix": settings.api_prefix,
        "schema": settings.db_schema,
    }


# Register the plain prefix router BEFORE nights.router so exact paths like
# /api/nights/healthz and /api/nights are not captured by /api/nights/{night_id}.
app.include_router(router)
app.include_router(nights.router, prefix=settings.api_prefix)
