import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import APIRouter, FastAPI, HTTPException, Request
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.events import RabbitEventPublisher
from app.routers.nominations import router as nominations_router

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
            # Alembic's env.py runs its own event loop, so keep it off ours.
            await asyncio.to_thread(_run_migrations)
        publisher = RabbitEventPublisher()
        await publisher.start()
        app.state.event_publisher = publisher
    except Exception:
        logger.exception("Startup failed")
        raise
    try:
        yield
    finally:
        await publisher.stop()
        await engine.dispose()


app = FastAPI(title=settings.service_name, lifespan=lifespan)
router = APIRouter(prefix=settings.api_prefix)


@app.get("/healthz")
@router.get("/healthz")
async def healthz(request: Request) -> dict[str, str]:
    publisher: RabbitEventPublisher = request.app.state.event_publisher
    if not publisher.is_connected:
        raise HTTPException(status_code=503, detail="RabbitMQ publisher is not connected")
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database is unavailable") from exc
    return {"status": "ok", "service": settings.service_name}


app.include_router(router)
app.include_router(nominations_router, prefix=settings.api_prefix)
