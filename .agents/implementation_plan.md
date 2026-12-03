# Bugle-Docs — Complete Execution Plan (SQLAlchemy ORM Edition)

## Goal Description
Build **Bugle-Docs**, a multi-user collaborative rich-text document platform (Google Docs clone) with:
- **Frontend**: React + Vite + TypeScript + Tailwind CSS, powered by **TipTap (ProseMirror)** and **Yjs** (`y-websocket`) for rich-text editing, conflict-free collaborative edits, and live multi-user cursors/presence.
- **Backend**: **FastAPI** providing authenticated REST APIs for document lifecycle/sharing and an async **WebSocket** server using **`pycrdt`** / **`pycrdt-websocket`** for real-time CRDT synchronization and debounced persistence.
- **Database & Auth**: **Supabase** (Supabase Auth for user sign-up/login & JWTs, Supabase Postgres accessed via **async SQLAlchemy 2.0 ORM + Alembic** for `profiles`, `documents`, `document_collaborators`, and lossless `ydoc_state` binary persistence).

Core user flows covered in this execution plan:
1. Sign up / Sign in via Supabase Auth.
2. View dashboard of owned and shared documents.
3. Create a new document, rename a document inline or from the dashboard, delete owned documents, and share with other users (`editor` / `viewer` roles).
4. Edit rich-text content in the browser (headings, bold/italic/underline/strike, lists, blockquotes, code blocks, links, text alignment, undo/redo) with real-time multi-user collaboration, live cursors, and clear save status (`Saving...` / `Saved`).
5. Persist document CRDT state reliably to Supabase Postgres via SQLAlchemy ORM so documents can be closed and reopened with full fidelity.

---

## User Review Required

> [!IMPORTANT]
> **Supabase Connection String (`DATABASE_URL`) & Credentials**
> Since the backend now connects directly to Supabase Postgres using **SQLAlchemy ORM (`asyncpg`)**, `backend/.env` will require:
> - `DATABASE_URL` (your Supabase Postgres connection URI in `postgresql+asyncpg://...` format — either the Session Pooler on port `5432` or Transaction Pooler on port `6543`)
> - `SUPABASE_URL` & `SUPABASE_JWT_SECRET` (for verifying Supabase Auth JWTs via JWKS or HS256)
> And `frontend/.env` will require `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY`.

> [!NOTE]
> **Supavisor Pooler Compatibility & Local Testability**
> - Our SQLAlchemy async engine configures `statement_cache_size=0` when using `asyncpg` so it works cleanly with Supabase's Supavisor connection pooler (both session and transaction modes).
> - Because all schema models (`Profile`, `Document`, `DocumentCollaborator`) are defined in SQLAlchemy ORM without hard cross-schema foreign keys into Supabase's private `auth` schema (and profiles are auto-upserted from verified JWT claims on login/request), the exact same ORM models and repositories run against **Supabase Postgres** in production and **in-memory `sqlite+aiosqlite`** in automated `pytest` suites.

> [!IMPORTANT]
> **CRDT Persistence Strategy**
> Rather than storing only HTML/JSON (which loses CRDT history and breaks concurrent merges after server restarts), each document's canonical state is stored as Yjs binary state (`ydoc_state: LargeBinary` / `BYTEA` in Postgres) synced via `pycrdt`. FastAPI debounces writes through SQLAlchemy (every ~2s after edits and immediately when the last collaborator disconnects) and updates `updated_at` and a plain-text `content_preview`.

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Browser["Frontend (React + Vite + TS)"]
        UI["Dashboard & Editor Shell"]
        TT["TipTap Editor (ProseMirror)"]
        YJS["Yjs Doc + Awareness"]
        WSC["y-websocket Client"]
        SBJS["@supabase/supabase-js (Auth)"]
        UI --> TT --> YJS --> WSC
    end

    subgraph Backend["FastAPI Server (Python)"]
        AUTH["JWT Auth Middleware (PyJWT / JWKS)"]
        REST["REST API (/api/documents)"]
        WS["WS Endpoint (/ws/docs/{doc_id})"]
        ROOMS["RoomManager (pycrdt YRoom)"]
        PERSIST["Debounced Persistence Worker"]
        ORM["SQLAlchemy 2.0 Async ORM + DocumentRepository"]
        AUTH --> REST --> ORM
        AUTH --> WS --> ROOMS --> PERSIST --> ORM
    end

    subgraph Supabase["Supabase Cloud"]
        SBAUTH["Supabase Auth"]
        PG["Postgres (profiles, documents, document_collaborators)"]
    end

    SBJS <-->|"Sign in / JWT"| SBAUTH
    UI -->|"Bearer JWT"| REST
    WSC <-->|"Binary Yjs Sync + Awareness (?token=JWT)"| WS
    AUTH -.->|"Verify JWT"| SBAUTH
    ORM <-->|"asyncpg + SQLAlchemy"| PG
```

---

## Proposed Changes

Phase 1 scaffolding is already complete; the remaining phases are updated below to adopt **SQLAlchemy 2.0 ORM + Alembic** cleanly.

---

### Phase 1 Addendum: Update Environment & Python Dependencies for SQLAlchemy ORM

Update the Phase 1 config files to add SQLAlchemy, `asyncpg`, `alembic`, and `aiosqlite` (for fast local async ORM testing).

#### [MODIFY] .env.example
Add `DATABASE_URL=postgresql+asyncpg://postgres.[project-ref]:[password]@aws-0-[region].pooler.supabase.com:5432/postgres` to the Backend section (removing `SUPABASE_SERVICE_ROLE_KEY` since the backend connects via SQLAlchemy + `asyncpg`).

#### [MODIFY] backend/pyproject.toml
Add ORM & migration dependencies:
```toml
dependencies = [
    "fastapi>=0.115.0",
    "uvicorn[standard]>=0.32.0",
    "pydantic-settings>=2.6.0",
    "sqlalchemy[asyncio]>=2.0.36",
    "asyncpg>=0.30.0",
    "alembic>=1.14.0",
    "pycrdt>=0.10.0",
    "pycrdt-websocket>=0.15.0",
    "PyJWT[crypto]>=2.9.0",
    "httpx>=0.27.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.3.0",
    "pytest-asyncio>=0.24.0",
    "aiosqlite>=0.20.0",
    "websockets>=13.0",
]
```

---

### Phase 2: SQLAlchemy ORM Models, Async Session & Alembic Migrations

Replace raw SQL table definitions with typed SQLAlchemy 2.0 Declarative ORM models, async session management, and Alembic migrations targeting Supabase Postgres.

#### [NEW] backend/app/db/__init__.py
Package exports for `Base`, `get_db`, `engine`, and ORM models.

#### [NEW] backend/app/db/models.py
Typed SQLAlchemy 2.0 ORM models using `Mapped` & `mapped_column`:
```python
class CollaboratorRole(str, enum.Enum):
    EDITOR = "editor"
    VIEWER = "viewer"


class Base(AsyncAttrs, DeclarativeBase):
    pass


class Profile(Base):
    __tablename__ = "profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    avatar_color: Mapped[str] = mapped_column(String(16), nullable=False, default="#3b82f6")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    owned_documents: Mapped[list["Document"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )
    collaborations: Mapped[list["DocumentCollaborator"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("profiles.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="Untitled Document")
    ydoc_state: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    content_preview: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), index=True
    )

    owner: Mapped["Profile"] = relationship(back_populates="owned_documents")
    collaborators: Mapped[list["DocumentCollaborator"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class DocumentCollaborator(Base):
    __tablename__ = "document_collaborators"

    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("role in ('editor', 'viewer')", name="ck_collaborator_role"),
    )

    document: Mapped["Document"] = relationship(back_populates="collaborators")
    user: Mapped["Profile"] = relationship(back_populates="collaborations")
```

#### [NEW] backend/app/db/session.py
- Builds `AsyncEngine` from `settings.database_url` (adding `connect_args={"statement_cache_size": 0}` for `asyncpg` so Supabase Supavisor pooling works reliably).
- Exposes `async_session_factory = async_sessionmaker(engine, expire_on_commit=False)`.
- Provides `async def get_db() -> AsyncIterator[AsyncSession]` FastAPI dependency and `init_db()` helper for local/test setup.

#### [NEW] backend/alembic.ini & backend/alembic/env.py & backend/alembic/versions/001_initial_tables.py
- Async Alembic environment wired to `app.db.models.Base.metadata` and `settings.database_url`.
- Initial Alembic migration creating `profiles`, `documents`, `document_collaborators`, indexes, and check constraint.

#### [NEW] supabase/optional_rls_and_trigger.sql
Optional Supabase-side SQL snippet (applied in Supabase SQL Editor if direct PostgREST client access is ever enabled) that mirrors `auth.users` sign-ups into `public.profiles` and enables RLS policies. FastAPI itself enforces authorization in the repository layer and auto-upserts profiles on authenticated requests, so the app works even without running this trigger manually.

---

### Phase 3: FastAPI Backend — Auth, Config & ORM Document REST API

Build the modular FastAPI application under `backend/app/`.

#### [NEW] backend/app/core/config.py
`pydantic-settings` `Settings` class loading `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_JWT_SECRET`, `CORS_ORIGINS`, and `PERSIST_DEBOUNCE_SECONDS`.

#### [NEW] backend/app/core/auth.py
JWT verification dependency (`get_current_user`) and WebSocket token verifier (`verify_ws_token`):
- Validates Supabase JWTs (`Authorization: Bearer <token>` for REST, `?token=<token>` for WebSocket) using `PyJWT` (supports both HS256 secret and RS256/ES256 JWKS from `{SUPABASE_URL}/auth/v1/.well-known/jwks.json`).
- Returns an `AuthenticatedUser(id: UUID, email: str, display_name: str)`.

#### [NEW] backend/app/schemas/documents.py
Pydantic v2 request/response schemas (`DocumentCreate`, `DocumentRename`, `DocumentSummary`, `DocumentDetail`, `CollaboratorAdd`, `CollaboratorOut`).

#### [NEW] backend/app/services/document_repo.py
ORM-backed `DocumentRepository` taking an `AsyncSession` (or `async_sessionmaker` for background persistence workers):
- `ensure_profile(user: AuthenticatedUser)` -> upserts `Profile` row cleanly via ORM (`session.get(Profile, user.id)` / create or update)
- `list_user_documents(user_id)` -> single ORM `select(Document)` outer-joined with `DocumentCollaborator` returning owned + shared docs with effective role (`owner` / `editor` / `viewer`), ordered by `updated_at.desc()`
- `create_document(user, title)` -> ensures profile, inserts `Document`, commits & refreshes
- `get_document_with_role(doc_id, user_id)` -> checks ownership or collaborator role, returns `(Document, role)` (`403` / `404` otherwise)
- `rename_document(doc_id, user_id, title)` -> updates `doc.title` & `doc.updated_at` (owner or editor)
- `delete_document(doc_id, user_id)` -> owner-only `await session.delete(doc)`
- `load_ydoc_state(doc_id)` / `save_ydoc_state(doc_id, state_bytes, content_preview)` -> ORM `select` / update on `Document.ydoc_state` and `Document.content_preview`
- `list_collaborators(doc_id, user_id)` / `add_collaborator_by_email(doc_id, owner_id, email, role)` / `remove_collaborator(doc_id, owner_id, target_user_id)`

#### [NEW] backend/app/api/documents.py
REST endpoints under `/api/documents`:
- `GET /api/documents` — list documents accessible to the user
- `POST /api/documents` — create a new document (`{ "title": "..." }`)
- `GET /api/documents/{doc_id}` — fetch document metadata & user's role
- `PATCH /api/documents/{doc_id}` — rename document (`{ "title": "..." }`)
- `DELETE /api/documents/{doc_id}` — delete document (owner only)
- `POST /api/documents/{doc_id}/save` — force-flush any active CRDT room state to Postgres immediately
- `GET /api/documents/{doc_id}/collaborators` — list collaborators
- `POST /api/documents/{doc_id}/collaborators` — share via email + role (`editor` | `viewer`)
- `DELETE /api/documents/{doc_id}/collaborators/{target_user_id}` — revoke access

#### [NEW] backend/app/main.py
FastAPI app factory with CORS middleware, `/health` endpoint (with optional DB ping), REST router, WebSocket router, and graceful lifespan shutdown (flushing all active CRDT rooms to Postgres before disposing the SQLAlchemy engine).

---

### Phase 4: FastAPI Real-Time Collaboration Engine (`pycrdt` + WebSockets)

Implement the Yjs-compatible WebSocket sync server and debounced SQLAlchemy persistence.

#### [NEW] backend/app/realtime/room_manager.py
Manages active `DocumentRoom` instances in memory keyed by `doc_id`:
- **Room Hydration**: On first client join for `doc_id`, acquires an async per-room lock, opens a short-lived `AsyncSession` from `session_factory`, loads `Document.ydoc_state` via `DocumentRepository.load_ydoc_state(doc_id)`, and applies it into the room's `pycrdt.Doc`.
- **y-websocket Binary Protocol**: Integrates `pycrdt.websocket` (`YRoom` / protocol handlers) over a FastAPI `WebSocket` adapter (`FastAPIWebsocketAdapter` implementing `path`, `send`, `recv`) so JS `y-websocket` `WebsocketProvider` connects cleanly:
  - Handles `SyncStep1`, `SyncStep2`, `SyncUpdate` (`msg_type = 0`), and `Awareness` (`msg_type = 1`).
  - **Role Enforcement**: If the authenticated user has role `viewer`, reject incoming Yjs document mutation frames (`SyncUpdate` / `SyncStep2` edits) while still allowing `SyncStep1` reads and `Awareness` presence updates.
- **Debounced Persistence & Eviction**:
  - Subscribes to `ydoc` updates; schedules a debounced async flush (`PERSIST_DEBOUNCE_SECONDS = 2.0`) that encodes full state (`doc.get_update()`), extracts a plain-text `content_preview` from the TipTap `XmlFragment("default")`, and persists via `DocumentRepository.save_ydoc_state(...)` in a short-lived `AsyncSession`.
  - When the last client disconnects from a room, cancels pending debounce, immediately flushes final state to Postgres, and evicts the room from memory.

#### [NEW] backend/app/api/ws.py
WebSocket route `@router.websocket("/ws/docs/{doc_id}")`:
1. Extracts JWT from query param `token` (verifying JWT + document read/write access via ORM before accepting; otherwise closing with `4001` unauthorized / `4003` forbidden).
2. Hands the socket off to `RoomManager.serve(doc_id, websocket, user, role)`.

---

### Phase 5: React + Vite + TypeScript Frontend

Build a clean, Google Docs-inspired interface with fast feedback, clear save/sync states, and responsive rich-text editing.

#### [NEW] frontend/src/lib/supabase.ts
Initializes `@supabase/supabase-js` client and helper to get the active session access token.

#### [NEW] frontend/src/lib/api.ts
Typed REST API client wrapping `fetch` with automatic `Authorization: Bearer <token>` headers for all `/api/documents` endpoints.

#### [NEW] frontend/src/contexts/AuthContext.tsx
Manages Supabase auth session state (`user`, `session`, `loading`, `signIn`, `signUp`, `signOut`).

#### [NEW] frontend/src/pages/AuthPage.tsx
Clean login / sign-up screen with email + password and display name on sign-up, plus inline error handling.

#### [NEW] frontend/src/pages/DashboardPage.tsx
Document home screen:
- Top navbar with Bugle-Docs branding, search filter, and user menu / sign out.
- **"New Document"** button (creates document via `POST /api/documents` and navigates straight to `/docs/:id`).
- Document cards/list showing title, role badge (`Owner` / `Editor` / `Viewer`), last updated timestamp, content preview, inline rename action, and delete button (for owner).

#### [NEW] frontend/src/components/EditorToolbar.tsx
Clean formatting toolbar wired to the TipTap `Editor` instance:
- Undo / Redo
- Heading selector (`Paragraph`, `H1`, `H2`, `H3`)
- Text formatting (`Bold`, `Italic`, `Underline`, `Strikethrough`, `Inline Code`)
- Lists (`Bullet List`, `Ordered List`, `Blockquote`)
- Alignment (`Left`, `Center`, `Right`)
- Link insertion / removal

#### [NEW] frontend/src/components/ShareModal.tsx
Modal triggered by the **"Share"** button in the editor header:
- Add collaborator by email + role (`editor` / `viewer`).
- View current collaborators and remove access (owner only).

#### [NEW] frontend/src/pages/DocumentEditorPage.tsx
The collaborative editor page (`/docs/:id`):
- **Header bar**:
  - Back to Dashboard link
  - **Editable document title** (Google Docs style: edits inline, saves on blur / Enter via `PATCH /api/documents/{id}`)
  - **Sync & Save status badge** (`Synced & Saved` / `Syncing...` / `Reconnecting...` / `Read-only`)
  - **Active collaborator avatars** (driven by Yjs Awareness)
  - **Explicit "Save" button** (`POST /api/documents/{id}/save` flush) & **"Share" button**
- **Collaborative TipTap Canvas**:
  - Creates `new Y.Doc()` and `new WebsocketProvider(wsBaseUrl, docId, ydoc, { params: { token } })`
  - Configures TipTap v3 with `StarterKit.configure({ undoRedo: false })` (or `history: false` depending on TipTap v3 API — verified against installed `@tiptap/starter-kit@3.35.1`!), `Collaboration.configure({ document: ydoc })`, and `CollaborationCaret.configure({ provider, user: { name, color } })` (from `@tiptap/extension-collaboration-caret`)
  - Respects `viewer` role by setting `editor.setEditable(false)`
  - Cleans up `provider.destroy()` and `ydoc.destroy()` on unmount.

#### [MODIFY] frontend/src/App.tsx
Client-side routing (`/`, `/login`, `/docs/:id`) protected by `AuthContext`.

---

### Phase 6: Verification, Hardening & Documentation

- Write comprehensive backend unit + integration tests using real async SQLAlchemy (`sqlite+aiosqlite`) + `pycrdt.websocket` multi-client CRDT convergence, viewer write-rejection, JWT auth, and persistence flush/reload.
- Write frontend unit/component tests for toolbar, dashboard CRUD, and TypeScript strict type-checking + production build.
- Add `README.md` with clear local setup instructions (Supabase `DATABASE_URL` & Auth setup, `alembic upgrade head`, running backend & frontend).

---

## Verification Plan

### Automated Tests
1. **Backend Tests (`pytest`)**:
   - Command: `cd backend && .venv/bin/pytest -v`
   - Covers:
     - SQLAlchemy ORM models, relationships, cascading deletes, and `DocumentRepository` CRUD/role checks against an async `sqlite+aiosqlite` test DB
     - JWT verification (valid token, expired/invalid token, WS query token rejection)
     - REST document CRUD & authorization (`owner` vs `editor` vs `viewer` vs unauthorized user)
     - Real-time WebSocket CRDT sync: two simulated clients connect to `/ws/docs/{doc_id}`, apply concurrent edits, verify convergence to identical `pycrdt.Doc` state, verify `viewer` edits are blocked, and verify debounced + disconnect persistence saves binary `ydoc_state` via SQLAlchemy and restores it when a fresh room is opened.
2. **Frontend Typecheck, Build & Unit Tests**:
   - Commands:
     - `cd frontend && npm run build` (runs `tsc -b && vite build` cleanly with zero errors)
     - `cd frontend && npm test -- --run` (Vitest tests for API client, auth guards, and editor/dashboard components)

### Manual End-to-End Verification
1. Run `cd backend && .venv/bin/alembic upgrade head` against your Supabase Postgres `DATABASE_URL` and populate `backend/.env` & `frontend/.env`.
2. Start backend (`.venv/bin/uvicorn app.main:app --reload`) and frontend (`npm run dev`).
3. **Single-user flow**:
   - Sign up / sign in -> Create a new document -> Rename it -> Type formatted text (headings, bold, lists) -> Observe `Saved` indicator -> Refresh page and reopen the document from the Dashboard to confirm title and rich-text content persisted in Supabase Postgres.
4. **Multi-user collaborative flow**:
   - Share the document with a second user email (`editor`).
   - Open the document in two browser sessions (e.g., regular + incognito) logged in as User A and User B.
   - Verify live cursor presence, simultaneous typing convergence without overwriting each other, and live read-only enforcement if a user is set to `viewer`.
