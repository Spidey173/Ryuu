from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional
import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import Computed, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.database import Base

if TYPE_CHECKING:
    from app.models.note import Note
    from app.models.user import User

EMBEDDING_DIMENSIONS = 384

_SEARCH_VECTOR_SQL = (
    "setweight(to_tsvector('english', coalesce(heading_path, '')), 'A') || "
    "setweight(to_tsvector('english', coalesce(chunk_text, '')), 'B')"
)


class NoteEmbedding(Base):
    __tablename__ = "note_embeddings"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    note_id: Mapped[str] = mapped_column(String, ForeignKey("notes.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_text: Mapped[str] = mapped_column(Text, nullable=False)
    heading_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    embedding_model: Mapped[str] = mapped_column(String, nullable=False, default="BAAI/bge-small-en-v1.5")
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False, default=EMBEDDING_DIMENSIONS)
    note_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    embedding: Mapped[Any] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(_SEARCH_VECTOR_SQL, persisted=True),
        nullable=True,
    )
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), server_default=func.now())

    note: Mapped["Note"] = relationship("Note", back_populates="embeddings")
    user: Mapped["User"] = relationship("User")

    __table_args__ = (
        UniqueConstraint("note_id", "chunk_index", name="uq_note_embeddings_note_chunk"),
        Index("ix_embeddings_user_note", "user_id", "note_id"),
        Index("ix_note_embeddings_user_model", "user_id", "embedding_model"),
        Index(
            "ix_note_embeddings_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_note_embeddings_search_vector_gin",
            "search_vector",
            postgresql_using="gin",
        ),
    )
