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

logger = logging.getLogger(__name__)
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
    publisher = RabbitEventPublisher()
    consumer = NominationConsumer()
    try:
        await publisher.start()
        app.state.event_publisher = publisher
        # After migrations: the consumer writes to available_games.
        await consumer.start()
        app.state.nomination_consumer = consumer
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
            missing_tables = await connection.scalars(
                text(
                    "SELECT expected.name "
                    "FROM (VALUES ('votes'), ('available_games')) AS expected(name) "
                    "WHERE to_regclass(:schema_name || '.' || expected.name) IS NULL"
                ),
                {"schema_name": settings.db_schema},
            )
            if list(missing_tables):
                raise HTTPException(status_code=503, detail="Voting tables are unavailable")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database is unavailable") from exc
    return {"status": "ok", "service": settings.service_name}


app.include_router(router)
app.include_router(votes_router, prefix=settings.api_prefix)
