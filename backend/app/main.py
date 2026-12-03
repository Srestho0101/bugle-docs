"""FastAPI application entrypoint and factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.documents import router as documents_router
from app.api.ws import router as ws_router
from app.core.config import Settings, get_settings
from app.db.session import AsyncSessionFactory, get_engine
from app.realtime.room_manager import RoomManager


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    room_manager: RoomManager | None = getattr(app.state, "room_manager", None)
    if room_manager is not None:
        await room_manager.close_all()
    if getattr(app.state, "owns_engine", True):
        await get_engine().dispose()


def create_app(
    settings: Settings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application instance."""
    resolved_settings = settings or get_settings()
    resolved_session_factory = session_factory or AsyncSessionFactory()

    application = FastAPI(
        title="Bugle-Docs API",
        version="0.1.0",
        lifespan=_lifespan,
    )
    application.state.owns_engine = settings is None
    application.state.settings = resolved_settings
    application.state.session_factory = resolved_session_factory
    application.state.room_manager = RoomManager(
        session_factory=resolved_session_factory,
        debounce_seconds=resolved_settings.persist_debounce_seconds,
    )

    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: resolved_settings

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    application.include_router(documents_router)
    application.include_router(ws_router)
    return application


app = create_app()
