"""End-to-end WebSocket and CRDT synchronization tests."""

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
import socket
import uuid

import httpx
import jwt
from pycrdt import (
    Doc,
    XmlElement,
    XmlFragment,
    XmlText,
    YMessageType,
    create_sync_message,
    create_update_message,
    handle_sync_message,
)
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
import uvicorn
import websockets
from websockets.exceptions import ConnectionClosed

from app.core.config import Settings
from app.db.models import Base, Document
from app.db.session import create_engine_from_url, get_db
from app.main import create_app
from app.realtime.room_manager import extract_preview_text

_TEST_JWT_SECRET = "test-super-secret-supabase-jwt-key-32bytes"


def _make_token(user_id: uuid.UUID, email: str, display_name: str) -> str:
    payload = {
        "sub": str(user_id),
        "email": email,
        "aud": "authenticated",
        "exp": int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()),
        "user_metadata": {"display_name": display_name},
    }
    return jwt.encode(payload, _TEST_JWT_SECRET, algorithm="HS256")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _sync_client_once(ws, client_doc: Doc, timeout: float = 1.5) -> None:
    """Drain pending Yjs sync/update frames on a client WebSocket."""
    while True:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        except asyncio.TimeoutError:
            return
        if isinstance(raw, bytes) and len(raw) >= 2 and raw[0] == YMessageType.SYNC:
            reply = handle_sync_message(raw[1:], client_doc)
            if reply is not None:
                await ws.send(reply)


def _append_paragraph(doc: Doc, text: str) -> bytes:
    """Insert a TipTap-style paragraph into XmlFragment('default') and return its Yjs update."""
    captured: list[bytes] = []
    sub = doc.observe(lambda ev: captured.append(ev.update))
    try:
        with doc.transaction():
            frag = doc.get("default", type=XmlFragment)
            para = XmlElement("paragraph")
            frag.children.append(para)
            para.children.append(XmlText(text))
    finally:
        doc.unobserve(sub)
    return bytes(captured[-1])


@pytest.fixture
async def live_server(tmp_path: Path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'ws_test.db'}"
    engine = create_engine_from_url(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        database_url=db_url,
        supabase_jwt_secret=_TEST_JWT_SECRET,
        cors_origins=["http://localhost:5173"],
        persist_debounce_seconds=0.15,
        _env_file=None,
    )
    app = create_app(settings=settings, session_factory=session_maker)

    async def override_get_db():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server_task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)

    try:
        yield {
            "app": app,
            "http_base": f"http://127.0.0.1:{port}",
            "ws_base": f"ws://127.0.0.1:{port}",
            "session_maker": session_maker,
        }
    finally:
        server.should_exit = True
        with suppress(asyncio.CancelledError):
            await server_task
        await engine.dispose()


async def test_ws_rejects_unauthenticated_and_unauthorized_clients(live_server) -> None:
    owner_token = _make_token(uuid.uuid4(), "owner@example.com", "Owner")
    outsider_token = _make_token(uuid.uuid4(), "outsider@example.com", "Outsider")

    async with httpx.AsyncClient(base_url=live_server["http_base"]) as client:
        res = await client.post(
            "/api/documents",
            json={"title": "Private Doc"},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        doc_id = res.json()["id"]

    ws_url = f"{live_server['ws_base']}/ws/docs/{doc_id}"

    # Missing token -> 4001
    async with websockets.connect(ws_url) as ws:
        with pytest.raises(ConnectionClosed) as exc_info:
            await ws.recv()
        assert exc_info.value.rcvd is not None
        assert exc_info.value.rcvd.code == 4001

    # Unauthorized outsider -> 4003
    async with websockets.connect(f"{ws_url}?token={outsider_token}") as ws:
        with pytest.raises(ConnectionClosed) as exc_info:
            await ws.recv()
        assert exc_info.value.rcvd is not None
        assert exc_info.value.rcvd.code == 4003

    # Non-existent document -> 4004
    missing_url = f"{live_server['ws_base']}/ws/docs/{uuid.uuid4()}?token={owner_token}"
    async with websockets.connect(missing_url) as ws:
        with pytest.raises(ConnectionClosed) as exc_info:
            await ws.recv()
        assert exc_info.value.rcvd is not None
        assert exc_info.value.rcvd.code == 4004


async def test_ws_multi_client_crdt_convergence_debounce_and_reload(live_server) -> None:
    owner_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    owner_token = _make_token(owner_id, "owner@example.com", "Owner")
    editor_token = _make_token(editor_id, "editor@example.com", "Editor")

    async with httpx.AsyncClient(base_url=live_server["http_base"]) as client:
        await client.get(
            "/api/documents", headers={"Authorization": f"Bearer {editor_token}"}
        )
        created = await client.post(
            "/api/documents",
            json={"title": "Collab Doc"},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        doc_id = created.json()["id"]
        await client.post(
            f"/api/documents/{doc_id}/collaborators",
            json={"email": "editor@example.com", "role": "editor"},
            headers={"Authorization": f"Bearer {owner_token}"},
        )

    ws_base = f"{live_server['ws_base']}/ws/docs/{doc_id}"
    doc_owner = Doc()
    doc_editor = Doc()

    async with (
        websockets.connect(f"{ws_base}?token={owner_token}") as ws_owner,
        websockets.connect(f"{ws_base}?token={editor_token}") as ws_editor,
    ):
        # Complete initial sync handshake for both clients.
        await ws_owner.send(create_sync_message(doc_owner))
        await ws_editor.send(create_sync_message(doc_editor))
        await _sync_client_once(ws_owner, doc_owner, timeout=0.2)
        await _sync_client_once(ws_editor, doc_editor, timeout=0.2)

        # Both clients emit concurrent edits.
        upd_owner = _append_paragraph(doc_owner, "Line from Owner")
        upd_editor = _append_paragraph(doc_editor, "Line from Editor")
        await ws_owner.send(create_update_message(upd_owner))
        await ws_editor.send(create_update_message(upd_editor))

        # Drain broadcast updates on both clients.
        await _sync_client_once(ws_owner, doc_owner, timeout=0.25)
        await _sync_client_once(ws_editor, doc_editor, timeout=0.25)

        preview_owner = extract_preview_text(doc_owner)
        preview_editor = extract_preview_text(doc_editor)
        assert "Line from Owner" in preview_owner
        assert "Line from Editor" in preview_owner
        assert preview_owner == preview_editor

        # Wait past debounce (0.15s) and verify DB persisted automatically.
        await asyncio.sleep(0.35)
        async with live_server["session_maker"]() as session:
            db_doc = await session.get(Document, uuid.UUID(doc_id))
            assert db_doc is not None
            assert db_doc.ydoc_state is not None
            assert "Line from Owner" in db_doc.content_preview
            assert "Line from Editor" in db_doc.content_preview

        # Test explicit POST /save flush endpoint while room is active.
        upd_owner_2 = _append_paragraph(doc_owner, "Saved Explicitly")
        await ws_owner.send(create_update_message(upd_owner_2))
        await asyncio.sleep(0.05)
        async with httpx.AsyncClient(base_url=live_server["http_base"]) as client:
            save_res = await client.post(
                f"/api/documents/{doc_id}/save",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            assert save_res.status_code == 200
            assert save_res.json()["saved"] is True

    # Allow room eviction after all clients disconnect.
    await asyncio.sleep(0.1)
    assert live_server["app"].state.room_manager.active_room_count() == 0

    # Reopen document in a fresh client session and verify full state hydration from DB.
    reopened_doc = Doc()
    async with websockets.connect(f"{ws_base}?token={owner_token}") as ws_reopen:
        await ws_reopen.send(create_sync_message(reopened_doc))
        await _sync_client_once(ws_reopen, reopened_doc, timeout=0.3)

    reopened_preview = extract_preview_text(reopened_doc)
    assert "Line from Owner" in reopened_preview
    assert "Line from Editor" in reopened_preview
    assert "Saved Explicitly" in reopened_preview


async def test_ws_blocks_viewer_writes_but_allows_reads(live_server) -> None:
    owner_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    owner_token = _make_token(owner_id, "owner2@example.com", "Owner2")
    viewer_token = _make_token(viewer_id, "viewer@example.com", "Viewer")

    async with httpx.AsyncClient(base_url=live_server["http_base"]) as client:
        await client.get(
            "/api/documents", headers={"Authorization": f"Bearer {viewer_token}"}
        )
        created = await client.post(
            "/api/documents",
            json={"title": "Read Only Doc"},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        doc_id = created.json()["id"]
        await client.post(
            f"/api/documents/{doc_id}/collaborators",
            json={"email": "viewer@example.com", "role": "viewer"},
            headers={"Authorization": f"Bearer {owner_token}"},
        )

    ws_base = f"{live_server['ws_base']}/ws/docs/{doc_id}"
    doc_owner = Doc()
    doc_viewer = Doc()

    async with (
        websockets.connect(f"{ws_base}?token={owner_token}") as ws_owner,
        websockets.connect(f"{ws_base}?token={viewer_token}") as ws_viewer,
    ):
        await ws_owner.send(create_sync_message(doc_owner))
        await _sync_client_once(ws_owner, doc_owner, timeout=0.2)

        upd_owner = _append_paragraph(doc_owner, "Official Content")
        await ws_owner.send(create_update_message(upd_owner))

        # Viewer reads initial and live content.
        await ws_viewer.send(create_sync_message(doc_viewer))
        await _sync_client_once(ws_viewer, doc_viewer, timeout=0.25)
        assert "Official Content" in extract_preview_text(doc_viewer)

        # Viewer attempts to push an unauthorized edit frame.
        illicit_update = _append_paragraph(doc_viewer, "UNAUTHORIZED_EDIT")
        await ws_viewer.send(create_update_message(illicit_update))

        # Owner should never receive the viewer's edit.
        await _sync_client_once(ws_owner, doc_owner, timeout=0.25)
        assert "UNAUTHORIZED_EDIT" not in extract_preview_text(doc_owner)

    await asyncio.sleep(0.1)
    async with live_server["session_maker"]() as session:
        db_doc = await session.get(Document, uuid.UUID(doc_id))
        assert db_doc is not None
        assert "Official Content" in db_doc.content_preview
        assert "UNAUTHORIZED_EDIT" not in db_doc.content_preview
