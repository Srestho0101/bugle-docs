"""WebSocket endpoint for real-time collaborative document editing."""

import uuid

from fastapi import APIRouter, HTTPException, Query, WebSocket

from app.core.auth import decode_supabase_jwt
from app.core.config import get_settings
from app.realtime.room_manager import RoomManager
from app.services.document_repo import DocumentRepository

router = APIRouter(tags=["realtime"])


@router.websocket("/ws/docs/{doc_id}")
async def document_websocket(
    websocket: WebSocket,
    doc_id: uuid.UUID,
    token: str | None = Query(default=None),
) -> None:
    """Authenticate caller, verify document access, and join the CRDT YRoom."""
    await websocket.accept()

    settings = getattr(websocket.app.state, "settings", None) or get_settings()
    if not token:
        await websocket.close(code=4001, reason="Missing authentication token")
        return

    try:
        user = decode_supabase_jwt(token, settings)
    except HTTPException:
        await websocket.close(code=4001, reason="Invalid or expired token")
        return

    session_factory = websocket.app.state.session_factory
    async with session_factory() as session:
        repo = DocumentRepository(session)
        try:
            _, role = await repo.get_document_with_role(doc_id, user.id)
        except HTTPException as exc:
            close_code = 4004 if exc.status_code == 404 else 4003
            await websocket.close(code=close_code, reason=str(exc.detail))
            return

    room_manager: RoomManager = websocket.app.state.room_manager
    await room_manager.serve(doc_id=doc_id, websocket=websocket, role=role)
