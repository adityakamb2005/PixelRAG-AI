from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StorageRef(StrictModel):
    bucket: Literal["documents", "page-images", "retrieval-artifacts"]
    key: str = Field(min_length=1, max_length=1024)

    @field_validator("key")
    @classmethod
    def safe_key(cls, key: str) -> str:
        if "\\" in key or ":" in key or "%" in key or any(part in ("", ".", "..") for part in key.split("/")) or any(ord(c) < 32 for c in key):
            raise ValueError("Storage key must be a canonical relative object key")
        return key


class IndexRef(StrictModel):
    document_id: UUID
    index_version: UUID
    pipeline_fingerprint: str = Field(min_length=1)


class Page(StrictModel):
    id: UUID
    document_id: UUID
    page_number: int = Field(ge=1, le=100)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    image: StorageRef


class BuildRequest(StrictModel):
    owner_id: UUID
    document_id: UUID
    index_version: UUID
    source: StorageRef
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class BuildResponse(StrictModel):
    index: IndexRef
    pages: list[Page] = Field(min_length=1, max_length=100)
    manifest: StorageRef


class RetrieveRequest(StrictModel):
    owner_id: UUID
    indexes: list[IndexRef] = Field(min_length=1, max_length=10)
    query: str = Field(min_length=1, max_length=8000)
    top_k: int = Field(ge=1, le=10)

    @model_validator(mode="after")
    def no_duplicate_indexes(self) -> "RetrieveRequest":
        if len({i.document_id for i in self.indexes}) != len(self.indexes):
            raise ValueError("Document indexes must be unique")
        return self


class RetrievedPage(StrictModel):
    id: UUID
    document_id: UUID
    page_id: UUID
    page_number: int = Field(ge=1, le=100)
    rank: int = Field(ge=1, le=10)
    index_version: UUID
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)
    image: StorageRef
    score: float = Field(allow_inf_nan=False)

    @field_validator("bbox")
    @classmethod
    def valid_bbox(cls, box: list[float] | None) -> list[float] | None:
        if box is not None and (not all(0 <= x <= 1 for x in box) or box[0] >= box[2] or box[1] >= box[3]):
            raise ValueError("Invalid normalized bounding box")
        return box


class RetrieveResponse(StrictModel):
    hits: list[RetrievedPage] = Field(max_length=10)


class HistoryMessage(StrictModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=16000)


class AnswerRequest(StrictModel):
    owner_id: UUID
    question: str = Field(min_length=1, max_length=8000)
    sources: list[RetrievedPage] = Field(max_length=10)
    history: list[HistoryMessage] = Field(max_length=20)


class AnswerResponse(StrictModel):
    content: str = Field(min_length=1, max_length=16000)
    answer_status: Literal["grounded", "insufficient_evidence"]
    citation_ids: list[UUID] = Field(max_length=10)
    model: str
