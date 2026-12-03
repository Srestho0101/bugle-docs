"""Pydantic v2 schemas for document CRUD, saving, and collaborator sharing."""

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.models import CollaboratorRole

EffectiveRole = Literal["owner", "editor", "viewer"]


def _normalize_title(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Document title cannot be empty")
    return cleaned[:255]


class DocumentCreate(BaseModel):
    """Payload to create a new document."""

    title: str = Field(default="Untitled Document", max_length=255)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _normalize_title(value)


class DocumentRename(BaseModel):
    """Payload to rename an existing document."""

    title: str = Field(min_length=1, max_length=255)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _normalize_title(value)


class DocumentSummary(BaseModel):
    """Document metadata returned in list and detail endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    content_preview: str
    role: EffectiveRole
    created_at: datetime
    updated_at: datetime


class DocumentDetail(DocumentSummary):
    """Extended document metadata including owner information."""

    owner_email: str
    owner_display_name: str


class CollaboratorAdd(BaseModel):
    """Payload to share a document with another user by email."""

    email: str = Field(min_length=3, max_length=320)
    role: CollaboratorRole = CollaboratorRole.EDITOR

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
            raise ValueError("Invalid email address")
        return cleaned


class CollaboratorOut(BaseModel):
    """Collaborator entry returned when listing or adding document access."""

    user_id: uuid.UUID
    email: str
    display_name: str
    avatar_color: str
    role: CollaboratorRole
    created_at: datetime


class SaveResponse(BaseModel):
    """Response returned after flushing/saving a document."""

    document_id: uuid.UUID
    saved: bool
    updated_at: datetime
