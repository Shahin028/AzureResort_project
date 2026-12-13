"""Async PostgreSQL engine, session factory, and schema initialization (local or Supabase)."""

import logging
from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

logger = logging.getLogger("hotel.bff.postgres")


def _normalize_db_url(raw_url: str) -> tuple[str, dict]:
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    connect_args: dict = {}
    if "supabase" in url.lower():
        connect_args["ssl"] = "require"
        # Required for Supabase PgBouncer transaction/session pooler compatibility with asyncpg
        connect_args["statement_cache_size"] = 0
    return url, connect_args


_db_url, _connect_args = _normalize_db_url(settings.DATABASE_URL)
engine = create_async_engine(
    _db_url,
    pool_pre_ping=False,
    pool_size=5,
    max_overflow=3,
    pool_recycle=300,
    echo=False,
    connect_args=_connect_args,
)
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    """Create tables if missing and configure REPLICA IDENTITY FULL on rooms when supported."""
    from app.db import models  # noqa: F401 - register ORM metadata

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.CDC_MODE == "debezium":
            try:
                await conn.execute(text("ALTER TABLE rooms REPLICA IDENTITY FULL;"))
            except Exception as exc:
                logger.debug("Skipping REPLICA IDENTITY FULL on rooms: %s", exc)
