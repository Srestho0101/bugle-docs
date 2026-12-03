# Bugle-Docs

Multi-user collaborative rich-text document platform (Google Docs clone) built with **FastAPI**, **SQLAlchemy 2.0 ORM + Alembic**, **pycrdt / Yjs CRDT WebSockets**, **React + Vite + TypeScript + TipTap v3**, and **Supabase** (Auth & PostgreSQL).

## Architecture

- **Frontend (`frontend/`)**: React 19, Vite, TypeScript, Tailwind CSS, TipTap v3 (`StarterKit` + `Collaboration` + `CollaborationCaret`), `yjs`, `y-websocket`, and `@supabase/supabase-js`.
- **Backend (`backend/`)**: FastAPI REST API (`/api/documents`) and WebSocket sync engine (`/ws/docs/{doc_id}`) powered by `pycrdt.websocket.YRoom`, verifying Supabase Auth JWTs and persisting canonical CRDT state (`ydoc_state`) to Postgres via async SQLAlchemy 2.0 (`asyncpg`).
- **Database (`backend/alembic/` & `supabase/`)**: `profiles`, `documents`, and `document_collaborators` managed via Alembic migrations, with optional Supabase SQL trigger & RLS policies in `supabase/optional_rls_and_trigger.sql`.

## File Upload & Import

From the dashboard, users can upload a file (via the **Upload File** button or drag-and-drop) to convert it directly into a new editable collaborative document (`POST /api/documents/upload`):

- **Supported file types**: `.txt` (UTF-8 plain text), `.md` (CommonMark + strikethrough Markdown), and `.docx` (Microsoft Word).
- **Size limit**: Up to **5 MB** per upload.
- **Preserved formatting**: Headings (H1–H3), paragraphs, bold, italic, underline (`.docx`), strikethrough, inline/fenced code, links (`http://`/`https://`/`mailto:`), blockquotes, and bulleted/numbered lists are converted on the backend into TipTap-compatible `pycrdt` CRDT state and persisted to PostgreSQL immediately.

## Prerequisites

- Python 3.11+ (tested on 3.14)
- Node.js 20+ and npm
- A Supabase project (PostgreSQL connection URI + Auth URL / anon key / JWT secret)

## Setup

### 1. Environment Variables

Copy `.env.example` to `.env` in the repository root (or split into `backend/.env` and `frontend/.env`):

```env
# Backend
DATABASE_URL=postgresql+asyncpg://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_JWT_SECRET=<your-supabase-jwt-secret>
CORS_ORIGINS=http://localhost:5173
PERSIST_DEBOUNCE_SECONDS=2.0

# Frontend
VITE_SUPABASE_URL=https://<project-ref>.supabase.co
VITE_SUPABASE_ANON_KEY=<your-supabase-anon-key>
VITE_API_BASE_URL=http://localhost:8000
VITE_WS_BASE_URL=ws://localhost:8000
```

> **Note**: Both `postgres://` / `postgresql://` and `?pgbouncer=true` Supavisor pooler query params are normalized automatically by the backend, and `statement_cache_size=0` is configured for `asyncpg`.

### 2. Backend Install & Migrations

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/alembic upgrade head
```

(Optional) Run `supabase/optional_rls_and_trigger.sql` in the Supabase SQL Editor if you also want `auth.users` sign-ups to eagerly populate `public.profiles` and enable RLS policies.

### 3. Frontend Install

```bash
cd frontend
npm install
```

## Running Locally

Start the backend:

```bash
cd backend
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Start the frontend:

```bash
cd frontend
npm run dev
```

Open `http://localhost:5173` in your browser.

## Running Automated Tests

Backend tests (SQLAlchemy ORM, Alembic, JWT auth, REST permissions, and real-time WebSocket CRDT sync):

```bash
cd backend && .venv/bin/pytest -v
```

Frontend tests, TypeScript build, and ESLint:

```bash
cd frontend && npm test -- --run && npm run build && npm run lint
```
