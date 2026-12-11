from collections.abc import AsyncGenerator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import settings

if not settings.database_url:
    raise RuntimeError(
        "DATABASE_URL is not set. Export it (see .env.example) before starting "
        f"{settings.service_name}."
    )

engine = create_async_engine(settings.database_url, pool_pre_ping=True)

# All four services share one Postgres database; each lives in its own schema.
_schema = settings.db_schema or "public"


@event.listens_for(engine.sync_engine, "connect")
def _setup_schema(dbapi_conn, record):
    cur = dbapi_conn.cursor()
    cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{_schema}";')
    cur.execute(f'SET search_path TO "{_schema}", public;')
    cur.close()


async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session() as session:
        yield session
