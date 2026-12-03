"""Real-time CRDT collaboration engine backed by pycrdt and YRoom."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import suppress
from datetime import datetime
import html
import logging
import re
import uuid

from fastapi import WebSocket, WebSocketDisconnect
from pycrdt import (
    Channel,
    Doc,
    Subscription,
    TransactionEvent,
    XmlFragment,
    YMessageType,
    YSyncMessageType,
)
from pycrdt.websocket import YRoom
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.schemas.documents import EffectiveRole
from app.services.document_repo import DocumentRepository

logger = logging.getLogger(__name__)
_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")


def extract_preview_text(ydoc: Doc, max_len: int = 500) -> str:
    """Extract normalized plain-text preview from TipTap's default XmlFragment."""
    fragment = ydoc.get("default", type=XmlFragment)
    raw = html.unescape(_TAG_RE.sub(" ", str(fragment)))
    collapsed = _WHITESPACE_RE.sub(" ", raw).strip()
    return collapsed[:max_len]


class FastAPIWebsocketAdapter(Channel):
    """Channel adapter bridging FastAPI WebSocket to pycrdt.websocket.YRoom."""

    def __init__(
        self,
        websocket: WebSocket,
        path: str,
        *,
        read_only: bool = False,
    ) -> None:
        self._websocket = websocket
        self._path = path
        self._read_only = read_only
        self._send_lock = asyncio.Lock()

    @property
    def path(self) -> str:
        return self._path

    def __aiter__(self) -> FastAPIWebsocketAdapter:
        return self

    async def __anext__(self) -> bytes:
        return await self.recv()

    async def send(self, message: bytes) -> None:
        async with self._send_lock:
            await self._websocket.send_bytes(message)

    async def recv(self) -> bytes:
        while True:
            try:
                data = bytes(await self._websocket.receive_bytes())
            except (WebSocketDisconnect, RuntimeError) as exc:
                raise StopAsyncIteration() from exc

            if (
                self._read_only
                and len(data) >= 2
                and data[0] == YMessageType.SYNC
                and data[1]
                in (YSyncMessageType.SYNC_STEP2, YSyncMessageType.SYNC_UPDATE)
            ):
                logger.debug(
                    "Dropped write frame from read-only client on room %s",
                    self._path,
                )
                continue

            return data


class _ManagedRoom:
    """In-memory state for a single active collaborative document room."""

    def __init__(
        self,
        doc_id: uuid.UUID,
        yroom: YRoom,
        room_task: asyncio.Task[None],
    ) -> None:
        self.doc_id = doc_id
        self.yroom = yroom
        self.room_task = room_task
        self.active_clients = 0
        self.dirty = False
        self.debounce_task: asyncio.Task[None] | None = None
        self.subscription: Subscription | None = None


class RoomManager:
    """Coordinates pycrdt YRooms, viewer write guards, and debounced DB persistence."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        debounce_seconds: float = 2.0,
    ) -> None:
        self._session_factory = session_factory
        self._debounce_seconds = debounce_seconds
        self._rooms: dict[uuid.UUID, _ManagedRoom] = {}
        self._doc_locks: defaultdict[uuid.UUID, asyncio.Lock] = defaultdict(asyncio.Lock)

    def active_room_count(self) -> int:
        """Return the number of currently hydrated rooms in memory."""
        return len(self._rooms)

    async def _get_or_open_room_locked(self, doc_id: uuid.UUID) -> _ManagedRoom:
        existing = self._rooms.get(doc_id)
        if existing is not None:
            return existing

        ydoc = Doc()
        async with self._session_factory() as session:
            repo = DocumentRepository(session)
            state_bytes = await repo.load_ydoc_state(doc_id)
        if state_bytes:
            ydoc.apply_update(state_bytes)

        yroom = YRoom(ydoc=ydoc)
        room_task = asyncio.create_task(yroom.start())
        await yroom.started.wait()
        await yroom.ydoc_observed.wait()

        managed = _ManagedRoom(doc_id=doc_id, yroom=yroom, room_task=room_task)
        loop = asyncio.get_running_loop()

        def _on_ydoc_update(_event: TransactionEvent) -> None:
            managed.dirty = True
            loop.call_soon_threadsafe(self._schedule_debounced_flush, managed)

        managed.subscription = ydoc.observe(_on_ydoc_update)
        self._rooms[doc_id] = managed
        return managed

    def _schedule_debounced_flush(self, managed: _ManagedRoom) -> None:
        if managed.doc_id not in self._rooms:
            return
        if managed.debounce_task is not None and not managed.debounce_task.done():
            managed.debounce_task.cancel()
        managed.debounce_task = asyncio.create_task(self._debounced_flush_worker(managed))

    async def _debounced_flush_worker(self, managed: _ManagedRoom) -> None:
        try:
            await asyncio.sleep(self._debounce_seconds)
            async with self._doc_locks[managed.doc_id]:
                if managed.doc_id in self._rooms and managed.dirty:
                    await self._persist_room_locked(managed)
        except asyncio.CancelledError:
            return

    async def _persist_room_locked(self, managed: _ManagedRoom) -> datetime | None:
        state_bytes = bytes(managed.yroom.ydoc.get_update())
        preview = extract_preview_text(managed.yroom.ydoc)
        async with self._session_factory() as session:
            repo = DocumentRepository(session)
            updated_at = await repo.save_ydoc_state(
                managed.doc_id, state_bytes, preview
            )
        managed.dirty = False
        return updated_at

    async def _close_room_locked(self, managed: _ManagedRoom) -> None:
        if managed.debounce_task is not None and not managed.debounce_task.done():
            managed.debounce_task.cancel()
            with suppress(asyncio.CancelledError):
                await managed.debounce_task
            managed.debounce_task = None

        if managed.dirty:
            await self._persist_room_locked(managed)

        if managed.subscription is not None:
            managed.yroom.ydoc.unobserve(managed.subscription)
            managed.subscription = None

        self._rooms.pop(managed.doc_id, None)
        await managed.yroom.stop()
        with suppress(asyncio.CancelledError):
            await managed.room_task

    async def serve(
        self,
        doc_id: uuid.UUID,
        websocket: WebSocket,
        role: EffectiveRole,
    ) -> None:
        """Serve an authenticated WebSocket client inside a document room."""
        async with self._doc_locks[doc_id]:
            managed = await self._get_or_open_room_locked(doc_id)
            managed.active_clients += 1

        channel = FastAPIWebsocketAdapter(
            websocket,
            path=str(doc_id),
            read_only=(role == "viewer"),
        )
        try:
            await managed.yroom.serve(channel)
        finally:
            async with self._doc_locks[doc_id]:
                managed.active_clients = max(0, managed.active_clients - 1)
                if managed.active_clients == 0 and doc_id in self._rooms:
                    await self._close_room_locked(managed)

    async def flush_document(self, doc_id: uuid.UUID) -> datetime | None:
        """Immediately persist an active room's CRDT state to the database."""
        async with self._doc_locks[doc_id]:
            managed = self._rooms.get(doc_id)
            if managed is None:
                return None
            if managed.debounce_task is not None and not managed.debounce_task.done():
                managed.debounce_task.cancel()
                with suppress(asyncio.CancelledError):
                    await managed.debounce_task
                managed.debounce_task = None
            return await self._persist_room_locked(managed)

    async def close_all(self) -> None:
        """Flush and shut down all active rooms cleanly during application shutdown."""
        for doc_id in list(self._rooms.keys()):
            async with self._doc_locks[doc_id]:
                managed = self._rooms.get(doc_id)
                if managed is not None:
                    await self._close_room_locked(managed)
