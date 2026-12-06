from datetime import datetime
from typing import TYPE_CHECKING, List, Optional
import uuid

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.database import Base
from app.models.tag import note_tags

if TYPE_CHECKING:
    from app.models.ai_generation import AIGeneration
    from app.models.embedding import NoteEmbedding
    from app.models.indexing_job import IndexingJob
    from app.models.tag import Tag
    from app.models.user import User


class Note(Base):
    __tablename__ = "notes"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    title: Mapped[str] = mapped_column(String, nullable=False, default="Untitled Note")
    content: Mapped[Optional[str]] = mapped_column(Text, default="", nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    share_token: Mapped[Optional[str]] = mapped_column(String, unique=True, nullable=True, index=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    owner: Mapped["User"] = relationship("User", back_populates="notes")
    tags: Mapped[List["Tag"]] = relationship("Tag", secondary=note_tags, back_populates="notes")
    ai_generation: Mapped[Optional["AIGeneration"]] = relationship(
        "AIGeneration", back_populates="note", uselist=False, cascade="all, delete-orphan"
    )
    embeddings: Mapped[List["NoteEmbedding"]] = relationship(
        "NoteEmbedding", back_populates="note", cascade="all, delete-orphan"
    )
    indexing_jobs: Mapped[List["IndexingJob"]] = relationship(
        "IndexingJob", back_populates="note", cascade="all, delete-orphan"
    )

    __table_args__ = (Index("ix_notes_user_updated", "user_id", "updated_at"),)
