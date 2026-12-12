"""
Automated unit & integration tests for the dynamic RAG pipeline:
- Document upload & parsing (DOCX, MD/TXT, PDF validation, duplicates, replace)
- Listing, semantic search, and deletion
- Grounded chat retrieval & citation return on POST /api/v1/chat
Uses in-memory SQLite, in-memory Qdrant, and mocked Gemini API calls.
"""

import base64
import io
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
import jwt as pyjwt
import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.services.ai_service import ai_service
from app.services.rag_service import rag_service

TEST_DATABASE_URL = "sqlite:///:memory:"
test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(scope="session", autouse=True)
def setup_test_database():
    Base.metadata.create_all(bind=test_engine)
    app.dependency_overrides[get_db] = override_get_db
    yield
    Base.metadata.drop_all(bind=test_engine)
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def auth_headers(client):
    user_payload = {
        "name": "RAG Test User",
        "email": "raguser@example.com",
        "password": "Password123!",
    }
    client.post("/api/v1/users/register", json=user_payload)
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "raguser@example.com", "password": "Password123!"},
    )
    token = login_resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def in_memory_qdrant():
    qc = QdrantClient(":memory:")
    old_client = rag_service._qdrant_client
    old_backend = rag_service._storage_backend
    rag_service._qdrant_client = qc
    rag_service._storage_backend = "local"
    yield qc
    qc.close()
    rag_service._qdrant_client = old_client
    rag_service._storage_backend = old_backend


def _deterministic_embed(texts, **kwargs):
    """Creates simple deterministic 8-dim embeddings based on keyword presence."""
    items = texts if isinstance(texts, list) else [texts]
    embeddings = []
    for item in items:
        if hasattr(item, "parts") and item.parts:
            text = item.parts[0].text or ""
        else:
            text = str(item)
        low = text.lower()
        vec = [
            1.0 if "waiting" in low or "90" in low else 0.1,
            1.0 if "bronze" in low or "silver" in low or "gold" in low or "tier" in low else 0.1,
            1.0 if "resignation" in low or "exclusion" in low else 0.1,
            1.0 if "claim" in low or "termination" in low else 0.1,
            0.2,
            0.2,
            0.2,
            0.2,
        ]
        emb = MagicMock()
        emb.values = vec
        embeddings.append(emb)
    resp = MagicMock()
    resp.embeddings = embeddings
    return resp


def _make_docx_bytes(paragraphs: list[tuple[str, str | None]]) -> bytes:
    doc = DocxDocument()
    for text, heading_level in paragraphs:
        if heading_level == "h1":
            doc.add_heading(text, level=1)
        elif heading_level == "h2":
            doc.add_heading(text, level=2)
        else:
            doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_pdf_bytes(lines: list[str]) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "", 11)
    for line in lines:
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(pdf.epw, 6, line)
    return bytes(pdf.output())


def test_upload_pdf_and_retrieve(client, auth_headers, in_memory_qdrant):
    pdf_bytes = _make_pdf_bytes(
        [
            "Clause 6.1: 7-Step Severance Claim Filing",
            "Policyholders must upload their official termination letter in PDF or PNG format.",
        ]
    )

    mock_client = MagicMock()
    mock_client.models.embed_content.side_effect = lambda model, contents, config=None: _deterministic_embed(contents)

    with patch.object(ai_service, "get_client", return_value=mock_client):
        resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("claims_guide.pdf", pdf_bytes, "application/pdf")},
            data={"title": "Claims PDF Guide", "category": "claims"},
            headers=auth_headers,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["file_type"] == "pdf"
        assert data["chunk_count"] >= 1

        search_resp = client.post(
            "/api/v1/documents/search",
            json={"query": "How do I upload a termination letter for a claim?", "top_k": 2, "score_threshold": 0.1},
            headers=auth_headers,
        )
        assert search_resp.status_code == 200
        hits = search_resp.json()["hits"]
        assert len(hits) >= 1
        assert hits[0]["filename"] == "claims_guide.pdf"
        assert hits[0]["page"] == 1


def test_upload_docx_duplicate_and_replace(client, auth_headers, in_memory_qdrant):
    docx_bytes = _make_docx_bytes(
        [
            ("Clause 3.1: 90-Day Waiting Period", "h2"),
            ("Standard Bronze, Silver, and Gold plans enforce a 90-day contractual waiting period.", None),
        ]
    )

    mock_client = MagicMock()
    mock_client.models.embed_content.side_effect = lambda model, contents, config=None: _deterministic_embed(contents)

    with patch.object(ai_service, "get_client", return_value=mock_client):
        resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("policy.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"title": "Policy Guide", "category": "policy"},
            headers=auth_headers,
        )
        assert resp.status_code == 201
        doc_data = resp.json()
        assert doc_data["file_type"] == "docx"
        assert doc_data["chunk_count"] >= 1
        assert doc_data["collection_name"] == settings.QDRANT_COLLECTION_NAME

        # Duplicate upload without replace_existing should return 409
        dup_resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("policy.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            headers=auth_headers,
        )
        assert dup_resp.status_code == 409

        # Duplicate upload with replace_existing=true should succeed
        rep_resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("policy.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"replace_existing": "true"},
            headers=auth_headers,
        )
        assert rep_resp.status_code == 201
        assert rep_resp.json()["id"] == doc_data["id"]


def test_upload_validation_errors(client, auth_headers, in_memory_qdrant):
    bad_ext = client.post(
        "/api/v1/documents/upload",
        files={"file": ("malware.exe", b"binary", "application/octet-stream")},
        headers=auth_headers,
    )
    assert bad_ext.status_code == 400

    empty_file = client.post(
        "/api/v1/documents/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
        headers=auth_headers,
    )
    assert empty_file.status_code == 422


def test_rag_search_chat_and_delete(client, auth_headers, in_memory_qdrant):
    md_bytes = (
        "# Coverage Guide\n\n"
        "## Clause 2.1: Standard Tiers\n"
        "Bronze pays INR 25,000/month, Silver pays INR 50,000/month, and Gold pays INR 75,000/month.\n\n"
        "## Clause 4.2: Exclusions\n"
        "Voluntary resignation and disciplinary misconduct are excluded from coverage.\n"
    ).encode("utf-8")

    mock_gen_resp = MagicMock()
    mock_gen_resp.text = "According to [Clause 2.1: Standard Tiers], Silver pays INR 50,000/month."

    mock_client = MagicMock()
    mock_client.models.embed_content.side_effect = lambda model, contents, config=None: _deterministic_embed(contents)
    mock_client.models.generate_content.return_value = mock_gen_resp

    with patch.object(ai_service, "get_client", return_value=mock_client):
        up = client.post(
            "/api/v1/documents/upload",
            files={"file": ("coverage_tiers.md", md_bytes, "text/markdown")},
            headers=auth_headers,
        )
        assert up.status_code == 201
        doc_id = up.json()["id"]

        # List documents
        listing = client.get("/api/v1/documents", headers=auth_headers)
        assert listing.status_code == 200
        assert any(d["id"] == doc_id for d in listing.json()["documents"])

        # Raw search endpoint
        search_resp = client.post(
            "/api/v1/documents/search",
            json={"query": "What are the Silver tier benefits?", "top_k": 2, "score_threshold": 0.1},
            headers=auth_headers,
        )
        assert search_resp.status_code == 200
        hits = search_resp.json()["hits"]
        assert len(hits) >= 1
        assert hits[0]["filename"] == "coverage_tiers.md"

        # Grounded chat endpoint
        chat_resp = client.post(
            "/api/v1/chat",
            json={"message": "What does the Silver tier pay?"},
            headers=auth_headers,
        )
        assert chat_resp.status_code == 200
        chat_data = chat_resp.json()
        assert chat_data["rag_used"] is True
        assert len(chat_data["sources"]) >= 1
        assert chat_data["sources"][0]["filename"] == "coverage_tiers.md"

        # Confirm Policy Knowledge Base Excerpts were injected into Gemini prompt
        call_kwargs = mock_client.models.generate_content.call_args.kwargs
        assert "Policy Knowledge Base Excerpts:" in call_kwargs["contents"]

        # Delete document
        del_resp = client.delete(f"/api/v1/documents/{doc_id}", headers=auth_headers)
        assert del_resp.status_code == 200

        listing_after = client.get("/api/v1/documents", headers=auth_headers)
        assert not any(d["id"] == doc_id for d in listing_after.json()["documents"])


def test_spring_boot_jwt_and_actuator(client, in_memory_qdrant):
    """JWT tokens signed with Base64 secret from Spring Boot user-policy-service should authenticate."""
    health = client.get("/actuator/health")
    assert health.status_code == 200
    assert health.json()["status"] == "UP"

    # Mimic JwtTokenProvider.java Base64 decoding of JWT_SECRET
    secret = settings.JWT_SECRET_KEY
    try:
        signing_key = base64.b64decode(secret, validate=True)
    except Exception:
        signing_key = secret.encode("utf-8")

    now = datetime.now(timezone.utc)
    # jjwt picks HS384 automatically when the Base64-decoded key is 48 bytes (384 bits)
    spring_token = pyjwt.encode(
        {
            "sub": "aditya_user",
            "userId": 999,
            "email": "aditya.spring@example.com",
            "roles": ["ROLE_POLICYHOLDER"],
            "iss": settings.JWT_ISSUER,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=30)).timestamp()),
        },
        signing_key,
        algorithm="HS384",
    )

    mock_gen_resp = MagicMock()
    mock_gen_resp.text = "Hello Aditya! Here is your policy info."
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_gen_resp

    with patch.object(ai_service, "get_client", return_value=mock_client):
        resp = client.post(
            "/api/v1/chatbot/query",
            json={"message": "Hello", "user_name": "Nisha"},
            headers={"Authorization": f"Bearer {spring_token}"},
        )
    assert resp.status_code == 200
    assert resp.json()["response"] == "Hello Aditya! Here is your policy info."
    call_cfg = mock_client.models.generate_content.call_args.kwargs["config"]
    assert "Nisha" in call_cfg.system_instruction
