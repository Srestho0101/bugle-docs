"""Tests for SQLAlchemy ORM models, constraints, cascades, and Alembic migrations."""

from pathlib import Path
import asyncio
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import Base, CollaboratorRole, Document, DocumentCollaborator, Profile
from app.db.session import create_engine_from_url


@pytest.fixture
async def db_session(tmp_path: Path):
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'test_orm.db'}"
    engine = create_engine_from_url(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    async with session_maker() as session:
        yield session

    await engine.dispose()


def test_settings_normalizes_postgres_schemes() -> None:
    s1 = Settings(database_url="postgres://user:pass@host:5432/db", _env_file=None)
    s2 = Settings(database_url="postgresql://user:pass@host:5432/db", _env_file=None)
    assert s1.database_url == "postgresql+asyncpg://user:pass@host:5432/db"
    assert s2.database_url == "postgresql+asyncpg://user:pass@host:5432/db"


def test_create_engine_strips_pgbouncer_query_param() -> None:
    engine = create_engine_from_url(
        "postgresql+asyncpg://user:pass@aws-0-region.pooler.supabase.com:6543/postgres?pgbouncer=true"
    )
    assert "pgbouncer" not in engine.url.query


async def test_orm_crud_binary_state_and_cascade_delete(db_session: AsyncSession) -> None:
    owner = Profile(id=uuid.uuid4(), email="owner@example.com", display_name="Owner")
    editor = Profile(id=uuid.uuid4(), email="editor@example.com", display_name="Editor")
    db_session.add_all([owner, editor])
    await db_session.flush()

    doc = Document(
        owner_id=owner.id,
        title="Design Spec",
        ydoc_state=b"\x01\x02\x03crdt",
        content_preview="Hello world",
    )
    db_session.add(doc)
    await db_session.flush()

    collab = DocumentCollaborator(
        document_id=doc.id,
        user_id=editor.id,
        role=CollaboratorRole.EDITOR.value,
    )
    db_session.add(collab)
    await db_session.commit()

    fetched = await db_session.get(Document, doc.id)
    assert fetched is not None
    assert fetched.title == "Design Spec"
    assert fetched.ydoc_state == b"\x01\x02\x03crdt"

    await db_session.delete(fetched)
    await db_session.commit()

    remaining_collabs = (
        await db_session.execute(
            select(DocumentCollaborator).where(DocumentCollaborator.document_id == doc.id)
        )
    ).scalars().all()
    assert remaining_collabs == []


async def test_collaborator_role_check_constraint(db_session: AsyncSession) -> None:
    owner = Profile(id=uuid.uuid4(), email="a@example.com", display_name="A")
    guest = Profile(id=uuid.uuid4(), email="b@example.com", display_name="B")
    db_session.add_all([owner, guest])
    await db_session.flush()

    doc = Document(owner_id=owner.id, title="Doc")
    db_session.add(doc)
    await db_session.flush()

    bad_collab = DocumentCollaborator(document_id=doc.id, user_id=guest.id, role="admin")
    db_session.add(bad_collab)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_alembic_upgrade_head_creates_expected_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "alembic_test.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    engine = create_engine_from_url(db_url)
    async with engine.connect() as conn:
        tables = await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
    await engine.dispose()

    assert {"profiles", "documents", "document_collaborators", "alembic_version"}.issubset(
        set(tables)
    )
