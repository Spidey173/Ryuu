# ADR-006: Native PostgreSQL FTS, Reciprocal Rank Fusion (RRF), and Pluggable Reranking

## Status
Accepted & Implemented (2026-12-01)

## Context
Previously, `hybrid_search` (`backend/app/services/rag_service.py`) combined `pgvector` HNSW cosine similarity with SQL `ILIKE '%token%'` substring matching and Python-side BM25 scoring. `ILIKE` cannot use B-tree/GIN indexes for infix patterns, misses English stemming, and requires tuning a brittle linear weight (`alpha`) between uncalibrated cosine distances and BM25 scores.

## Decision
1. **Generated `tsvector` + GIN Index (`0005_fts_tsvector_gin`)**:
   - Added a `GENERATED ALWAYS AS (...) STORED` column `search_vector` on `note_embeddings` weighting `heading_path` (`A`) and `chunk_text` (`B`) with the `'english'` text search configuration, indexed via `GIN`.
   - Replaced `ILIKE` with `websearch_to_tsquery('english', query)` and `ts_rank_cd(search_vector, ts_query)`.
2. **Reciprocal Rank Fusion (RRF)**:
   - Fused the vector-ranked candidate list and FTS-ranked candidate list using `RRF(d) = 1/(k + r_vec(d)) + 1/(k + r_fts(d))` (`k = 60`), eliminating sensitivity to raw score scale differences.
3. **Optional Second-Stage Reranker**:
   - Added `Reranker` interface (`backend/app/services/reranker.py`) with `NoOpReranker` (default) and `CrossEncoderReranker` behind `RERANKER_ENABLED=false` (configurable via `RERANKER_MODEL`).
