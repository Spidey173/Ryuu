# ADR-001: Configurable Semantic Embeddings & Vector Model Versioning

## Status
Accepted (2026-12-01)

## Context
The initial RAG implementation attempted to import `fastembed` (absent from `requirements.txt`) and silently fell back to `_deterministic_semantic_vector()`, which used Python's built-in `hash()`. Because Python randomizes `hash()` across processes (`PYTHONHASHSEED`), every server restart produced incompatible vector spaces, silently corrupting retrieval quality. Furthermore, `note_embeddings` did not record which model or dimension generated each row.

## Decision
1. **Eliminate Python `hash()` completely** from all embedding logic.
2. **Introduce a configurable `EmbeddingProvider` abstraction** (`backend/app/services/embedding_service.py`):
   - `fastembed` (default): local ONNX semantic embeddings (`BAAI/bge-small-en-v1.5`, 384-d) with no PyTorch dependency.
   - `openai_compatible`: HTTP `/v1/embeddings` provider for external OpenAI-compatible embedding endpoints when local ONNX weights are not desired.
   - `test_deterministic`: cryptographic BLAKE2b projection explicitly gated to `ENV != production` for fast, deterministic offline CI unit tests. Never presented as semantic (`is_semantic = False`).
3. **Store vector provenance metadata** (`embedding_model`, `embedding_dim`, `note_version`, `heading_path`) and enforce a `UNIQUE (note_id, chunk_index)` constraint in `note_embeddings`.
4. **Prevent mixed-space retrieval**: `hybrid_search()` filters strictly by `embedding_model == settings.EMBEDDING_MODEL`, while `/api/ai/vault-status` reports `stale_model_chunks` and `POST /api/ai/reindex` safely enqueues full re-indexing after a model upgrade.
5. **Fail explicitly on provider outage**: `index_note_chunks()` computes all vectors before mutating database rows so provider failures never delete or corrupt existing embeddings.

## Trade-offs
- **Local FastEmbed vs. Remote API**: FastEmbed avoids per-token API costs and external latency when running locally, at the cost of ~130 MB model weights on disk and CPU inference time. Environments without local ONNX weights can set `EMBEDDING_PROVIDER=openai_compatible`.
- **Single-column fixed `Vector(384)`**: Keeping `Vector(384)` enables the PostgreSQL HNSW index, but changing to a model with a different dimension (e.g., 1536-d) requires an explicit Alembic migration and re-index.
