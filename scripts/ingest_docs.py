"""
CLI helper script to ingest local policy documents (PDF, DOCX, TXT, MD)
into Qdrant and MySQL via the RAG pipeline.

Usage:
    python -m scripts.ingest_docs knowledge_base/income_protection_policy_guide.docx
    python -m scripts.ingest_docs knowledge_base
"""

import argparse
from pathlib import Path

from app.database import SessionLocal, create_tables
from app.services.document_parser import SUPPORTED_EXTENSIONS
from app.services.rag_service import rag_service


def ingest_path(target_path: Path, category: str = "policy", replace_existing: bool = False):
    """Ingests a single file or all supported files in a directory."""
    if not target_path.exists():
        raise FileNotFoundError(f"Path not found: {target_path}")

    files = (
        [target_path]
        if target_path.is_file()
        else sorted(p for p in target_path.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS)
    )

    if not files:
        print(f"No supported documents ({', '.join(sorted(SUPPORTED_EXTENSIONS))}) found in {target_path}.")
        return

    create_tables()
    db = SessionLocal()
    try:
        for file_path in files:
            data = file_path.read_bytes()
            doc = rag_service.ingest_document(
                db=db,
                filename=file_path.name,
                data=data,
                category=category,
                replace_existing=replace_existing,
            )
            print(
                f"Indexed id={doc.id} | file={doc.filename} | type={doc.file_type} "
                f"| chunks={doc.chunk_count} | backend={rag_service.storage_backend}"
            )
    finally:
        db.close()
        rag_service.reset_client()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingest policy documents into the RAG vector store.")
    parser.add_argument("path", help="File or directory path containing PDF, DOCX, TXT, or MD files.")
    parser.add_argument("--category", default="policy", help="Category label for indexed documents.")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Re-index documents if identical file hash already exists.",
    )
    args = parser.parse_args()
    ingest_path(Path(args.path), category=args.category, replace_existing=args.replace)
