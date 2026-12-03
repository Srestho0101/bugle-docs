"""SQLAlchemy ORM repository for documents, profiles, and collaborator sharing."""

from datetime import datetime, timezone
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import AuthenticatedUser
from app.db.models import CollaboratorRole, Document, DocumentCollaborator, Profile
from app.schemas.documents import (
    CollaboratorOut,
    DocumentDetail,
    DocumentSummary,
    EffectiveRole,
)

_AVATAR_PALETTE = (
    "#2563eb",
    "#7c3aed",
    "#db2777",
    "#ea580c",
    "#059669",
    "#0891b2",
    "#4f46e5",
    "#d97706",
)


def _pick_avatar_color(user_id: uuid.UUID) -> str:
    return _AVATAR_PALETTE[user_id.int % len(_AVATAR_PALETTE)]


def _to_summary(doc: Document, role: EffectiveRole) -> DocumentSummary:
    return DocumentSummary(
        id=doc.id,
        owner_id=doc.owner_id,
        title=doc.title,
        content_preview=doc.content_preview,
        role=role,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


class DocumentRepository:
    """Async ORM repository encapsulating document CRUD, sharing, and CRDT state storage."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def ensure_profile(self, user: AuthenticatedUser) -> Profile:
        """Create or sync a Profile row from verified JWT user claims."""
        profile = await self.session.get(Profile, user.id)
        email = user.email or f"{user.id}@placeholder.local"
        if profile is None:
            profile = Profile(
                id=user.id,
                email=email,
                display_name=user.display_name,
                avatar_color=_pick_avatar_color(user.id),
            )
            self.session.add(profile)
            await self.session.flush()
            return profile

        updated = False
        if user.email and profile.email != user.email:
            profile.email = user.email
            updated = True
        if user.display_name and profile.display_name != user.display_name:
            profile.display_name = user.display_name
            updated = True
        if updated:
            await self.session.flush()
        return profile

    async def list_user_documents(self, user_id: uuid.UUID) -> list[DocumentSummary]:
        """List all documents owned by or shared with the given user, newest first."""
        stmt = (
            select(Document, DocumentCollaborator.role)
            .outerjoin(
                DocumentCollaborator,
                and_(
                    DocumentCollaborator.document_id == Document.id,
                    DocumentCollaborator.user_id == user_id,
                ),
            )
            .where(
                or_(
                    Document.owner_id == user_id,
                    DocumentCollaborator.user_id == user_id,
                )
            )
            .order_by(Document.updated_at.desc())
        )
        rows = (await self.session.execute(stmt)).all()
        summaries: list[DocumentSummary] = []
        for doc, collab_role in rows:
            role: EffectiveRole = (
                "owner" if doc.owner_id == user_id else collab_role  # type: ignore[assignment]
            )
            summaries.append(_to_summary(doc, role))
        return summaries

    async def create_document(
        self,
        user: AuthenticatedUser,
        title: str,
        *,
        ydoc_state: bytes | None = None,
        content_preview: str = "",
    ) -> DocumentSummary:
        """Create a new document owned by the authenticated user."""
        await self.ensure_profile(user)
        doc = Document(
            owner_id=user.id,
            title=title,
            ydoc_state=ydoc_state,
            content_preview=content_preview[:500],
        )
        self.session.add(doc)
        await self.session.commit()
        await self.session.refresh(doc)
        return _to_summary(doc, "owner")

    async def get_document_with_role(
        self, doc_id: uuid.UUID, user_id: uuid.UUID
    ) -> tuple[Document, EffectiveRole]:
        """Load a document and resolve the caller's effective role, raising 404 or 403."""
        stmt = (
            select(Document)
            .options(selectinload(Document.owner))
            .where(Document.id == doc_id)
        )
        doc = (await self.session.execute(stmt)).scalar_one_or_none()
        if doc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document not found",
            )

        if doc.owner_id == user_id:
            return doc, "owner"

        collab = await self.session.get(DocumentCollaborator, (doc_id, user_id))
        if collab is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have access to this document",
            )
        return doc, collab.role  # type: ignore[return-value]

    async def get_document_detail(
        self, doc_id: uuid.UUID, user_id: uuid.UUID
    ) -> DocumentDetail:
        """Return full document metadata including owner details and caller role."""
        doc, role = await self.get_document_with_role(doc_id, user_id)
        return DocumentDetail(
            id=doc.id,
            owner_id=doc.owner_id,
            title=doc.title,
            content_preview=doc.content_preview,
            role=role,
            created_at=doc.created_at,
            updated_at=doc.updated_at,
            owner_email=doc.owner.email,
            owner_display_name=doc.owner.display_name,
        )

    async def rename_document(
        self, doc_id: uuid.UUID, user_id: uuid.UUID, title: str
    ) -> DocumentSummary:
        """Rename a document (requires owner or editor role)."""
        doc, role = await self.get_document_with_role(doc_id, user_id)
        if role not in ("owner", "editor"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Viewers cannot rename documents",
            )
        doc.title = title
        doc.updated_at = datetime.now(timezone.utc)
        await self.session.commit()
        await self.session.refresh(doc)
        return _to_summary(doc, role)

    async def delete_document(self, doc_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Delete a document (owner only)."""
        doc, role = await self.get_document_with_role(doc_id, user_id)
        if role != "owner":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the document owner can delete this document",
            )
        await self.session.delete(doc)
        await self.session.commit()

    async def touch_document_saved(
        self, doc_id: uuid.UUID, user_id: uuid.UUID
    ) -> datetime:
        """Verify write access and bump updated_at when explicitly saved."""
        doc, role = await self.get_document_with_role(doc_id, user_id)
        if role not in ("owner", "editor"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Viewers cannot save changes to this document",
            )
        doc.updated_at = datetime.now(timezone.utc)
        await self.session.commit()
        await self.session.refresh(doc)
        return doc.updated_at

    async def load_ydoc_state(self, doc_id: uuid.UUID) -> bytes | None:
        """Fetch raw Yjs CRDT state bytes for a document."""
        stmt = select(Document.ydoc_state).where(Document.id == doc_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def save_ydoc_state(
        self, doc_id: uuid.UUID, state_bytes: bytes, content_preview: str
    ) -> datetime | None:
        """Persist Yjs CRDT state bytes and plain-text preview for a document."""
        doc = await self.session.get(Document, doc_id)
        if doc is None:
            return None
        doc.ydoc_state = state_bytes
        doc.content_preview = content_preview[:500]
        doc.updated_at = datetime.now(timezone.utc)
        await self.session.commit()
        await self.session.refresh(doc)
        return doc.updated_at

    async def list_collaborators(
        self, doc_id: uuid.UUID, user_id: uuid.UUID
    ) -> list[CollaboratorOut]:
        """List all collaborators for a document (visible to owner and collaborators)."""
        await self.get_document_with_role(doc_id, user_id)
        stmt = (
            select(DocumentCollaborator, Profile)
            .join(Profile, Profile.id == DocumentCollaborator.user_id)
            .where(DocumentCollaborator.document_id == doc_id)
            .order_by(DocumentCollaborator.created_at.asc())
        )
        rows = (await self.session.execute(stmt)).all()
        return [
            CollaboratorOut(
                user_id=profile.id,
                email=profile.email,
                display_name=profile.display_name,
                avatar_color=profile.avatar_color,
                role=CollaboratorRole(collab.role),
                created_at=collab.created_at,
            )
            for collab, profile in rows
        ]

    async def add_collaborator_by_email(
        self,
        doc_id: uuid.UUID,
        owner_id: uuid.UUID,
        email: str,
        role: CollaboratorRole,
    ) -> CollaboratorOut:
        """Share a document with an existing user by email (owner only)."""
        doc, caller_role = await self.get_document_with_role(doc_id, owner_id)
        if caller_role != "owner":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the document owner can manage collaborators",
            )

        target = (
            await self.session.execute(
                select(Profile).where(Profile.email == email.strip().lower())
            )
        ).scalar_one_or_none()
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No registered user found with that email",
            )
        if target.id == doc.owner_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Document owner already has full access",
            )

        existing = await self.session.get(DocumentCollaborator, (doc_id, target.id))
        if existing is None:
            existing = DocumentCollaborator(
                document_id=doc_id,
                user_id=target.id,
                role=role.value,
            )
            self.session.add(existing)
        else:
            existing.role = role.value

        await self.session.commit()
        await self.session.refresh(existing)
        return CollaboratorOut(
            user_id=target.id,
            email=target.email,
            display_name=target.display_name,
            avatar_color=target.avatar_color,
            role=CollaboratorRole(existing.role),
            created_at=existing.created_at,
        )

    async def remove_collaborator(
        self, doc_id: uuid.UUID, owner_id: uuid.UUID, target_user_id: uuid.UUID
    ) -> None:
        """Revoke collaborator access to a document (owner only)."""
        _, caller_role = await self.get_document_with_role(doc_id, owner_id)
        if caller_role != "owner":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the document owner can remove collaborators",
            )

        collab = await self.session.get(DocumentCollaborator, (doc_id, target_user_id))
        if collab is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Collaborator not found",
            )
        await self.session.delete(collab)
        await self.session.commit()
