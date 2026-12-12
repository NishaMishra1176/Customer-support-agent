"""
Document Management & RAG Ingestion Router.
Supports dynamic upload of PDF, Word (.docx), TXT, and Markdown (.md) documents
into Qdrant vector storage, listing, semantic search testing, and deletion.
"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.document import PolicyDocument
from app.models.user import User
from app.schemas.document import (
    DocumentListResponse,
    DocumentResponse,
    DocumentSearchRequest,
    DocumentSearchResponse,
)
from app.services.auth_dependency import get_current_user
from app.services.rag_service import rag_service

router = APIRouter()

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB


@router.post(
    "/upload",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and index a policy document (PDF, DOCX, TXT, MD)",
    responses={
        201: {"description": "Document parsed, chunked, embedded, and indexed in Qdrant."},
        400: {"description": "Unsupported file type."},
        401: {"description": "Missing or invalid JWT token."},
        409: {"description": "Duplicate document content already indexed."},
        413: {"description": "Uploaded file exceeds 15 MB limit."},
        422: {"description": "File is empty or unreadable."},
    },
)
async def upload_document(
    file: UploadFile = File(..., description="Policy or FAQ document (.pdf, .docx, .txt, .md)"),
    title: str | None = Form(default=None, description="Optional human-readable document title"),
    category: str | None = Form(default="policy", description="Optional category tag (e.g., policy, claims, faq)"),
    replace_existing: bool = Form(default=False, description="Re-index if identical file hash already exists"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Dynamically ingests an uploaded policy/knowledge document into the RAG vector store:
    1. Extracts text & clause headings from PDF, DOCX, TXT, or MD
    2. Splits into overlapping chunks
    3. Generates Gemini embeddings (GEMINI_EMBEDDING_MODEL)
    4. Stores vectors & metadata in Qdrant and tracks document metadata in MySQL
    """
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Uploaded file exceeds the maximum allowed size of 15 MB.",
        )

    doc = rag_service.ingest_document(
        db=db,
        filename=file.filename or "uploaded_document.txt",
        data=data,
        title=title,
        category=category,
        uploaded_by=current_user.id,
        replace_existing=replace_existing,
    )

    return DocumentResponse(
        id=doc.id,
        filename=doc.filename,
        file_type=doc.file_type,
        file_hash=doc.file_hash,
        title=doc.title,
        category=doc.category,
        chunk_count=doc.chunk_count,
        storage_backend=rag_service.storage_backend,
        collection_name=settings.QDRANT_COLLECTION_NAME,
        created_at=doc.created_at,
    )


@router.get(
    "",
    response_model=DocumentListResponse,
    status_code=status.HTTP_200_OK,
    summary="List all indexed knowledge-base documents",
)
def list_documents(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Returns all ingested documents stored in MySQL and active Qdrant collection info."""
    docs = db.query(PolicyDocument).order_by(PolicyDocument.created_at.desc()).all()
    if rag_service.storage_backend == "uninitialized" and docs:
        try:
            rag_service.get_qdrant_client()
        except Exception:
            pass

    items = [
        DocumentResponse(
            id=d.id,
            filename=d.filename,
            file_type=d.file_type,
            file_hash=d.file_hash,
            title=d.title,
            category=d.category,
            chunk_count=d.chunk_count,
            storage_backend=rag_service.storage_backend,
            collection_name=settings.QDRANT_COLLECTION_NAME,
            created_at=d.created_at,
        )
        for d in docs
    ]
    return DocumentListResponse(
        total=len(items),
        storage_backend=rag_service.storage_backend,
        collection_name=settings.QDRANT_COLLECTION_NAME,
        documents=items,
    )


@router.post(
    "/search",
    response_model=DocumentSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Test semantic retrieval against indexed policy documents",
)
def search_documents(
    payload: DocumentSearchRequest,
    current_user: User = Depends(get_current_user),
):
    """Runs vector similarity search against Qdrant and returns matching chunks and scores."""
    hits = rag_service.retrieve(
        query=payload.query,
        top_k=payload.top_k,
        score_threshold=payload.score_threshold,
    )
    return DocumentSearchResponse(
        query=payload.query,
        storage_backend=rag_service.storage_backend,
        collection_name=settings.QDRANT_COLLECTION_NAME,
        hits=hits,
    )


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_200_OK,
    summary="Delete an indexed document and its Qdrant vectors",
)
def delete_document(
    document_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Removes a document's vectors from Qdrant and deletes its metadata record from MySQL."""
    rag_service.delete_document(db=db, document_id=document_id)
    return {
        "status": "success",
        "message": f"Document {document_id} and its vector embeddings were deleted.",
    }
