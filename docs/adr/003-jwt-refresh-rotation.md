# ADR-003: PyJWT Migration & Rotating Refresh Tokens with Reuse Detection

## Status
Accepted (2026-12-01)

## Context
The application previously relied on `python-jose` (effectively unmaintained) and issued static 7-day access tokens (`ACCESS_TOKEN_EXPIRE_MINUTES = 10080`) with no refresh flow or server-side revocation.

## Decision
1. **Migrate to `PyJWT`** with explicit `iat`, `exp`, `jti`, and `type="access"` claims.
2. **Shorten access-token lifetime** to 30 minutes (`ACCESS_TOKEN_EXPIRE_MINUTES = 30`).
3. **Add rotating refresh tokens** (`refresh_tokens` table):
   - Tokens are stored only as SHA-256 hashes (never plaintext) and grouped by `family_id`.
   - `POST /api/auth/refresh` issues a new access + refresh token pair and marks the previous token revoked.
   - **Reuse detection**: Presenting an already-revoked refresh token revokes the entire `family_id`, mitigating stolen-token replay.
   - `POST /api/auth/logout` revokes the caller's token family server-side.
4. **Backward-compatible rollout**: Existing `TokenResponse` fields (`access_token`, `token_type`, `user`) remain unchanged while adding optional `refresh_token` and `expires_in`.

## Trade-offs
- **Frontend token storage**: Early SPA builds persisted tokens in `localStorage` for cross-origin local development; ADR-004 subsequently moved refresh tokens to `HttpOnly; SameSite=Strict` cookies and kept access tokens in memory to mitigate XSS token exfiltration.
- **In-memory rate limiting**: Sliding-window rate limiting initially protected auth and AI routes in single-process runs before ADR-004 moved rate-limit counters to Redis.
