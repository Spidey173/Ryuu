# ADR-005: Distributed Worker Lease Fencing, Non-Blocking Async DB, and Multi-Replica Scaling

## Status
Accepted (2026-12-01)

## 1. Worker Lease Fencing (`lease_token` + `lease_generation`)
Expiring leases (`locked_until`) alone prevent stuck jobs, but do not prevent split-brain writes when a paused worker (e.g., GC pause or network partition) wakes up *after* another worker has reclaimed the job.

### Protocol Implemented
1. **Claim**: `claim_next_indexing_job()` generates a fresh UUID `lease_token` and increments `lease_generation` under `SELECT ... FOR UPDATE SKIP LOCKED`.
2. **Renew**: Long-running jobs call `renew_indexing_lease(db, job_id, lease_token)` which updates `locked_until` strictly `WHERE id = :id AND status = 'processing' AND lease_token = :token`.
3. **Fenced Atomic Commit**: Embedding generation runs outside DB locks. Right before writing vectors, `index_note_chunks(..., commit=False)` acquires `SELECT ... FOR UPDATE` on `indexing_jobs` (verifying `lease_token`) and `notes` (verifying `note.version <= target_version`), replaces `note_embeddings`, and `execute_indexing_job()` marks `status = 'completed'` and executes a **single `db.commit()`**.
4. **Crash Safety**: Because vector replacement and `status = 'completed'` commit in one PostgreSQL transaction, a crash between vector write and job completion is impossible.

## 2. Non-Blocking Async DB & SSE Pool Safety
Previously, `async def` handlers in `backend/app/api/ai.py` injected `db: Session = Depends(get_db)`, holding a SQLAlchemy connection checked out for the entire duration of 30–45s SSE streams and LLM HTTP calls.
- **Fix**: `generate_insights`, `stream_synthesis`, and `ask_vault` now execute short-lived `SessionLocal()` reads/writes via `asyncio.to_thread()` and release the DB connection **before** awaiting upstream Groq HTTP requests or returning `StreamingResponse`.

## 3. Process-Local State Audit & Multi-Replica Scaling Plan

| Component | Current Storage | Multi-Replica Behavior | Scaling Upgrade Path |
| :--- | :--- | :--- | :--- |
| **PostgreSQL Outbox (`indexing_jobs`)** | PostgreSQL | **Safe** (`SKIP LOCKED` + `lease_token` fencing) | Scale `python -m app.worker` horizontally up to ~500 jobs/sec; add PgBouncer in transaction mode if >50 total DB connections. |
| **Atomic OCC (`notes.version`)** | PostgreSQL | **Safe** (row-level conditional `UPDATE`) | Scales horizontally with read replicas for `GET /api/notes` and primary for writes. |
| **Refresh Token Rotation (`refresh_tokens`)** | PostgreSQL | **Safe** (`SELECT ... FOR UPDATE` + client Web Locks / `BroadcastChannel`) | Already multi-replica safe; migrate storage to `HttpOnly; Secure; SameSite=Lax` cookies on shared parent domain. |
| **Rate Limiter (`rate_limit.py`)** | In-process memory | **Per-replica only** (effective limit becomes `N * limit`) | Swap behind `SlidingWindowRateLimiter` interface to Redis Lua sliding window once running >1 API replica. |
| **Metrics (`observability.py`)** | In-process memory | **Per-replica only** | Export Prometheus `/metrics` per pod or OTLP via `opentelemetry-instrumentation-fastapi` + `sqlalchemy` + `httpx`. |

## 4. Large-Table Production Migration Guidance
In Alembic migrations targeting large production tables (>1M rows), `op.create_index(...)` inside a transaction takes a `SHARE` lock that blocks writes. For future index additions on `note_embeddings` or `indexing_jobs`, use Alembic's `with op.get_context().autocommit_block():` paired with `postgresql_concurrently=True` (noting that `CREATE INDEX CONCURRENTLY` cannot run inside a transaction block and requires manual cleanup if interrupted).
