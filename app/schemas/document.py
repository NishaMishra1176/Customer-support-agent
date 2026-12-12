"""
Pydantic schemas for RAG document ingestion, listing, deletion, and semantic search.
"""

from datetime import datetime
from pydantic import BaseModel, Field


class DocumentResponse(BaseModel):
    """Metadata returned for an ingested knowledge-base document."""

    id: int
    filename: str
    file_type: str
    file_hash: str
    title: str | None = None
    category: str | None = None
    chunk_count: int
    storage_backend: str | None = None
    collection_name: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class DocumentListResponse(BaseModel):
    """List of ingested documents along with active Qdrant vector-store details."""

    total: int
    storage_backend: str
    collection_name: str
    documents: list[DocumentResponse]


class DocumentSearchRequest(BaseModel):
    """Request schema for testing raw semantic retrieval against the knowledge base."""

    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=4, ge=1, le=20)
    score_threshold: float | None = Field(default=None, ge=0.0, le=1.0)


class DocumentSearchHit(BaseModel):
    """Single retrieved policy chunk returned from Qdrant similarity search."""

    document_id: int | None = None
    filename: str
    title: str | None = None
    category: str | None = None
    section: str | None = None
    page: int | None = None
    chunk_index: int | None = None
    score: float
    text: str


class DocumentSearchResponse(BaseModel):
    """Response schema for raw vector search results."""

    query: str
    storage_backend: str
    collection_name: str
    hits: list[DocumentSearchHit]
