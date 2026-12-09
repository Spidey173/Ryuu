# Ryuu — Citation-Verified Hybrid RAG Markdown Workspace

**Ryuu** is a production-hardened, citation-verified AI Markdown workspace built with **FastAPI, SQLAlchemy 2.0, PostgreSQL 16 (`pgvector` + native FTS), Redis 7, and strict TypeScript React 18 + CodeMirror 6**.

### Why Ryuu Exists

Ordinary LLM note search fails in predictable ways: dense-only vector search misses exact identifiers (error codes, SQL clauses, API headers) while hallucinating plausible-sounding answers on out-of-scope questions, naive background indexing corrupts search results during rapid edits, and treating retrieved user notes as trusted prompt text opens the door to indirect prompt injection.

Ryuu solves these problems end to end:
- **Hybrid RAG + High-Similarity Gate:** Combines `pgvector` HNSW cosine similarity with native PostgreSQL `tsvector` GIN full-text search via Reciprocal Rank Fusion (`k=60`) and a configurable answering gate (`similarity >= 0.70 OR (similarity >= 0.60 AND FTS hit)`) to balance zero-overlap recall against out-of-scope refusal.
- **Inline Citation Verification:** Enforces inline `[Chunk: <chunk_id>]` citations on every synthesized claim, verifies each claim against its cited chunk, and surfaces unsupported-claim warnings directly in the UI.
- **Reliable Concurrent Writes & Indexing:** Backs note edits with atomic SQL Optimistic Concurrency Control (OCC) and a lease-fenced PostgreSQL transactional outbox so edits never block on embedding inference and stale workers can never overwrite newer vectors.
- **Honest, Reproducible Evals:** Strictly separates retrieval metrics (`Recall@3`, `MRR`, `Chunk Precision@3`, `Negative Rejection Rate`, `Verifier F1`) from answer-generation metrics, with both offline and production-faithful PostgreSQL (`--postgres`) evaluation modes.

## Architecture

```mermaid
flowchart TD
    Client["React 18 + Strict TypeScript + CodeMirror 6 (In-Memory JWT + HttpOnly Cookie)"]
    API["FastAPI API (OTel Tracing + Prometheus + Redis Lua Rate Limiter + CSRF)"]
    OCC["Atomic SQL OCC (UPDATE ... WHERE version = :v RETURNING version)"]
    Outbox["PostgreSQL Outbox (indexing_jobs + SKIP LOCKED + lease_token)"]
    Worker["Background Worker (Stale-Version Guard + Exponential Backoff)"]
    RAG["Hybrid Search (pgvector HNSW + Generated tsvector GIN + RRF + Reranker)"]
    Verifier["Claim Verifier (Inline [Chunk: id] Entailment + /evals Gate)"]
    DB[("PostgreSQL 16 + pgvector")]
    Redis[("Redis 7")]

    Client -- "HTTPS / REST / SSE + X-CSRF-Token" --> API
    API <--> Redis
    API --> OCC
    OCC -- "Same TX" --> Outbox
    OCC --> DB
    Outbox --> Worker
    Worker --> DB
    API --> RAG
    RAG --> DB
    RAG --> Verifier
```

### Note Update & Lease-Fenced Outbox Indexing Sequence

```mermaid
sequenceDiagram
    autonumber
    participant Client as React Editor
    participant API as FastAPI API
    participant DB as PostgreSQL (pgvector + FTS)
    participant Worker as Outbox Worker
    participant Embed as Embedding Provider

    Client->>API: PATCH /api/notes/{id} (content, expected version v)
    API->>DB: BEGIN TX
    API->>DB: UPDATE notes SET ..., version = v + 1 WHERE id = :id AND version = :v RETURNING version
    alt Version mismatch (0 rows)
        DB-->>API: Empty result
        API-->>Client: HTTP 409 Conflict + authoritative server_note
    else Version matched (v + 1)
        API->>DB: INSERT INTO indexing_jobs (note_id, target_version = v + 1, status = 'pending')
        API->>DB: COMMIT TX
        API-->>Client: HTTP 200 OK (version = v + 1)
    end

    Worker->>DB: SELECT ... FROM indexing_jobs WHERE status = 'pending' FOR UPDATE SKIP LOCKED
    Worker->>DB: UPDATE indexing_jobs SET status = 'processing', lease_token = :tok, lease_expires_at = ...
    Worker->>Embed: Compute chunk embeddings (outside DB row locks)
    Embed-->>Worker: L2-normalized 384-d vectors

    Worker->>DB: BEGIN TX
    Worker->>DB: SELECT indexing_jobs FOR UPDATE (verify lease_token & status == 'processing')
    Worker->>DB: SELECT notes FOR UPDATE (verify version == target_version & not archived)
    Worker->>DB: DELETE old note_embeddings + INSERT new vectors & generated tsvector
    Worker->>DB: UPDATE indexing_jobs SET status = 'completed'
    Worker->>DB: COMMIT TX

    Note over DB: Note is now atomically searchable via pgvector HNSW + tsvector GIN
```

## Hard Problems Solved

- **Atomic Optimistic Concurrency Control (OCC):** `PATCH /api/notes/{id}` executes a single conditional `UPDATE notes SET ..., version = version + 1 WHERE id = :id AND user_id = :uid AND version = :expected RETURNING version`. Concurrent stale writers receive `HTTP 409 Conflict` with the authoritative `server_note` and a three-way resolution modal (`Discard`, `Merge`, `Overwrite`).
- **Lease-Fenced Transactional Outbox:** Note saves never block on embedding inference; writes atomically enqueue an `indexing_jobs` row. Workers claim jobs via `SELECT ... FOR UPDATE SKIP LOCKED` with a unique `lease_token` and `lease_generation`, compute embeddings outside DB row locks, and fence final vector + job-completion commits against expired or split-brain workers.
- **SSE Connection-Pool Safety:** Streaming endpoints (`POST /api/ai/stream`) and `ask-vault` load a detached `NoteSnapshot` in a short-lived `SessionLocal()` off the event loop and close the SQLAlchemy connection *before* awaiting Groq HTTP calls or returning `StreamingResponse`, preventing pool exhaustion under slow clients.
- **Prompt-Injection Defense & Strict Input Validation:** Retrieved notes are treated as untrusted evidence enclosed in `<retrieved_notes>` XML boundaries with delimiter escaping, paired with explicit trust-boundary system instructions. Pydantic validates query length (`1–1000` chars) and custom prompts (`<= 2000` chars).
- **Citation Verification & Honest Evaluation Gate:** Every RAG answer requires inline `[Chunk: <chunk_id>]` citations. `ClaimVerifier` (`backend/app/services/citation_verifier.py`) checks each claim against its cited chunk and flags unsupported statements in the UI. `/evals` tracks per-user retrieval metrics (`Recall@3`, `MRR`, `Chunk Precision@3`, `Negative Rejection Rate`, `Verifier F1`) and explicitly marks unmeasured answer-generation metrics as unavailable rather than aliasing retrieval scores.
- **Hardened Cookie Auth, Trusted-Proxy Rate Limiting & Eval Access Control:** Short-lived access tokens live strictly in JS memory; rotating SHA-256 refresh tokens use `HttpOnly; SameSite=Strict` cookies with family reuse detection and double-submit `X-CSRF-Token` validation. `RedisSlidingWindowRateLimiter` ignores client-supplied `X-Forwarded-For` headers unless `TRUST_PROXY_HEADERS=true` and the peer IP belongs to `TRUSTED_PROXY_CIDRS` (walking chains right-to-left to defeat header spoofing). Evaluation execution is thread-offloaded, concurrency-bounded, user-scoped, and restricted to `EVAL_ADMIN_EMAILS` in production.

## Visual Demonstrations

Captured against a live local Ryuu stack (`PostgreSQL 16 + pgvector`, `Redis 7`, `FastAPI`, `React 18 + Vite`):

### 1. CodeMirror 6 Markdown Editor (Split View)
Split-pane Markdown editing with syntax highlighting, live rendered preview, word count, and RAG indexing status.

![CodeMirror 6 Markdown Editor](docs/assets/01-markdown-editor.png)

### 2. Vault Copilot with Grounded Citations & Semantic Similarity
Hybrid `pgvector` + `tsvector` retrieval surfacing inline `[Chunk: id]` citations, rank badges, semantic similarity scores, and 100% claim-verification confirmation.

![Vault Copilot with Citations](docs/assets/02-vault-copilot-citations.png)

### 3. Unsupported-Claim Verification Warning
`ClaimVerifier` flags statements not entailed by the cited source chunks directly inside the Vault Copilot drawer.

![Unsupported-Claim Warning Banner](docs/assets/03-unsupported-claim-warning.png)

### 4. Optimistic Concurrency Control (`HTTP 409 Conflict`) Modal
Side-by-side diff resolution (`Discard Mine`, `Merge & Keep Both`, `Overwrite Server`) triggered when concurrent edits collide on note `version`.

![OCC 409 Conflict Resolution Modal](docs/assets/04-occ-conflict-resolution.png)

## RAG Evaluation Results

Measured reproducibly via [`backend/evals/evaluate_rag.py`](backend/evals/evaluate_rag.py) (`k=3`, `RRF k=60`; see [`docs/eval-results.md`](docs/eval-results.md) for methodology, offline vs. `--postgres` commands, and full results):

| Dataset | Provider / Mode | Recall@1 | Recall@3 | MRR | Chunk Precision@3 | Neg. Rejection | Verifier F1 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Standard (`rag_eval_dataset.json`, 8 notes) | `test_deterministic` / `hybrid_rrf` | 1.0000 | 1.0000 | 1.0000 | 0.9524 | 1.0000 | N/A |
| Golden Gate (`rag_golden_set.json`, 10 notes, 36 queries) | `test_deterministic` / `hybrid_rrf` | 0.9107 | 0.9821 | 0.9821 | 0.8274 | 1.0000 | 0.8000 |
| Held-Out (`rag_heldout_set.json`, 20 queries) | `test_deterministic` / `hybrid_rrf` | 0.5000 | 0.5000 | 0.5000 | 0.4167 | 0.8750 | N/A |
| Realistic Corpus (`rag_realistic_corpus.json`, 25 notes, 100 chunks) | `test_deterministic` / `hybrid_rrf` | 0.9080 | 0.9195 | 0.9655 | 0.7471 | 0.8750 | 0.9091 |
| Realistic Corpus (`rag_realistic_corpus.json`, 25 notes, 100 chunks) | `fastembed` (`bge-small-en-v1.5`) / `--postgres` (`pgvector` HNSW + `tsvector` GIN) | 0.8908 | 0.9713 | 0.9828 | 0.8391 | 1.0000 | 0.9091 |
| Golden Gate (`rag_golden_set.json`) | `fastembed` (`bge-small-en-v1.5`) / `hybrid_rrf` | 0.8929 | 0.9821 | 0.9643 | 0.5060 | 1.0000 | 0.8000 |

**Live End-to-End Generation vs. Retrieval:** In the live Groq `--eval-generation` benchmark on `rag_eval_dataset.json` (see [`docs/eval-results.md`](docs/eval-results.md)), retrieval achieved **Chunk Precision@3: `0.9524`** while live synthesized answers achieved **Live Groq Generation Faithfulness: `0.7381`**. Retrieval precision measures whether the top-ranked chunks come from relevant notes, whereas generation faithfulness measures whether every synthesized claim is strictly entailed by those chunks—demonstrating why retrieval and generation metrics must be tracked separately.

*Note:* Answer-generation metrics (`Generation Faithfulness`, `Answer Relevance`) are explicitly reported as unavailable during retrieval-only evaluations and are only populated when `--eval-generation` synthesizes real answers via Groq.

### Production-Faithful PostgreSQL Evaluation

To benchmark the actual production `pgvector` HNSW + native `tsvector` GIN `hybrid_search` implementation (rather than in-memory offline BM25):

```bash
docker compose up -d db
cd backend && alembic upgrade head
EMBEDDING_PROVIDER=fastembed PYTHONPATH=. python evals/evaluate_rag.py --dataset evals/rag_realistic_corpus.json --postgres --k 3
```

## Known Limitations

- **Retrieval-Only Default Evals:** By default, `evaluate_rag.py` and `POST /api/ai/evals/run` evaluate retrieval + claim verification without invoking a live LLM. End-to-end generation faithfulness requires `--eval-generation` with `GROQ_API_KEY`.
- **Claim Verifier Trade-Off:** `LexicalNLIClaimVerifier` achieves `Precision = 1.0000`, `Recall = 0.6667`, `F1 = 0.8000` on `cv01`–`cv12` (missing entity substitutions `cv02`, `cv05`). `LLMJudgeClaimVerifier` (`qwen/qwen3.8-27b`, [`docs/judge-raw.md`](docs/judge-raw.md)) reaches `F1 = 1.0000` at `+600–1100 ms` Groq latency.
- **In-Process Load Benchmarks:** Numbers in [`LOAD_TEST.md`](LOAD_TEST.md) were measured in-process via `httpx.ASGITransport` + SQLite `QueuePool` (`pool_size=2, max_overflow=2`) rather than against live PostgreSQL + Groq SSE via `k6`.

## Localhost Setup (macOS, Linux, Windows)

Ryuu is configured to run exclusively on `localhost` (`http://localhost:5173` for the frontend, `http://localhost:8000` for the FastAPI backend, and `http://localhost:8000/api` for API endpoints).

### Prerequisites
- **Node.js** `>= 20.0.0` (see `.nvmrc`; `npm >= 10`)
- **Python** `3.11–3.13` (see `.python-version`; `fastembed`/`onnxruntime` wheels do not yet support Python 3.14)
- **Docker** & **Docker Compose** (for local PostgreSQL 16 + `pgvector` and Redis 7)

### Option A: Docker Compose (Backend + DB + Redis) + Local Frontend

```bash
git clone <your-repo-url>
cd Ryuu
cp .env.example .env            # Windows PowerShell: Copy-Item .env.example .env
# Edit .env and set GROQ_API_KEY
docker compose up -d --build
```

Then start the frontend:
```bash
cd frontend
cp .env.example .env            # Windows PowerShell: Copy-Item .env.example .env
npm ci
npm run dev
```

Open `http://localhost:5173` (backend runs on `http://localhost:8000`, API at `http://localhost:8000/api`).

### Option B: Local Native Backend + Frontend

1. **Start PostgreSQL (`pgvector`) & Redis:**
   ```bash
   docker compose up -d db redis
   ```
2. **Create a Python virtual environment, install dependencies, and migrate:**
   - **macOS / Linux:**
     ```bash
     cd backend
     python3.11 -m venv .venv
     source .venv/bin/activate
     pip install -r requirements.txt
     alembic upgrade head
     uvicorn app.main:app --reload --port 8000
     ```
   - **Windows (PowerShell):**
     ```powershell
     cd backend
     py -3.11 -m venv .venv
     .\.venv\Scripts\Activate.ps1
     pip install -r requirements.txt
     alembic upgrade head
     uvicorn app.main:app --reload --port 8000
     ```
3. **Optional — run the standalone outbox indexing worker** (in a second terminal from `backend/` with `.venv` active):
   - **macOS / Linux:** `PYTHONPATH=. python -m app.worker`
   - **Windows (PowerShell):** `$env:PYTHONPATH="."; python -m app.worker`
4. **Install and run the frontend** (in a separate terminal):
   ```bash
   cd frontend
   npm ci
   npm run dev
   ```

### Tests, Linting & Builds

- **Frontend (all OSes):**
  ```bash
  cd frontend
  npm run lint && npm run typecheck && npm test && npm run build
  ```
- **Backend unit tests (no Postgres required):**
  - **macOS / Linux:** `make test-unit`
  - **Windows (PowerShell):** `cd backend; $env:EMBEDDING_PROVIDER="test_deterministic"; $env:PYTHONPATH="."; pytest --noconftest tests/test_unit_core.py tests/test_security_and_rag_improvements.py -v`
- **Full backend integration suite (requires Docker Postgres + Redis):** `make test`
- **Playwright E2E tests** (install browser binaries once per OS):
  ```bash
  cd e2e
  npm ci
  npx playwright install
  npm test
  ```

## Architecture Decision Records & Observability

- [ADR-001: Configurable Embeddings & Model Versioning](docs/adr/001-embedding-provider-and-versioning.md)
- [ADR-002: Atomic SQL OCC & Outbox Indexing](docs/adr/002-atomic-occ-and-outbox-indexing.md)
- [ADR-003: PyJWT & Rotating Refresh Tokens](docs/adr/003-jwt-refresh-rotation.md)
- [ADR-004: HttpOnly SameSite=Strict Cookies, CSRF & Redis Rate Limiting](docs/adr/004-httponly-cookies-and-observability.md)
- [ADR-005: Distributed Worker Lease Fencing & SSE Pool Safety](docs/adr/005-distributed-scaling-and-fencing.md)
- [ADR-006: Native PostgreSQL FTS, RRF & Pluggable Reranker](docs/adr/006-postgres-fts-rrf-and-reranker.md)
- [ADR-007: Inline Chunk Citations, Claim Verification & Golden-Set Gate](docs/adr/007-citation-verification-and-evals.md)
- [ADR-008: OpenTelemetry Tracing & Prometheus Metrics](docs/adr/008-opentelemetry-and-prometheus.md)
- Grafana Dashboard: [`docs/grafana/ryuu-dashboard.json`](docs/grafana/ryuu-dashboard.json) | Load Testing: [`LOAD_TEST.md`](LOAD_TEST.md)

## License

[MIT License](LICENSE) — crafted by [Pruthvi R](https://github.com/Spidey173).
