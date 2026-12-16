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
from app.events import NominationConsumer, RabbitEventPublisher
from app.routers.votes import router as votes_router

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
        publisher = RabbitEventPublisher()
        consumer = NominationConsumer()
    except Exception:
        logger.exception("Startup failed")
        raise
    try:
        # Startup failures here still fall through to the cleanup below.
        try:
            await publisher.start()
            app.state.event_publisher = publisher
            # After migrations: the consumer writes to available_games.
            await consumer.start()
            app.state.nomination_consumer = consumer
        except Exception:
            logger.exception("Startup failed")
            raise
        yield
    finally:
        await consumer.stop()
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
    consumer: NominationConsumer = request.app.state.nomination_consumer
    if not consumer.is_connected:
        raise HTTPException(status_code=503, detail="RabbitMQ consumer is not connected")
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database is unavailable") from exc
    return {"status": "ok", "service": settings.service_name}


app.include_router(router)
app.include_router(votes_router, prefix=settings.api_prefix)
