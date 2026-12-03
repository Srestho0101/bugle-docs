"""REST API endpoints for documents, saving, and collaborator sharing."""

import uuid

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedUser, get_current_user
from app.db.session import get_db
from app.schemas.documents import (
    CollaboratorAdd,
    CollaboratorOut,
    DocumentCreate,
    DocumentDetail,
    DocumentRename,
    DocumentSummary,
    SaveResponse,
)
from app.services.document_repo import DocumentRepository
from app.services.file_importer import MAX_UPLOAD_BYTES, import_uploaded_file

router = APIRouter(prefix="/api/documents", tags=["documents"])


def get_document_repo(session: AsyncSession = Depends(get_db)) -> DocumentRepository:
    """Provide a request-scoped DocumentRepository backed by AsyncSession."""
    return DocumentRepository(session)


@router.get("", response_model=list[DocumentSummary])
async def list_documents(
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> list[DocumentSummary]:
    """List documents owned by or shared with the authenticated user."""
    await repo.ensure_profile(user)
    await repo.session.commit()
    return await repo.list_user_documents(user.id)


@router.post("", response_model=DocumentSummary, status_code=status.HTTP_201_CREATED)
async def create_document(
    payload: DocumentCreate,
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> DocumentSummary:
    """Create a new collaborative document."""
    return await repo.create_document(user, payload.title)


@router.post(
    "/upload",
    response_model=DocumentSummary,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> DocumentSummary:
    """Upload a .txt, .md, or .docx file and convert it into a new editable document."""
    raw_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    imported = import_uploaded_file(
        file.filename,
        raw_bytes,
        title_override=title,
    )
    return await repo.create_document(
        user,
        imported.title,
        ydoc_state=imported.ydoc_state,
        content_preview=imported.content_preview,
    )


@router.get("/{doc_id}", response_model=DocumentDetail)
async def get_document(
    doc_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> DocumentDetail:
    """Fetch document metadata and caller's effective role."""
    return await repo.get_document_detail(doc_id, user.id)


@router.patch("/{doc_id}", response_model=DocumentSummary)
async def rename_document(
    doc_id: uuid.UUID,
    payload: DocumentRename,
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> DocumentSummary:
    """Rename an existing document (owner or editor)."""
    return await repo.rename_document(doc_id, user.id, payload.title)


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    doc_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> Response:
    """Delete a document (owner only)."""
    await repo.delete_document(doc_id, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{doc_id}/save", response_model=SaveResponse)
async def save_document(
    doc_id: uuid.UUID,
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> SaveResponse:
    """Flush active CRDT room state (if loaded) and record save timestamp."""
    room_manager = getattr(request.app.state, "room_manager", None)
    updated_at = await repo.touch_document_saved(doc_id, user.id)
    if room_manager is not None:
        flushed_at = await room_manager.flush_document(doc_id)
        if flushed_at is not None:
            updated_at = flushed_at
    return SaveResponse(document_id=doc_id, saved=True, updated_at=updated_at)


@router.get("/{doc_id}/collaborators", response_model=list[CollaboratorOut])
async def list_collaborators(
    doc_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> list[CollaboratorOut]:
    """List collaborators for a document."""
    return await repo.list_collaborators(doc_id, user.id)


@router.post(
    "/{doc_id}/collaborators",
    response_model=CollaboratorOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_collaborator(
    doc_id: uuid.UUID,
    payload: CollaboratorAdd,
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> CollaboratorOut:
    """Grant or update collaborator access by email (owner only)."""
    return await repo.add_collaborator_by_email(
        doc_id, user.id, payload.email, payload.role
    )


@router.delete(
    "/{doc_id}/collaborators/{target_user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_collaborator(
    doc_id: uuid.UUID,
    target_user_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    repo: DocumentRepository = Depends(get_document_repo),
) -> Response:
    """Revoke collaborator access (owner only)."""
    await repo.remove_collaborator(doc_id, user.id, target_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
