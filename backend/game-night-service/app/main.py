from fastapi import APIRouter, FastAPI
from app.config import settings
from app.routers import nights

app = FastAPI(title=settings.service_name)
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
