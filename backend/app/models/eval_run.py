from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.database import Base


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[Optional[str]] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    dataset_name: Mapped[str] = mapped_column(String, nullable=False, default="rag_golden_set.json")
    provider: Mapped[str] = mapped_column(String, nullable=False, default="test_deterministic")
    mode: Mapped[str] = mapped_column(String, nullable=False, default="hybrid_rrf")
    eval_type: Mapped[str] = mapped_column(String, nullable=False, default="retrieval_only")
    retrieval_backend: Mapped[str] = mapped_column(String, nullable=False, default="offline")

    # Retrieval metrics
    recall_at_3: Mapped[float] = mapped_column(Float, nullable=False)
    mrr: Mapped[float] = mapped_column(Float, nullable=False)
    chunk_precision_at_3: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    negative_rejection_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    # Claim-verifier metrics (when claim_verification_cases exist)
    verifier_precision: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    verifier_recall: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    verifier_f1: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    # Generation metrics (only populated when genuine end-to-end answer generation is evaluated)
    faithfulness: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    answer_relevance: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    # Legacy column preserved for historical records
    context_precision: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    passed_gate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), server_default=func.now())
