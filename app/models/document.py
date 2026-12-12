"""
SQLAlchemy PolicyDocument model definition.
Tracks uploaded knowledge-base documents (PDF, DOCX, TXT, MD) indexed into Qdrant.
"""

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship
from app.database import Base


def utc_now():
    """Returns current UTC timestamp (timezone-aware)."""
    return datetime.now(timezone.utc)


class PolicyDocument(Base):
    """
    Database model representing an ingested knowledge-base document.
    """

    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    filename = Column(String(255), nullable=False)
    file_type = Column(String(20), nullable=False)
    file_hash = Column(String(64), unique=True, index=True, nullable=False)
    title = Column(String(255), nullable=True)
    category = Column(String(100), nullable=True)
    chunk_count = Column(Integer, nullable=False, default=0)
    uploaded_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    uploader = relationship("User", backref="uploaded_documents")

    def __repr__(self) -> str:
        return (
            f"<PolicyDocument(id={self.id}, filename='{self.filename}', "
            f"file_type='{self.file_type}', chunks={self.chunk_count})>"
        )
