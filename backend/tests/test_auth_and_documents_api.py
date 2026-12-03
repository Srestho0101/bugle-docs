"""Tests for Supabase JWT verification and /api/documents REST endpoints."""

from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
from types import SimpleNamespace
import uuid

from cryptography.hazmat.primitives.asymmetric import rsa
import docx
import httpx
import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core import auth as auth_module
from app.core.config import Settings
from app.db.models import Base, Document
from app.db.session import create_engine_from_url, get_db
from app.main import create_app
from app.services.file_importer import MAX_UPLOAD_BYTES

_TEST_JWT_SECRET = "test-super-secret-supabase-jwt-key-32bytes"


def _make_token(
    user_id: uuid.UUID,
    email: str,
    display_name: str,
    *,
    secret: str = _TEST_JWT_SECRET,
    expired: bool = False,
) -> str:
    now = datetime.now(timezone.utc)
    exp = now - timedelta(minutes=5) if expired else now + timedelta(hours=1)
    payload = {
        "sub": str(user_id),
        "email": email,
        "aud": "authenticated",
        "exp": int(exp.timestamp()),
        "user_metadata": {"display_name": display_name},
    }
    return jwt.encode(payload, secret, algorithm="HS256")


@pytest.fixture
async def api_client(tmp_path: Path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'api_test.db'}"
    engine = create_engine_from_url(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        database_url=db_url,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=_TEST_JWT_SECRET,
        cors_origins=["http://localhost:5173"],
        _env_file=None,
    )
    app = create_app(settings=settings)

    async def override_get_db():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        client._session_maker = session_maker  # type: ignore[attr-defined]
        yield client

    await engine.dispose()


async def test_health_and_auth_rejections(api_client: httpx.AsyncClient) -> None:
    health_res = await api_client.get("/health")
    assert health_res.status_code == 200
    assert health_res.json() == {"status": "ok"}

    no_auth = await api_client.get("/api/documents")
    assert no_auth.status_code == 401

    bad_sig = _make_token(
        uuid.uuid4(), "a@example.com", "A", secret="wrong-secret-key-at-least-32-bytes-long"
    )
    bad_res = await api_client.get(
        "/api/documents", headers={"Authorization": f"Bearer {bad_sig}"}
    )
    assert bad_res.status_code == 401

    expired = _make_token(uuid.uuid4(), "a@example.com", "A", expired=True)
    exp_res = await api_client.get(
        "/api/documents", headers={"Authorization": f"Bearer {expired}"}
    )
    assert exp_res.status_code == 401


def test_jwks_rs256_token_verification(monkeypatch: pytest.MonkeyPatch) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    user_id = uuid.uuid4()
    token = jwt.encode(
        {
            "sub": str(user_id),
            "email": "rsa@example.com",
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp()),
            "user_metadata": {"display_name": "RSA User"},
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "test-kid"},
    )

    class _FakeJWKClient:
        def get_signing_key_from_jwt(self, _token: str):
            return SimpleNamespace(key=public_key)

    monkeypatch.setattr(auth_module, "_get_jwk_client", lambda _url: _FakeJWKClient())
    settings = Settings(supabase_url="https://demo.supabase.co", _env_file=None)
    user = auth_module.decode_supabase_jwt(token, settings)
    assert user.id == user_id
    assert user.email == "rsa@example.com"
    assert user.display_name == "RSA User"


async def test_verify_ws_token_helper() -> None:
    settings = Settings(supabase_jwt_secret=_TEST_JWT_SECRET, _env_file=None)
    uid = uuid.uuid4()
    token = _make_token(uid, "ws@example.com", "WS User")

    assert await auth_module.verify_ws_token(None, settings) is None
    assert await auth_module.verify_ws_token("not-a-jwt", settings) is None
    valid = await auth_module.verify_ws_token(token, settings)
    assert valid is not None
    assert valid.id == uid


async def test_document_crud_sharing_and_role_permissions(
    api_client: httpx.AsyncClient,
) -> None:
    owner_id = uuid.uuid4()
    collab_id = uuid.uuid4()
    outsider_id = uuid.uuid4()

    owner_headers = {
        "Authorization": f"Bearer {_make_token(owner_id, 'owner@example.com', 'Owner')}"
    }
    collab_headers = {
        "Authorization": f"Bearer {_make_token(collab_id, 'collab@example.com', 'Collab')}"
    }
    outsider_headers = {
        "Authorization": f"Bearer {_make_token(outsider_id, 'outsider@example.com', 'Outsider')}"
    }

    # Collab visits dashboard once so their profile exists for sharing lookup.
    assert (await api_client.get("/api/documents", headers=collab_headers)).json() == []

    # Owner creates a document.
    create_res = await api_client.post(
        "/api/documents",
        json={"title": "  Project Roadmap  "},
        headers=owner_headers,
    )
    assert create_res.status_code == 201
    created = create_res.json()
    doc_id = created["id"]
    assert created["title"] == "Project Roadmap"
    assert created["role"] == "owner"

    # Empty title fails validation.
    bad_rename = await api_client.patch(
        f"/api/documents/{doc_id}",
        json={"title": "   "},
        headers=owner_headers,
    )
    assert bad_rename.status_code == 422

    # Missing document returns 404.
    assert (
        await api_client.get(f"/api/documents/{uuid.uuid4()}", headers=owner_headers)
    ).status_code == 404

    # Non-collaborator gets 403.
    assert (
        await api_client.get(f"/api/documents/{doc_id}", headers=outsider_headers)
    ).status_code == 403

    # Owner shares document with collaborator as editor.
    share_res = await api_client.post(
        f"/api/documents/{doc_id}/collaborators",
        json={"email": "collab@example.com", "role": "editor"},
        headers=owner_headers,
    )
    assert share_res.status_code == 201
    assert share_res.json()["role"] == "editor"

    # Collaborator sees the shared document, can read, rename, and save, but cannot delete/share.
    collab_list = (await api_client.get("/api/documents", headers=collab_headers)).json()
    assert len(collab_list) == 1
    assert collab_list[0]["role"] == "editor"

    rename_res = await api_client.patch(
        f"/api/documents/{doc_id}",
        json={"title": "Updated Roadmap"},
        headers=collab_headers,
    )
    assert rename_res.status_code == 200
    assert rename_res.json()["title"] == "Updated Roadmap"

    save_res = await api_client.post(
        f"/api/documents/{doc_id}/save", headers=collab_headers
    )
    assert save_res.status_code == 200
    assert save_res.json()["saved"] is True

    assert (
        await api_client.delete(f"/api/documents/{doc_id}", headers=collab_headers)
    ).status_code == 403
    assert (
        await api_client.post(
            f"/api/documents/{doc_id}/collaborators",
            json={"email": "outsider@example.com", "role": "viewer"},
            headers=collab_headers,
        )
    ).status_code == 403

    # Owner downgrades collaborator to viewer -> rename and save are now rejected.
    downgrade_res = await api_client.post(
        f"/api/documents/{doc_id}/collaborators",
        json={"email": "collab@example.com", "role": "viewer"},
        headers=owner_headers,
    )
    assert downgrade_res.status_code == 201
    assert downgrade_res.json()["role"] == "viewer"

    assert (
        await api_client.patch(
            f"/api/documents/{doc_id}",
            json={"title": "Should Fail"},
            headers=collab_headers,
        )
    ).status_code == 403
    assert (
        await api_client.post(f"/api/documents/{doc_id}/save", headers=collab_headers)
    ).status_code == 403

    # Collaborator list shows the viewer.
    collabs = (
        await api_client.get(f"/api/documents/{doc_id}/collaborators", headers=owner_headers)
    ).json()
    assert len(collabs) == 1
    assert collabs[0]["user_id"] == str(collab_id)

    # Owner revokes collaborator access.
    revoke_res = await api_client.delete(
        f"/api/documents/{doc_id}/collaborators/{collab_id}",
        headers=owner_headers,
    )
    assert revoke_res.status_code == 204
    assert (
        await api_client.get(f"/api/documents/{doc_id}", headers=collab_headers)
    ).status_code == 403

    # Owner deletes the document.
    del_res = await api_client.delete(f"/api/documents/{doc_id}", headers=owner_headers)
    assert del_res.status_code == 204
    assert (
        await api_client.get(f"/api/documents/{doc_id}", headers=owner_headers)
    ).status_code == 404


async def test_upload_document_txt_md_docx_and_validation(
    api_client: httpx.AsyncClient,
) -> None:
    user_id = uuid.uuid4()
    headers = {
        "Authorization": f"Bearer {_make_token(user_id, 'uploader@example.com', 'Uploader')}"
    }

    # 1. Plain text upload
    txt_res = await api_client.post(
        "/api/documents/upload",
        files={"file": ("meeting-notes.txt", b"Line one\nLine two", "text/plain")},
        headers=headers,
    )
    assert txt_res.status_code == 201
    txt_doc = txt_res.json()
    assert txt_doc["title"] == "meeting-notes"
    assert "Line one" in txt_doc["content_preview"]
    assert "Line two" in txt_doc["content_preview"]

    # 2. Markdown upload preserves heading, bold, and list structure in pycrdt XML
    md_res = await api_client.post(
        "/api/documents/upload",
        files={
            "file": (
                "design-spec.md",
                b"# Architecture\n\nUses **CRDT** sync.\n\n- FastAPI\n- TipTap\n",
                "text/markdown",
            )
        },
        headers=headers,
    )
    assert md_res.status_code == 201
    md_doc = md_res.json()
    assert md_doc["title"] == "design-spec"
    assert "Architecture Uses CRDT sync." in md_doc["content_preview"]

    session_maker = api_client._session_maker  # type: ignore[attr-defined]
    async with session_maker() as session:
        stored_state = (
            await session.execute(
                select(Document.ydoc_state).where(Document.id == uuid.UUID(md_doc["id"]))
            )
        ).scalar_one()
    assert stored_state is not None
    assert len(stored_state) > 0

    # 3. .docx upload with custom title override
    word_doc = docx.Document()
    word_doc.add_heading("Quarterly Review", level=1)
    para = word_doc.add_paragraph("Status: ")
    run = para.add_run("On Track")
    run.bold = True
    run.underline = True
    word_doc.add_paragraph("Shipped file upload", style="List Bullet")
    buf = io.BytesIO()
    word_doc.save(buf)

    docx_res = await api_client.post(
        "/api/documents/upload",
        files={
            "file": (
                "q4.docx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"title": "Q4 Summary"},
        headers=headers,
    )
    assert docx_res.status_code == 201
    docx_payload = docx_res.json()
    assert docx_payload["title"] == "Q4 Summary"
    assert "Quarterly Review Status: On Track Shipped file upload" in docx_payload["content_preview"]

    # 4. Reject unsupported extensions, empty files, corrupt .docx, and oversized files
    bad_ext = await api_client.post(
        "/api/documents/upload",
        files={"file": ("malware.exe", b"MZ", "application/octet-stream")},
        headers=headers,
    )
    assert bad_ext.status_code == 400
    assert ".txt, .md, .docx" in bad_ext.json()["detail"]

    empty_file = await api_client.post(
        "/api/documents/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
        headers=headers,
    )
    assert empty_file.status_code == 400

    corrupt_docx = await api_client.post(
        "/api/documents/upload",
        files={"file": ("broken.docx", b"not-a-zip", "application/octet-stream")},
        headers=headers,
    )
    assert corrupt_docx.status_code == 400

    oversized = await api_client.post(
        "/api/documents/upload",
        files={"file": ("huge.txt", b"a" * (MAX_UPLOAD_BYTES + 1), "text/plain")},
        headers=headers,
    )
    assert oversized.status_code == 413
