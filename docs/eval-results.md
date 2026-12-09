# Ryuu RAG Retrieval & Verification Evaluation Methodology & Results

Evaluated reproducibly via [`backend/evals/evaluate_rag.py`](../backend/evals/evaluate_rag.py) (`k=3`, `RRF k=60`).

## Metric Definitions (Strict Separation of Retrieval vs. Generation)

Ryuu strictly separates **retrieval evaluation** from **answer-generation evaluation** and never aliases retrieval metrics as generation-quality metrics:

### Retrieval Metrics
- **`Recall@K` (`Recall@1`, `Recall@3`, `Recall@5`):** Fraction of expected notes retrieved within the top `K` unique notes.
- **`MRR` (Mean Reciprocal Rank):** Mean of `1 / rank` of the first expected note in the top-5 unique retrieved notes.
- **`Precision@K` (Note-Level):** Fraction of the top `K` retrieved unique notes that belong to `expected_note_ids`.
- **`Chunk Precision@3`:** Fraction of the top-3 retrieved chunks whose parent `note_id` belongs to `expected_note_ids` (`|retrieved_chunks[:3] from expected| / |retrieved_chunks[:3]|`). Previously mislabeled as `faithfulness`/`context_precision` in older versions; now reported honestly as `chunk_precision_at_3`.
- **`Negative Rejection Rate`:** Fraction of unanswerable queries (`expected_note_ids == []`) that return `0` chunks (refuse to answer).

### Claim-Verifier Metrics
- **`Verifier Precision`, `Recall`, `F1`:** Measured on planted `claim_verification_cases` where unsupported claims are the positive class (`TP` = unsupported claim flagged).

### Answer-Generation Metrics
- **`Generation Faithfulness`:** Only computed when `--eval-generation` runs real LLM synthesis (`synthesize_vault_answer`) against retrieved chunks and scores claims via `ClaimVerifier`. Explicitly reported as `null` (`Unavailable`) during retrieval-only runs.
- **`Answer Relevance`:** Explicitly reported as `null` (`Unavailable`) until a dedicated relevance judge evaluates generated answers against queries.

## Running Evaluations (Offline vs. Production-Faithful PostgreSQL)

### 1. Offline In-Memory Evaluation (No Database Required)
Exercises heading-aware chunking, BM25 + cosine similarity, Reciprocal Rank Fusion (`k=60`), and the shared `passes_hybrid_retrieval_gate` (`sim >= 0.70 OR (sim >= 0.60 AND FTS hit)` for semantic providers):

```bash
cd backend
# Deterministic CI baseline (no model download)
EMBEDDING_PROVIDER=test_deterministic PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_golden_set.json --k 3 --golden-gate

# Realistic 25-note corpus
EMBEDDING_PROVIDER=test_deterministic PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_realistic_corpus.json --k 3

# Real FastEmbed semantic embeddings (requires local cache or HuggingFace network access)
EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_golden_set.json --k 3 --golden-gate
```

### 2. Production-Faithful PostgreSQL Evaluation (`--postgres`)
Exercises the exact production `index_note_chunks` and `hybrid_search` functions against PostgreSQL 16 `pgvector` HNSW + native `tsvector` GIN full-text search inside an isolated temporary user namespace that is automatically cleaned up on exit:

```bash
docker compose up -d db
cd backend && alembic upgrade head
EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_realistic_corpus.json --postgres --k 3
```

## Datasets

| Dataset | Notes | Chunks | Queries | Claim Cases | Purpose |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `rag_eval_dataset.json` | 8 | 24 | 8 | 0 | Smoke retrieval & generation suite (7 positive, 1 negative) |
| `rag_golden_set.json` | 10 | 10 | 36 | 12 | CI regression gate (`--golden-gate`) |
| `rag_adversarial_dataset.json` | 8 | 26 | 12 | 0 | Synonym/lexical-gap adversarial retrieval |
| `rag_heldout_set.json` | 10 | 10 | 20 | 0 | Held-out generalization (6 normal, 6 zero-overlap paraphrases, 8 unanswerable) |
| `rag_realistic_corpus.json` | 25 | 100 | 37 | 10 | Multi-section realistic Markdown corpus (technical docs, meetings, APIs, DB design, troubleshooting, study notes, exact identifiers, paraphrases, ambiguous, negative, and prompt-injection notes) |

## 1. Offline Deterministic Baseline (`EMBEDDING_PROVIDER=test_deterministic`, `k=3`, 2026-12-05)

Measured with `RAG_REQUIRE_FTS_FOR_ANSWER=true`, `RAG_MIN_VECTOR_SIMILARITY=0.25`:

| Dataset | Recall@1 | Recall@3 | MRR | Chunk Precision@3 | Neg. Rejection | Verifier F1 | Gen. Faithfulness |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `rag_eval_dataset.json` | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 | N/A | Unavailable (retrieval-only) |
| `rag_golden_set.json` | 0.9107 | 0.9821 | 0.9821 | 0.8274 | 1.0000 | 0.8000 | Unavailable (retrieval-only) |
| `rag_heldout_set.json` | 0.5000 | 0.5000 | 0.5000 | 0.4167 | 0.8750 | N/A | Unavailable (retrieval-only) |
| `rag_realistic_corpus.json` | 0.9080 | 0.9195 | 0.9655 | 0.7471 | 0.8750 | 0.9091 | Unavailable (retrieval-only) |

## 2. Live End-to-End LLM Generation Benchmark (`--eval-generation`, 2026-12-05)

Command executed:
```bash
cd backend
EMBEDDING_PROVIDER=test_deterministic PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_eval_dataset.json --k 3 --eval-generation
```

Configuration: Offline deterministic retrieval (`k=3`) + live Groq answer synthesis (`synthesize_vault_answer`) + `LexicalNLIClaimVerifier` across all 7 positive queries (1 negative query rejected before synthesis):

| Dataset | Backend / Provider | Evaluated Queries | Recall@3 | Chunk Precision@3 | Gen. Faithfulness | Answer Relevance |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `rag_eval_dataset.json` | `offline` / `test_deterministic` + Groq | 7 | 1.0000 | 0.9524 | **0.7381** | Unavailable (no dedicated relevance judge) |

*Observation:* Measured end-to-end generation faithfulness (`0.7381`) differs substantially from retrieval chunk precision (`0.9524`), confirming why retrieval and generation metrics must never be aliased.

## 3. Live PostgreSQL + FastEmbed Benchmark (`--postgres`, 2026-12-05)

Executed against PostgreSQL 16 (`pgvector` 0.8.7 HNSW cosine index + generated `tsvector` GIN full-text index) using `BAAI/bge-small-en-v1.5`:

```bash
cd backend
EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_realistic_corpus.json --postgres --k 3
```

Configuration: `min_similarity=0.60`, `high_similarity_bypass=0.70`, `require_fts=true`, `RRF k=60`, `corpus_notes=25`, `corpus_chunks=100`, `index_latency_ms=12055.97`, `avg_retrieval_latency_ms=16.77`:

| Dataset | Backend / Provider | Recall@1 | Recall@3 | MRR | Chunk Precision@3 | Neg. Rejection | Verifier F1 | Gen. Faithfulness |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `rag_realistic_corpus.json` | `postgres` / `fastembed` (`BAAI/bge-small-en-v1.5`) | **0.8908** | **0.9713** | **0.9828** | **0.8391** | **1.0000** | **0.9091** | Unavailable (retrieval-only) |

## 4. Historical FastEmbed Semantic Benchmarks (`BAAI/bge-small-en-v1.5`, Offline)

Previously recorded with `BAAI/bge-small-en-v1.5` (`min_similarity=0.60`), motivating the production adoption of `RAG_HIGH_SIMILARITY_BYPASS=0.70`:

| Gate Variant | Golden F1 | Golden Recall@3 | Golden Neg. Rej. | Held-Out F1 | Held-Out Recall@3 | Held-Out Neg. Rej. |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `(a) sim >= 0.60 AND fts hit` (previous) | 1.0000 | 0.9821 | 1.0000 | 0.8182 | 0.7500 | 0.8750 |
| `(b) sim >= 0.70 OR (sim >= 0.60 AND fts hit)` (current) | **1.0000** | **0.9821** | **1.0000** | **0.8571** | **0.7500** | **1.0000** |
| `(c) rerank_score >= -2.0` | 0.9818 | 0.9107 | 1.0000 | 0.6667 | 0.5000 | 1.0000 |

## 5. Claim Verifier Evaluation (`cv01`–`cv12` in `rag_golden_set.json`)

Evaluated on 12 planted claim-verification cases (6 supported, 6 unsupported). Raw Groq responses (`12/12` calls, `0` lexical fallbacks) are logged in [`docs/judge-raw.md`](judge-raw.md):

| Verifier | Model / Heuristic | TP | FP | FN | TN | Precision | Recall | F1 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `LexicalNLIClaimVerifier` | Token overlap (`0.30`) + numeric + citation ID | 4 | 0 | 2 | 6 | 1.0000 | 0.6667 | 0.8000 |
| `LLMJudgeClaimVerifier` (tightened) | Groq `qwen/qwen3.8-27b` (`supporting_span` + entity/number/mechanism) | 6 | 0 | 0 | 6 | **1.0000** | **1.0000** | **1.0000** |
