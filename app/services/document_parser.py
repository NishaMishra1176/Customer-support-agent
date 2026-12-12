"""
Document parsing and section-aware chunking utilities for RAG ingestion.
Supports PDF (.pdf), Word (.docx), plain text (.txt), and Markdown (.md).
"""

import io
import re
from pathlib import Path
from fastapi import HTTPException, status
from pypdf import PdfReader
from docx import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}
_CLAUSE_HEADING_RE = re.compile(r"^(Clause\s+\d+(?:\.\d+)?[:.\s].*|Section\s+\d+[:.\s].*)$", re.IGNORECASE)
_MD_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+)$")


def get_file_extension(filename: str) -> str:
    """Returns normalized lowercase extension and validates support."""
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Unsupported file format '{ext or 'unknown'}'. "
                f"Supported formats: {', '.join(sorted(SUPPORTED_EXTENSIONS))}."
            ),
        )
    return ext


def _extract_pdf_segments(data: bytes) -> list[dict]:
    """Extracts text page-by-page and splits on Clause/Section headings inside each page."""
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Failed to read PDF file: {exc}",
        ) from exc

    segments: list[dict] = []
    current_section: str | None = None

    for page_idx, page in enumerate(reader.pages, start=1):
        raw_text = (page.extract_text() or "").strip()
        if not raw_text:
            continue

        buffer: list[str] = []

        def flush_page_buffer():
            chunk = "\n".join(buffer).strip()
            if chunk:
                segments.append(
                    {
                        "text": chunk,
                        "page": page_idx,
                        "section": current_section,
                    }
                )
            buffer.clear()

        for line in raw_text.splitlines():
            stripped = line.strip()
            if _CLAUSE_HEADING_RE.match(stripped):
                flush_page_buffer()
                current_section = stripped[:160]
                buffer.append(stripped)
            else:
                buffer.append(line)

        flush_page_buffer()
    return segments


def _extract_docx_segments(data: bytes) -> list[dict]:
    """Extracts headings, paragraphs, and tables in order from a Word (.docx) document."""
    try:
        doc = DocxDocument(io.BytesIO(data))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Failed to read Word (.docx) file: {exc}",
        ) from exc

    segments: list[dict] = []
    current_section: str | None = None
    buffer: list[str] = []

    def flush_buffer():
        text = "\n".join(buffer).strip()
        if text:
            segments.append({"text": text, "page": None, "section": current_section})
        buffer.clear()

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name if para.style else "") or ""
            is_heading = style_name.lower().startswith("heading") or bool(
                _CLAUSE_HEADING_RE.match(text)
            )
            if is_heading:
                flush_buffer()
                current_section = text[:160]
                buffer.append(text)
            else:
                buffer.append(text)
        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            rows_text: list[str] = []
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    rows_text.append(" | ".join(cells))
            if rows_text:
                buffer.append("\n".join(rows_text))

    flush_buffer()
    return segments


def _extract_text_segments(data: bytes) -> list[dict]:
    """Extracts heading-grouped segments from plain text (.txt) or Markdown (.md)."""
    text = data.decode("utf-8", errors="replace").strip()
    if not text:
        return []

    segments: list[dict] = []
    current_section: str | None = None
    buffer: list[str] = []

    def flush_buffer():
        chunk = "\n".join(buffer).strip()
        if chunk:
            segments.append({"text": chunk, "page": None, "section": current_section})
        buffer.clear()

    for line in text.splitlines():
        stripped = line.strip()
        md_match = _MD_HEADING_RE.match(stripped)
        if md_match:
            flush_buffer()
            current_section = md_match.group(2).strip()[:160]
            buffer.append(current_section)
        elif _CLAUSE_HEADING_RE.match(stripped):
            flush_buffer()
            current_section = stripped[:160]
            buffer.append(stripped)
        else:
            buffer.append(line)

    flush_buffer()
    return segments


def extract_segments(filename: str, data: bytes) -> tuple[str, list[dict]]:
    """
    Parses bytes from PDF, DOCX, TXT, or MD into section-tagged text segments.

    Returns:
        tuple[str, list[dict]]: (file_type_without_dot, segments)
    """
    ext = get_file_extension(filename)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is empty.",
        )

    if ext == ".pdf":
        segments = _extract_pdf_segments(data)
    elif ext == ".docx":
        segments = _extract_docx_segments(data)
    else:
        segments = _extract_text_segments(data)

    if not segments:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No readable text could be extracted from the uploaded document.",
        )

    return ext.lstrip("."), segments


def _split_long_text(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    """Splits a long block into overlapping chunks, preferring paragraph/sentence boundaries."""
    cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    length = len(cleaned)
    safe_overlap = min(chunk_overlap, max(0, chunk_size // 2))

    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            window = cleaned[start:end]
            # Prefer breaking on paragraph, newline, or sentence end near the tail
            split_at = -1
            for sep in ("\n\n", "\n", ". ", "; ", " "):
                pos = window.rfind(sep)
                if pos > chunk_size // 3:
                    split_at = pos + len(sep)
                    break
            if split_at > 0:
                end = start + split_at

        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= length:
            break
        next_start = max(start + 1, end - safe_overlap)
        start = next_start

    return chunks


def chunk_segments(
    segments: list[dict],
    chunk_size: int = 800,
    chunk_overlap: int = 150,
) -> list[dict]:
    """
    Converts parsed document segments into indexed, section-tagged chunks ready for embedding.
    """
    chunks: list[dict] = []
    chunk_idx = 0

    for seg in segments:
        seg_text = (seg.get("text") or "").strip()
        if not seg_text:
            continue

        section = seg.get("section")
        page = seg.get("page")

        for piece in _split_long_text(seg_text, chunk_size=chunk_size, chunk_overlap=chunk_overlap):
            if section and not piece.startswith(section):
                enriched = f"[{section}]\n{piece}"
            else:
                enriched = piece

            chunks.append(
                {
                    "chunk_index": chunk_idx,
                    "section": section,
                    "page": page,
                    "text": enriched,
                }
            )
            chunk_idx += 1

    return chunks
