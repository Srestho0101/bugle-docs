"""SQLAlchemy 2.0 ORM models for Bugle-Docs."""

from datetime import datetime
import enum
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    LargeBinary,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class CollaboratorRole(str, enum.Enum):
    """Allowed sharing roles for document collaborators."""

    EDITOR = "editor"
    VIEWER = "viewer"


class Base(AsyncAttrs, DeclarativeBase):
    """Declarative base supporting async attribute loading."""


class Profile(Base):
    """User profile synced from Supabase Auth JWT claims or auth trigger."""

    __tablename__ = "profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    avatar_color: Mapped[str] = mapped_column(String(16), nullable=False, default="#3b82f6")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    owned_documents: Mapped[list["Document"]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    collaborations: Mapped[list["DocumentCollaborator"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )


class Document(Base):
    """Collaborative rich-text document with canonical Yjs CRDT binary state."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("profiles.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="Untitled Document"
    )
    ydoc_state: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    content_preview: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        index=True,
        nullable=False,
    )

    owner: Mapped["Profile"] = relationship(back_populates="owned_documents")
    collaborators: Mapped[list["DocumentCollaborator"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
    )


class DocumentCollaborator(Base):
    """Many-to-many access grant linking a user profile to a shared document."""

    __tablename__ = "document_collaborators"

    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("documents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("profiles.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("role in ('editor', 'viewer')", name="ck_collaborator_role"),
    )

    document: Mapped["Document"] = relationship(back_populates="collaborators")
    user: Mapped["Profile"] = relationship(back_populates="collaborations")
