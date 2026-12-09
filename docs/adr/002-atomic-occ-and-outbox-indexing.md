# ADR-002: Atomic SQL Optimistic Concurrency Control & PostgreSQL Outbox Indexing

## Status
Accepted (2026-12-01)

## Context
1. **Lost Updates in OCC**: `PATCH /api/notes/{id}` previously checked `if payload.version != note.version` in Python before incrementing `note.version += 1`. Under concurrent requests, two transactions could read the same version and overwrite each other.
2. **Blocking Indexing**: `create_note` and `update_note` called `index_note_chunks()` synchronously inside the HTTP handler, coupling note-save latency and availability to embedding inference.

## Decision
1. **Atomic Database-Level OCC**: Replace the Python check with a single conditional SQL statement:
   ```sql
   UPDATE notes
   SET ..., version = version + 1, updated_at = now()
   WHERE id = :note_id AND user_id = :user_id AND version = :expected_version
   RETURNING version;
   ```
   PostgreSQL row-level locking guarantees only one concurrent writer matches `version = :expected_version`; any losing writer receives `None` and returns `HTTP 409 Conflict` with the authoritative `server_note`.
2. **PostgreSQL Transactional Outbox (`indexing_jobs`)**:
   - Note creation/updates enqueue an `indexing_jobs` row in the **same database transaction** and mark older pending jobs for that note as `superseded`.
   - Workers claim due jobs using `SELECT ... FOR UPDATE SKIP LOCKED`, making multi-worker execution safe.
   - A stale-version guard (`note.version > job.target_version`) prevents older jobs from overwriting newer embeddings.
   - Transient provider failures trigger exponential backoff retries (`base * 2^(attempts-1)`) up to `max_attempts`, then transition to `failed`.

## Trade-offs: Why PostgreSQL Outbox Instead of Redis + Celery?
- **Chosen**: PostgreSQL `indexing_jobs` with `FOR UPDATE SKIP LOCKED`.
- **Why**: Zero additional infrastructure (no Redis broker or Celery cluster to operate), true ACID atomicity between note writes and job enqueueing (impossible with Redis without an outbox anyway), and trivial deployment via Docker Compose or a standalone `python -m app.worker` process.
- **When to outgrow it**: If indexing throughput exceeds ~500 jobs/sec or requires complex DAG workflows, introduce a dedicated message broker (e.g., RabbitMQ/Redis Streams) fed by the same outbox table.
