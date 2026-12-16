import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, HTTPException, Request

from app.config import settings
from app.events import EventHub, RabbitEventConsumer
from app.routers.live import router as live_router

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        hub = EventHub()
        consumer = RabbitEventConsumer(hub)
        await consumer.start()
        app.state.event_hub = hub
        app.state.rabbit_consumer = consumer
    except Exception:
        logger.exception("Startup failed")
        raise
    try:
        yield
    finally:
        hub.close()
        await consumer.stop()


app = FastAPI(title=settings.service_name, lifespan=lifespan)
router = APIRouter(prefix=settings.api_prefix)


@app.get("/healthz")
@router.get("/healthz")
async def healthz(request: Request) -> dict[str, str | int]:
    consumer: RabbitEventConsumer = request.app.state.rabbit_consumer
    if not consumer.is_connected:
        raise HTTPException(status_code=503, detail="RabbitMQ consumer is not connected")
    hub: EventHub = request.app.state.event_hub
    return {
        "status": "ok",
        "service": settings.service_name,
        "subscribers": hub.subscriber_count,
        "dropped_events": hub.dropped_events,
    }


@router.get("")
async def root() -> dict[str, str]:
    return {
        "service": settings.service_name,
        "prefix": settings.api_prefix,
    }


app.include_router(router)
app.include_router(live_router, prefix=settings.api_prefix)
