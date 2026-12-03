# Bugle-Docs — Complete Execution Plan

## Goal Description
Build **Bugle-Docs**, a multi-user collaborative rich-text document platform (Google Docs clone) with:
- **Frontend**: React + Vite + TypeScript + Tailwind CSS, powered by **TipTap (ProseMirror)** and **Yjs** (`y-websocket`) for rich-text editing, conflict-free collaborative edits, and live multi-user cursors/presence.
- **Backend**: **FastAPI** providing authenticated REST APIs for document lifecycle/sharing and an async **WebSocket** server using **`pycrdt`** / **`pycrdt-websocket`** for real-time CRDT synchronization and debounced persistence.
- **Database & Auth**: **Supabase** (Supabase Auth for user sign-up/login & JWTs, Supabase Postgres with Row-Level Security for documents, collaborators, and lossless `ydoc_state` binary persistence).

Core user flows covered in this execution plan:
1. Sign up / Sign in via Supabase Auth.
2. View dashboard of owned and shared documents.
3. Create a new document, rename a document inline or from the dashboard, delete owned documents, and share with other users (`editor` / `viewer` roles).
4. Edit rich-text content in the browser (headings, bold/italic/underline/strike, lists, blockquotes, code blocks, links, text alignment, undo/redo) with real-time multi-user collaboration, live cursors, and clear save status (`Saving...` / `Saved`).
5. Persist document CRDT state reliably to Supabase so documents can be closed and reopened with full fidelity.

---

## User Review Required

> [!IMPORTANT]
> **Supabase Project & Credentials Needed Before Execution**
> During implementation, we will need a Supabase project URL, `anon` key, `service_role` key (for backend persistence/admin operations), and JWT Secret / JWKS endpoint in `.env` files. For automated local tests, we will mock/stub Supabase or run against a test schema, while live integration verification will require your Supabase credentials.

> [!NOTE]
> **Python 3.14 Compatibility Check**
> This machine runs **Python 3.14.10** and **Node v26.13.1**. At the start of Phase 1, we will verify wheel availability for `pycrdt`, `pycrdt-websocket`, `fastapi`, `pydantic`, and `supabase` on Python 3.14 (using a virtual environment), and adjust pinned versions if any package lacks a 3.14 wheel.

> [!IMPORTANT]
> **CRDT Persistence Strategy**
> Rather than storing only HTML/JSON (which loses CRDT history and breaks concurrent merges after server restarts), each document's canonical state is stored as Yjs binary state (`ydoc_state BYTEA` / base64-encoded in Postgres) synced via `pycrdt`. FastAPI debounces writes to Supabase (every ~2s after edits and immediately when the last collaborator disconnects) and updates `updated_at` and a plain-text `content_preview`.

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
        AUTH --> REST
        AUTH --> WS
        WS --> ROOMS --> PERSIST
    end

    subgraph Supabase["Supabase Cloud"]
        SBAUTH["Supabase Auth"]
        PG["Postgres (profiles, documents, collaborators)"]
    end

    SBJS <-->|"Sign in / JWT"| SBAUTH
    UI -->|"Bearer JWT"| REST
    WSC <-->|"Binary Yjs Sync + Awareness (?token=JWT)"| WS
    AUTH -.->|"Verify JWT"| SBAUTH
    REST <-->|"CRUD & Sharing"| PG
    PERSIST <-->|"Load/Save ydoc_state"| PG
```

---

## Proposed Changes

The implementation is organized into **6 sequential execution phases**.

---

### Phase 1: Repository & Toolchain Scaffolding

Initialize the monorepo layout with separate `backend/` and `frontend/` directories, environment templates, and development scripts.

#### [NEW] .gitignore
Ignore `.venv/`, `node_modules/`, `.env`, `dist/`, `__pycache__/`, `.pytest_cache/`.

#### [NEW] .env.example
Document required variables for both backend and frontend:
- Backend: `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, `CORS_ORIGINS`, `PERSIST_DEBOUNCE_SECONDS`
- Frontend: `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, `VITE_API_BASE_URL`, `VITE_WS_BASE_URL`

#### [NEW] backend/pyproject.toml
Python project configuration & dependencies:
- `fastapi>=0.115.0`, `uvicorn[standard]>=0.32.0`, `pydantic-settings>=2.6.0`
- `pycrdt>=0.10.0`, `pycrdt-websocket>=0.15.0`
- `supabase>=2.10.0`, `PyJWT[crypto]>=2.9.0`, `httpx>=0.27.0`
- Dev/test: `pytest>=8.3.0`, `pytest-asyncio>=0.24.0`, `websockets>=13.0`

#### [NEW] frontend/package.json
Scaffolded via `npm create vite@latest` (React + TypeScript) plus:
- `tailwindcss`, `@tailwindcss/vite` (or PostCSS config)
- `@tiptap/react`, `@tiptap/pm`, `@tiptap/starter-kit`, `@tiptap/extension-underline`, `@tiptap/extension-link`, `@tiptap/extension-text-align`, `@tiptap/extension-placeholder`, `@tiptap/extension-collaboration`, `@tiptap/extension-collaboration-cursor`
- `yjs`, `y-websocket`, `@supabase/supabase-js`, `lucide-react`
- Dev/test: `vitest`, `@testing-library/react`, `@testing-library/jest-dom`

---

### Phase 2: Supabase Database Schema & Row-Level Security (RLS)

Define the Postgres schema, automatic profile provisioning trigger, `updated_at` trigger, and RLS policies.

#### [NEW] supabase/migrations/001_initial_schema.sql
Core tables and policies:
```sql
-- 1. User profiles mirrored from auth.users for collaborator lookup & cursor names
create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  email text unique not null,
  display_name text not null,
  avatar_color text not null default '#3b82f6',
  created_at timestamptz not null default now()
);

-- 2. Documents table storing metadata + canonical Yjs CRDT binary state (base64 or bytea)
create table public.documents (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.profiles(id) on delete cascade,
  title text not null default 'Untitled Document',
  ydoc_state bytea,
  content_preview text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 3. Collaborators / access control
create table public.document_collaborators (
  document_id uuid not null references public.documents(id) on delete cascade,
  user_id uuid not null references public.profiles(id) on delete cascade,
  role text not null check (role in ('editor', 'viewer')),
  created_at timestamptz not null default now(),
  primary key (document_id, user_id)
);

create index idx_documents_owner on public.documents(owner_id);
create index idx_documents_updated on public.documents(updated_at desc);
create index idx_collab_user on public.document_collaborators(user_id);
```
- **Auth trigger**: `handle_new_user()` inserts a row into `public.profiles` whenever a user signs up in `auth.users`.
- **RLS**: Enable RLS on `profiles`, `documents`, and `document_collaborators`:
  - `profiles`: readable by authenticated users (for sharing by email); writable only by `auth.uid() = id`.
  - `documents`: `SELECT` allowed if `owner_id = auth.uid()` or exists in `document_collaborators`; `INSERT`/`DELETE` allowed for `owner_id = auth.uid()`; `UPDATE` allowed for owner or `editor` collaborator.
  - `document_collaborators`: managed by document owner; readable by owner and the collaborator themselves.

---

### Phase 3: FastAPI Backend — Auth, Config & Document REST API

Build the modular FastAPI application under `backend/app/`.

#### [NEW] backend/app/core/config.py
`pydantic-settings` `Settings` class loading Supabase URL, keys, JWT config, CORS origins, and persistence debounce interval.

#### [NEW] backend/app/core/auth.py
JWT verification dependency (`get_current_user`) and WebSocket token verifier (`verify_ws_token`):
- Validates Supabase JWTs (`Authorization: Bearer <token>` for REST, `?token=<token>` for WebSocket) using `PyJWT` (supports both HS256 secret and RS256/ES256 JWKS from `{SUPABASE_URL}/auth/v1/.well-known/jwks.json`).
- Returns an `AuthenticatedUser(id, email, display_name)`.

#### [NEW] backend/app/services/supabase_repo.py
Repository layer encapsulating all Supabase Postgres operations (using an abstract protocol/interface so unit tests can substitute an in-memory repository):
- `list_user_documents(user_id)` -> owned + shared docs with user's effective role (`owner` / `editor` / `viewer`)
- `create_document(owner_id, title)` -> creates empty document (optionally initialized with empty `ydoc_state`)
- `get_document_with_role(doc_id, user_id)` -> checks ownership or collaborator role, returns metadata + role (`403` / `404` otherwise)
- `rename_document(doc_id, user_id, title)` -> updates `title` & `updated_at` (owner or editor)
- `delete_document(doc_id, user_id)` -> owner-only deletion
- `load_ydoc_state(doc_id)` / `save_ydoc_state(doc_id, state_bytes, content_preview)`
- `list_collaborators(doc_id, user_id)` / `add_collaborator_by_email(doc_id, owner_id, email, role)` / `remove_collaborator(doc_id, owner_id, target_user_id)`

#### [NEW] backend/app/api/documents.py
REST endpoints under `/api/documents`:
- `GET /api/documents` — list documents accessible to the user
- `POST /api/documents` — create a new document (`{ "title": "..." }`)
- `GET /api/documents/{doc_id}` — fetch document metadata & user's role
- `PATCH /api/documents/{doc_id}` — rename document (`{ "title": "..." }`)
- `DELETE /api/documents/{doc_id}` — delete document (owner only)
- `GET /api/documents/{doc_id}/collaborators` — list collaborators
- `POST /api/documents/{doc_id}/collaborators` — share via email + role (`editor` | `viewer`)
- `DELETE /api/documents/{doc_id}/collaborators/{target_user_id}` — revoke access

#### [NEW] backend/app/main.py
FastAPI app factory with CORS middleware, `/health` endpoint, REST router, WebSocket router, and graceful lifespan shutdown (flushing all active CRDT rooms to Supabase before exit).

---

### Phase 4: FastAPI Real-Time Collaboration Engine (`pycrdt` + WebSockets)

Implement the Yjs-compatible WebSocket sync server and debounced Postgres persistence.

#### [NEW] backend/app/realtime/room_manager.py
Manages active `DocumentRoom` instances in memory keyed by `doc_id`:
- **Room Hydration**: On first client join for `doc_id`, acquires an async per-room lock, loads `ydoc_state` bytes from `supabase_repo.load_ydoc_state(doc_id)`, and applies them via `pycrdt.apply_update` (or `Doc().apply_update`) into the room's `pycrdt.Doc`.
- **y-websocket Binary Protocol**: Integrates `pycrdt-websocket` (`YRoom` / protocol handlers) over FastAPI `WebSocket` adapter (`FastAPIWebsocketAdapter` implementing `path`, `send`, `recv`) so JS `y-websocket` `WebsocketProvider` connects out of the box with zero custom protocol bugs:
  - Handles `SyncStep1`, `SyncStep2`, `SyncUpdate` (`msg_type = 0`), and `Awareness` (`msg_type = 1`).
  - **Role Enforcement**: If the authenticated user has role `viewer`, reject incoming Yjs document mutation frames (`SyncUpdate` / `SyncStep2` edits) while still allowing `SyncStep1` reads and `Awareness` presence updates.
- **Debounced Persistence & Eviction**:
  - Subscribes to `ydoc` updates; schedules a debounced async flush (`PERSIST_DEBOUNCE_SECONDS = 2.0`) that encodes full state (`doc.get_update()`) and extracts plain-text preview from the TipTap `XmlFragment("default")` to persist to Supabase.
  - When the last client disconnects from a room, cancels pending debounce, immediately flushes final state to Supabase, and evicts the room from memory.
  - Also exposes a REST/WS flush or `POST /api/documents/{doc_id}/save` fallback if the user clicks an explicit "Save" button (or to force-flush immediately).

#### [NEW] backend/app/api/ws.py
WebSocket route `@router.websocket("/ws/docs/{doc_id}")`:
1. Extracts JWT from query param `token` (and accepts connection only after verifying JWT + document read/write access; otherwise closes with `4001` unauthorized / `4003` forbidden).
2. Hands the socket off to `RoomManager.serve(doc_id, websocket, user, role)`.

---

### Phase 5: React + Vite + TypeScript Frontend

Build a clean, Google Docs-inspired interface with fast feedback, clear save/sync states, and responsive rich-text editing.

#### [NEW] frontend/src/lib/supabase.ts
Initializes the `@supabase/supabase-js` client and helper to get the active session access token.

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
  - **Explicit "Save" button** (triggers immediate state flush / confirms saved) & **"Share" button**
- **Collaborative TipTap Canvas**:
  - Creates `new Y.Doc()` and `new WebsocketProvider(wsBaseUrl, docId, ydoc, { params: { token } })`
  - Configures TipTap with `StarterKit.configure({ history: false })` (critical: Yjs Collaboration extension provides collaborative undo/redo, so ProseMirror's built-in history must be disabled), `Collaboration.configure({ document: ydoc })`, and `CollaborationCursor.configure({ provider, user: { name, color } })`
  - Respects `viewer` role by setting `editor.setEditable(false)`
  - Cleans up `provider.destroy()` and `ydoc.destroy()` on unmount.

#### [NEW] frontend/src/App.tsx
Client-side routing (`/`, `/login`, `/docs/:id`) protected by `AuthContext`.

---

### Phase 6: Verification, Hardening & Documentation

- Write comprehensive backend unit + integration tests (mocking Supabase repo while testing real `pycrdt-websocket` multi-client CRDT convergence, viewer write-rejection, auth, and persistence flush).
- Write frontend unit/component tests for toolbar, dashboard CRUD, and TypeScript strict type-checking + production build.
- Add `README.md` with clear local setup instructions (Supabase migration steps, `.env` setup, running backend & frontend).

---

## Verification Plan

### Automated Tests
1. **Backend Tests (`pytest`)**:
   - Command: `cd backend && .venv/bin/pytest -v`
   - Covers:
     - JWT verification (valid token, expired/invalid token, WS query token rejection)
     - REST document CRUD & authorization (`owner` vs `editor` vs `viewer` vs unauthorized user)
     - Real-time WebSocket CRDT sync: two simulated clients connect to `/ws/docs/{doc_id}`, apply concurrent edits, verify convergence to identical `pycrdt.Doc` state, verify `viewer` edits are blocked, and verify debounced + disconnect persistence saves binary `ydoc_state` and restores it when a fresh room is opened.
2. **Frontend Typecheck, Build & Unit Tests**:
   - Commands:
     - `cd frontend && npm run build` (runs `tsc` + `vite build` cleanly with zero errors)
     - `cd frontend && npm test -- --run` (Vitest tests for API client, auth guards, and editor/dashboard components)

### Manual End-to-End Verification
1. Apply `supabase/migrations/001_initial_schema.sql` to your Supabase project and populate `backend/.env` & `frontend/.env`.
2. Start backend (`uvicorn app.main:app --reload`) and frontend (`npm run dev`).
3. **Single-user flow**:
   - Sign up / sign in -> Create a new document -> Rename it -> Type formatted text (headings, bold, lists) -> Observe `Saved` indicator -> Refresh page and reopen the document from the Dashboard to confirm title and rich-text content persisted in Supabase.
4. **Multi-user collaborative flow**:
   - Share the document with a second user email (`editor`).
   - Open the document in two browser sessions (e.g., regular + incognito) logged in as User A and User B.
   - Verify live cursor presence, simultaneous typing convergence without overwriting each other, and live read-only enforcement if a user is set to `viewer`.
