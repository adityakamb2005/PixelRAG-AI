from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TitleInput(Input):
    title: str = Field(min_length=1, max_length=200)


class ConversationInput(Input):
    title: str = Field("New conversation", min_length=1, max_length=200)
    document_ids: list[UUID] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.document_ids)) != len(self.document_ids):
            raise ValueError("Document IDs must be unique")
        return self


class Question(Input):
    content: str = Field(min_length=1, max_length=8000)
    top_k: int = Field(5, ge=1, le=10)


class Document(BaseModel):
    id: UUID
    title: str
    filename: str
    status: Literal[
        "upload_pending", "queued", "processing", "ready", "failed", "deleting"
    ]
    page_count: int | None
    created_at: datetime
    updated_at: datetime
    error_code: str | None


class Job(BaseModel):
    id: UUID
    document_id: UUID
    kind: Literal["ingest", "delete"]
    status: Literal[
        "queued", "rendering", "embedding", "indexing", "completed", "failed"
    ]
    attempt: int
    created_at: datetime
    updated_at: datetime
    error_code: str | None


class Page(BaseModel):
    id: UUID
    document_id: UUID
    page_number: int
    width: int
    height: int


class Conversation(BaseModel):
    id: UUID
    title: str
    document_ids: list[UUID]
    scope_available: bool
    created_at: datetime
    updated_at: datetime


class Citation(BaseModel):
    id: UUID
    document_id: UUID
    page_id: UUID
    page_number: int
    rank: int
    index_version: UUID


class Message(BaseModel):
    id: UUID
    conversation_id: UUID
    role: Literal["user", "assistant"]
    status: Literal["pending", "completed", "failed"]
    content: str | None
    answer_status: Literal["grounded", "insufficient_evidence"] | None
    citations: list[Citation]
    created_at: datetime
    error_code: str | None


class Accepted(BaseModel):
    document: Document
    job: Job


class Turn(BaseModel):
    user_message: Message
    assistant_message: Message


class SignedAsset(BaseModel):
    url: str
    expires_at: datetime
    content_type: str


class DocumentList(BaseModel):
    items: list[Document]
    next_cursor: str | None


class ConversationList(BaseModel):
    items: list[Conversation]
    next_cursor: str | None


class MessageList(BaseModel):
    items: list[Message]
    next_cursor: str | None


class PageList(BaseModel):
    items: list[Page]
