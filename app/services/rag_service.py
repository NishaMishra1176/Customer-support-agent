"""
Retrieval-Augmented Generation (RAG) service powered by Qdrant and Google Gemini embeddings.
Handles document ingestion (PDF, DOCX, TXT, MD), vector indexing, semantic retrieval,
and document lifecycle management.
"""

import hashlib
import logging
import uuid
from pathlib import Path
from fastapi import HTTPException, status
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)
from sqlalchemy.orm import Session

from app.config import settings
from app.models.document import PolicyDocument
from app.services.ai_service import ai_service
from app.services.document_parser import chunk_segments, extract_segments

logger = logging.getLogger(__name__)


class RAGService:
    """
    Manages vector indexing and semantic search against Qdrant using Gemini embeddings.
    Automatically supports Qdrant Cloud with a resilient local persistent fallback.
    """

    def __init__(self):
        self._qdrant_client: QdrantClient | None = None
        self._storage_backend: str = "uninitialized"

    @property
    def storage_backend(self) -> str:
        """Returns active vector backend ('cloud', 'local', or 'uninitialized')."""
        return self._storage_backend

    def get_qdrant_client(self) -> QdrantClient:
        """
        Lazily initializes and caches the QdrantClient instance.
        Uses QDRANT_URL when reachable; in 'auto' mode falls back to local persistent
        Qdrant storage if the cloud cluster cannot be reached.
        """
        if self._qdrant_client is not None:
            return self._qdrant_client

        mode = settings.QDRANT_STORAGE_MODE
        qdrant_url = settings.QDRANT_URL

        if mode != "local" and qdrant_url:
            try:
                cloud_client = QdrantClient(
                    url=qdrant_url,
                    api_key=settings.QDRANT_API_KEY or None,
                    timeout=5,
                    check_compatibility=False,
                )
                cloud_client.get_collections()
                self._qdrant_client = cloud_client
                self._storage_backend = "cloud"
                logger.info("Connected to Qdrant Cloud at %s", qdrant_url)
                return self._qdrant_client
            except Exception as exc:
                if mode == "cloud":
                    logger.error("Qdrant Cloud connection failed: %s", exc)
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=f"Qdrant Cloud is unreachable: {exc}",
                    ) from exc
                logger.warning(
                    "Qdrant Cloud (%s) unreachable (%s). Falling back to local Qdrant storage at '%s'.",
                    qdrant_url,
                    exc,
                    settings.QDRANT_LOCAL_PATH,
                )

        local_path = Path(settings.QDRANT_LOCAL_PATH)
        local_path.mkdir(parents=True, exist_ok=True)
        self._qdrant_client = QdrantClient(path=str(local_path))
        self._storage_backend = "local"
        logger.info("Using local persistent Qdrant storage at %s", local_path)
        return self._qdrant_client

    def reset_client(self):
        """Closes and resets cached Qdrant client (useful for tests or reconfiguration)."""
        if self._qdrant_client is not None:
            try:
                self._qdrant_client.close()
            except Exception:
                pass
        self._qdrant_client = None
        self._storage_backend = "uninitialized"

    def _ensure_document_id_index(self, client: QdrantClient, collection_name: str) -> None:
        """Ensures integer payload index exists for document_id on Qdrant Cloud."""
        if self._storage_backend != "cloud":
            return
        try:
            client.create_payload_index(
                collection_name=collection_name,
                field_name="document_id",
                field_schema=PayloadSchemaType.INTEGER,
            )
        except Exception:
            pass

    def ensure_collection(self, vector_size: int) -> str:
        """
        Ensures the target Qdrant collection exists with Cosine distance and document_id index.
        """
        client = self.get_qdrant_client()
        collection_name = settings.QDRANT_COLLECTION_NAME

        if not client.collection_exists(collection_name):
            client.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
            )
            logger.info(
                "Created Qdrant collection '%s' (dim=%s, backend=%s)",
                collection_name,
                vector_size,
                self._storage_backend,
            )

        self._ensure_document_id_index(client, collection_name)
        return collection_name

    def embed_texts(self, texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT") -> list[list[float]]:
        """
        Generates dense embeddings via Google Gemini embedding model in safe batches.
        """
        if not texts:
            return []

        client = ai_service.get_client()
        model_name = settings.GEMINI_EMBEDDING_MODEL or "gemini-embedding-2"
        vectors: list[list[float]] = []
        batch_size = 20

        try:
            for start in range(0, len(texts), batch_size):
                batch = texts[start : start + batch_size]
                batch_contents = [
                    genai_types.Content(parts=[genai_types.Part.from_text(text=t)])
                    for t in batch
                ]
                result = client.models.embed_content(
                    model=model_name,
                    contents=batch_contents,
                    config=genai_types.EmbedContentConfig(task_type=task_type),
                )
                embeddings = getattr(result, "embeddings", None) or []
                for emb in embeddings:
                    values = getattr(emb, "values", None)
                    if not isinstance(values, list) or not values or not isinstance(values[0], (int, float)):
                        raise ValueError("Invalid embedding vector returned by Gemini.")
                    vectors.append([float(v) for v in values])
        except HTTPException:
            raise
        except genai_errors.APIError as exc:
            logger.error("Gemini embedding API error: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Gemini embedding service error: {getattr(exc, 'message', str(exc))}",
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected error generating embeddings: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to generate embeddings: {exc}",
            ) from exc

        if len(vectors) != len(texts):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Embedding count mismatch returned from Gemini API.",
            )
        return vectors

    def embed_query(self, query: str) -> list[float] | None:
        """Embeds a single user query for similarity search."""
        vectors = self.embed_texts([query], task_type="RETRIEVAL_QUERY")
        return vectors[0] if vectors else None

    def _delete_document_vectors(self, document_id: int) -> None:
        """Removes all Qdrant points associated with a document_id."""
        client = self.get_qdrant_client()
        collection_name = settings.QDRANT_COLLECTION_NAME
        if not client.collection_exists(collection_name):
            return

        self._ensure_document_id_index(client, collection_name)
        client.delete(
            collection_name=collection_name,
            points_selector=FilterSelector(
                filter=Filter(
                    must=[
                        FieldCondition(
                            key="document_id",
                            match=MatchValue(value=document_id),
                        )
                    ]
                )
            ),
        )

    def ingest_document(
        self,
        db: Session,
        filename: str,
        data: bytes,
        title: str | None = None,
        category: str | None = None,
        uploaded_by: int | None = None,
        replace_existing: bool = False,
    ) -> PolicyDocument:
        """
        Parses, chunks, embeds, and indexes a document (PDF, DOCX, TXT, MD) into Qdrant
        while persisting document metadata in MySQL.
        """
        file_hash = hashlib.sha256(data).hexdigest()
        existing = db.query(PolicyDocument).filter(PolicyDocument.file_hash == file_hash).first()

        if existing and not replace_existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Document '{existing.filename}' with identical content is already indexed "
                    f"(id={existing.id}). Pass replace_existing=true to re-index."
                ),
            )

        file_type, segments = extract_segments(filename=filename, data=data)
        chunks = chunk_segments(
            segments=segments,
            chunk_size=settings.RAG_CHUNK_SIZE,
            chunk_overlap=settings.RAG_CHUNK_OVERLAP,
        )
        if not chunks:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Document produced zero indexable text chunks.",
            )

        texts = [c["text"] for c in chunks]
        vectors = self.embed_texts(texts, task_type="RETRIEVAL_DOCUMENT")
        collection_name = self.ensure_collection(vector_size=len(vectors[0]))

        clean_title = (title or Path(filename).stem.replace("_", " ").replace("-", " ").title()).strip()
        clean_category = (category or "policy").strip()

        try:
            if existing:
                self._delete_document_vectors(existing.id)
                existing.filename = filename
                existing.file_type = file_type
                existing.title = clean_title
                existing.category = clean_category
                existing.chunk_count = len(chunks)
                existing.uploaded_by = uploaded_by
                doc_record = existing
            else:
                doc_record = PolicyDocument(
                    filename=filename,
                    file_type=file_type,
                    file_hash=file_hash,
                    title=clean_title,
                    category=clean_category,
                    chunk_count=len(chunks),
                    uploaded_by=uploaded_by,
                )
                db.add(doc_record)
            db.flush()

            points = [
                PointStruct(
                    id=str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{doc_record.id}:{chunk['chunk_index']}")),
                    vector=vector,
                    payload={
                        "document_id": doc_record.id,
                        "filename": filename,
                        "file_type": file_type,
                        "title": clean_title,
                        "category": clean_category,
                        "chunk_index": chunk["chunk_index"],
                        "section": chunk["section"],
                        "page": chunk["page"],
                        "text": chunk["text"],
                    },
                )
                for chunk, vector in zip(chunks, vectors)
            ]

            self.get_qdrant_client().upsert(collection_name=collection_name, points=points)
            db.commit()
            db.refresh(doc_record)
        except HTTPException:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            logger.exception("Failed to index document '%s' into Qdrant: %s", filename, exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to store document vectors: {exc}",
            ) from exc

        logger.info(
            "Indexed document id=%s ('%s', %s chunks) into Qdrant collection '%s' (%s)",
            doc_record.id,
            filename,
            len(chunks),
            collection_name,
            self._storage_backend,
        )
        return doc_record

    def has_indexed_documents(self) -> bool:
        """Returns True if the target Qdrant collection exists and contains at least one point."""
        try:
            client = self.get_qdrant_client()
            collection_name = settings.QDRANT_COLLECTION_NAME
            if not client.collection_exists(collection_name):
                return False
            count_result = client.count(collection_name=collection_name, exact=False)
            return getattr(count_result, "count", 0) > 0
        except Exception as exc:
            logger.warning("Could not check Qdrant collection status: %s", exc)
            return False

    def retrieve(
        self,
        query: str,
        top_k: int | None = None,
        score_threshold: float | None = None,
    ) -> list[dict]:
        """
        Retrieves the top matching policy chunks for a user question from Qdrant.
        Returns an empty list if no documents are indexed or retrieval is unavailable.
        """
        if not query or not query.strip():
            return []

        if not self.has_indexed_documents():
            return []

        limit = top_k if top_k is not None else settings.RAG_TOP_K
        threshold = score_threshold if score_threshold is not None else settings.RAG_SCORE_THRESHOLD

        try:
            query_vector = self.embed_query(query)
        except Exception as exc:
            logger.warning("Skipping RAG retrieval due to embedding error: %s", exc)
            return []

        if not query_vector:
            return []

        try:
            result = self.get_qdrant_client().query_points(
                collection_name=settings.QDRANT_COLLECTION_NAME,
                query=query_vector,
                limit=limit,
                score_threshold=threshold,
                with_payload=True,
            )
        except Exception as exc:
            logger.warning("Qdrant similarity search failed: %s", exc)
            return []

        hits: list[dict] = []
        for point in getattr(result, "points", []) or []:
            payload = getattr(point, "payload", None) or {}
            text = (payload.get("text") or payload.get("content") or "").strip()
            if not text:
                continue
            filename = (
                payload.get("filename")
                or payload.get("title")
                or payload.get("doc_id")
                or "knowledge_base"
            )
            hits.append(
                {
                    "document_id": payload.get("document_id"),
                    "filename": str(filename),
                    "title": payload.get("title"),
                    "category": payload.get("category"),
                    "section": payload.get("section") or payload.get("clause"),
                    "page": payload.get("page"),
                    "chunk_index": payload.get("chunk_index"),
                    "score": round(float(getattr(point, "score", 0.0)), 4),
                    "text": text,
                }
            )
        return hits

    def delete_document(self, db: Session, document_id: int) -> None:
        """Deletes a document's vectors from Qdrant and its metadata row from MySQL."""
        doc = db.query(PolicyDocument).filter(PolicyDocument.id == document_id).first()
        if not doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document with id {document_id} not found.",
            )

        self._delete_document_vectors(document_id)
        db.delete(doc)
        db.commit()


rag_service = RAGService()
