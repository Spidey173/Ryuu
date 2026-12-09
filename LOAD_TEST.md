# Ryuu Load Testing & Concurrency Benchmarks

## 1. k6 Load Test Scenarios (Full Stack via Docker Compose)
[`scripts/load_test_k6.js`](scripts/load_test_k6.js) replaces the old `/api/health` smoke test with three targeted k6 scenarios:
1. **`occ_contention`** (`10` VUs, `60` iterations): Concurrent `PATCH /api/notes/{id}` with `version: 1` verifying atomic `200 OK` vs. `409 Conflict` under contention.
2. **`hybrid_search`** (`15` VUs, `20s`): Concurrent `GET /api/notes?search=...` exercising hybrid retrieval.
3. **`sse_streams_50`** (`50` VUs, `15s`): `50` concurrent `POST /api/ai/stream` SSE streams verifying detached `NoteSnapshot` pool release.

Run against the full Docker Compose stack (PostgreSQL + pgvector, Redis, FastAPI):
```bash
docker compose up -d --build
k6 run scripts/load_test_k6.js
```

## 2. Measured Local ASGI Concurrency Benchmark (Apple Silicon, Small Pool)
Because Docker and `k6` are not running in this local sandbox, all three scenarios were executed in-process against FastAPI via `httpx.ASGITransport` backed by a bounded SQLAlchemy `QueuePool(pool_size=2, max_overflow=2)` (max `4` DB connections) on SQLite with `EMBEDDING_PROVIDER=test_deterministic` and a simulated `80 ms` (`4 x 20 ms`) SSE token stream:

| Scenario | Concurrency / Volume | Duration | Outcome / Pool Behavior | p50 | p95 | p99 | Error Rate |
| :--- | :---: | :---: | :--- | :---: | :---: | :---: | :---: |
| **`occ_contention`** (`PATCH /api/notes/{id}`) | 10 VUs / 60 reqs | 0.065 s | 1 × `200 OK`, 59 × `409 Conflict` | **7.03 ms** | **18.66 ms** | **32.57 ms** | **0.00%** (0 / 60) |
| **`hybrid_search`** (`GET /api/notes?search=...`) | 15 VUs / 150 reqs | 0.152 s | 986.8 req/s | **11.94 ms** | **32.99 ms** | **46.75 ms** | **0.00%** (0 / 150) |
| **`sse_streams_50`** (`POST /api/ai/stream`) | 50 VUs / 50 streams | 0.129 s | Max active DB conns = `4 / 4`, `0` leaked | **123.47 ms** | **126.58 ms** | **126.89 ms** | **0.00%** (0 / 50) |

> **Scope note:** In-process SQLite + `test_deterministic` + simulated `80 ms` SSE stream isolates ASGI concurrency, atomic `WHERE version = :expected` OCC handling, RRF fusion overhead, and SQLAlchemy `QueuePool` release before streaming. Production `pgvector` HNSW + `tsvector` GIN latency and upstream Groq SSE TTFT must still be measured against `docker compose up` with `k6 run scripts/load_test_k6.js`.
