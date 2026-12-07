from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


class AIRequest(BaseModel):
    note_id: str = Field(..., min_length=1, max_length=128)
    force_regenerate: bool = False
    mode: Optional[Literal["insights", "format", "checklist", "custom"]] = "insights"
    custom_prompt: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("custom_prompt")
    @classmethod
    def validate_custom_prompt(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        stripped = v.strip()
        if len(stripped) > 2000:
            raise ValueError("Custom prompt must be at most 2000 characters")
        return stripped or None


class AIResponse(BaseModel):
    summary: str
    action_items: List[str]
    suggested_title: str
    formatted_content: Optional[str] = None
    cached: bool = False
    prompt_version: Optional[str] = None
    model_name: Optional[str] = None
    token_count: int = 0


class DashboardStats(BaseModel):
    total_notes: int
    archived_notes: int
    public_notes: int
    total_tags: int
    ai_generations_count: int
    notes_this_week: int
    top_tags: List[Dict[str, Any]]
    recent_notes: List[Dict[str, Any]]
    activity_by_day: List[Dict[str, Any]]


class VaultQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    top_k: Optional[int] = Field(default=5, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def validate_query_non_empty(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Query must contain at least 1 non-whitespace character")
        if len(stripped) > 1000:
            raise ValueError("Query must be at most 1000 characters")
        return stripped


class VaultSourceOut(BaseModel):
    chunk_id: Optional[str] = None
    note_id: str
    title: str
    chunk_index: int
    chunk_text: str
    heading_path: Optional[str] = None
    score: float
    vector_similarity: float
    lexical_score: float


class ClaimVerificationOut(BaseModel):
    text: str
    cited_chunk_ids: List[str] = []
    supported: bool
    confidence: float
    reason: str


class AnswerVerificationOut(BaseModel):
    verifier: str
    faithfulness_score: float
    has_unsupported_claims: bool
    unsupported_claims: List[str] = []
    claims: List[ClaimVerificationOut] = []


class VaultQueryResponse(BaseModel):
    answer: str
    action_items: List[str] = []
    suggested_title: Optional[str] = None
    sources: List[VaultSourceOut] = []
    prompt_version: Optional[str] = None
    verification: Optional[AnswerVerificationOut] = None


class VaultStatusResponse(BaseModel):
    indexed_chunks: int
    total_notes: int
    embedding_model: str
    embedding_provider: str
    stale_model_chunks: int = 0
    pending_jobs: int = 0
    failed_jobs: int = 0


class IndexingJobOut(BaseModel):
    id: str
    note_id: str
    target_version: int
    embedding_model: str
    status: str
    attempts: int
    max_attempts: int
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ReindexResponse(BaseModel):
    enqueued_notes: int
    embedding_model: str


class EvalRunOut(BaseModel):
    id: str
    dataset_name: str
    provider: str
    mode: str
    eval_type: str = "retrieval_only"
    retrieval_backend: str = "offline"
    recall_at_3: float
    mrr: float
    chunk_precision_at_3: Optional[float] = None
    negative_rejection_rate: Optional[float] = None
    verifier_precision: Optional[float] = None
    verifier_recall: Optional[float] = None
    verifier_f1: Optional[float] = None
    generation_faithfulness: Optional[float] = None
    answer_relevance: Optional[float] = None
    passed_gate: bool
    created_at: datetime

    model_config = {"from_attributes": True}

    @classmethod
    def from_orm_row(cls, row: object) -> "EvalRunOut":
        return cls(
            id=getattr(row, "id"),
            dataset_name=getattr(row, "dataset_name"),
            provider=getattr(row, "provider"),
            mode=getattr(row, "mode"),
            eval_type=getattr(row, "eval_type", "retrieval_only") or "retrieval_only",
            retrieval_backend=getattr(row, "retrieval_backend", "offline") or "offline",
            recall_at_3=getattr(row, "recall_at_3"),
            mrr=getattr(row, "mrr"),
            chunk_precision_at_3=getattr(row, "chunk_precision_at_3", None),
            negative_rejection_rate=getattr(row, "negative_rejection_rate", None),
            verifier_precision=getattr(row, "verifier_precision", None),
            verifier_recall=getattr(row, "verifier_recall", None),
            verifier_f1=getattr(row, "verifier_f1", None),
            generation_faithfulness=getattr(row, "faithfulness", None),
            answer_relevance=getattr(row, "answer_relevance", None),
            passed_gate=getattr(row, "passed_gate"),
            created_at=getattr(row, "created_at"),
        )
