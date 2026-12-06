from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List


class Settings(BaseSettings):
    SECRET_KEY: str = "dev-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15  # Short-lived in-memory access token

    DATABASE_URL: str = "postgresql+psycopg://ryuu:ryuu@localhost:5432/ryuu"
    DIRECT_URL: str = ""
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_TIMEOUT_SECONDS: float = 0.5

    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "qwen/qwen3.8-27b"
    LLM_TIMEOUT_SECONDS: float = 35.0
    LLM_STREAM_TIMEOUT_SECONDS: float = 45.0
    GEMINI_API_KEY: str = ""
    ENV: str = "development"
    LOG_LEVEL: str = "INFO"
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    REFRESH_COOKIE_NAME: str = "ryuu_refresh_token"
    CSRF_COOKIE_NAME: str = "ryuu_csrf_token"
    CSRF_HEADER_NAME: str = "X-CSRF-Token"
    COOKIE_SECURE: bool | None = None
    EMBEDDING_PROVIDER: str = "fastembed"
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_DIMENSIONS: int = 384
    EMBEDDING_API_URL: str = ""
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_TIMEOUT_SECONDS: float = 15.0
    RAG_MIN_VECTOR_SIMILARITY: float = 0.25
    RAG_MIN_SEMANTIC_SIMILARITY: float = 0.60
    RAG_HIGH_SIMILARITY_BYPASS: float = 0.70
    RAG_REQUIRE_FTS_FOR_ANSWER: bool = True
    RAG_MAX_CONTEXT_CHARS: int = 6000
    RAG_HYBRID_ALPHA: float = 0.65
    RAG_RRF_K: int = 60
    RERANKER_ENABLED: bool = False
    RERANKER_MODEL: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    RERANKER_CANDIDATES: int = 20
    CITATION_VERIFIER_MODE: str = "nli_heuristic"  # nli_heuristic | llm_judge
    EVAL_MIN_RECALL_AT_3: float = 0.90
    EVAL_MIN_MRR: float = 0.90
    EVAL_MIN_CHUNK_PRECISION_AT_3: float = 0.45
    EVAL_MIN_NEGATIVE_REJECTION: float = 0.90
    EVAL_MIN_VERIFIER_F1: float = 0.75
    EVAL_ADMIN_EMAILS: List[str] = []
    EVAL_ALLOW_IN_DEV: bool = True
    EVAL_MAX_CONCURRENT_RUNS: int = 1
    INDEXING_WORKER_ENABLED: bool = True
    INDEXING_POLL_INTERVAL_SECONDS: float = 2.0
    INDEXING_MAX_ATTEMPTS: int = 5
    INDEXING_BASE_BACKOFF_SECONDS: int = 5
    INDEXING_LEASE_SECONDS: int = 120
    METRICS_API_KEY: str = ""
    RATE_LIMIT_ENABLED: bool = True
    TRUST_PROXY_HEADERS: bool = False
    TRUSTED_PROXY_CIDRS: List[str] = ["127.0.0.1/32", "::1/128"]
    AUTH_RATE_LIMIT_PER_MINUTE: int = 20
    AI_RATE_LIMIT_PER_MINUTE: int = 30
    READ_RATE_LIMIT_PER_MINUTE: int = 120

    @property
    def cookie_secure(self) -> bool:
        if self.COOKIE_SECURE is not None:
            return self.COOKIE_SECURE
        return self.ENV.lower() == "production"

    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://localhost:5174",
        "http://localhost:3000",
        "https://localhost:5173",
    ]

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def validate_production_settings(self) -> None:
        if self.ENV.lower() == "production":
            if not self.SECRET_KEY or len(self.SECRET_KEY) < 32 or "change-in-production" in self.SECRET_KEY:
                raise RuntimeError("Production deployment requires a strong SECRET_KEY (>= 32 characters).")
            if self.EMBEDDING_PROVIDER == "test_deterministic":
                raise RuntimeError("EMBEDDING_PROVIDER='test_deterministic' is forbidden in production.")


settings = Settings()
