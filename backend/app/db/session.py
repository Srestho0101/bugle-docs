"""Async SQLAlchemy engine and session management."""

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings


def create_engine_from_url(database_url: str) -> AsyncEngine:
    """Create an async SQLAlchemy engine tuned for Postgres/Supavisor or SQLite."""
    url = make_url(database_url)
    kwargs: dict[str, object] = {"pool_pre_ping": True}

    if url.drivername == "postgresql+asyncpg":
        # Strip libpq/Prisma-only query params (e.g. ?pgbouncer=true) that asyncpg rejects.
        connect_args: dict[str, object] = {"statement_cache_size": 0}
        if "sslmode" in url.query and "ssl" not in url.query:
            connect_args["ssl"] = url.query["sslmode"]
        url = url.difference_update_query(["pgbouncer", "sslmode"])
        kwargs["connect_args"] = connect_args

    return create_async_engine(url, **kwargs)


@lru_cache
def get_engine() -> AsyncEngine:
    """Return the singleton async SQLAlchemy engine configured from Settings."""
    return create_engine_from_url(get_settings().database_url)


def AsyncSessionFactory() -> async_sessionmaker[AsyncSession]:
    """Return an async_sessionmaker bound to the configured engine."""
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a scoped AsyncSession."""
    session_maker = AsyncSessionFactory()
    async with session_maker() as session:
        yield session
