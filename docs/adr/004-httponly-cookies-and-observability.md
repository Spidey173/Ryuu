# ADR-004: HttpOnly SameSite=Strict Cookies, CSRF Double-Submit, and Redis Rate Limiting

## Status
Accepted & Implemented (2026-12-01)

## 1. Refresh Token Storage: In-Memory Access + `HttpOnly; SameSite=Strict` Refresh Cookie
Ryuu stores the short-lived JWT access token (`15m` TTL) **strictly in JavaScript memory** (`frontend/src/services/api.ts`) and stores the rotating refresh token in an **`HttpOnly; Secure; SameSite=Strict`** cookie scoped to `Path=/api/auth`.

### Security Guarantees
- **XSS mitigation**: Neither the access token nor the refresh token is persisted in `localStorage` or `sessionStorage`. Even if an XSS payload executes, it cannot read the `HttpOnly` refresh cookie.
- **CSRF defense**: `SameSite=Strict` prevents cross-site requests from attaching the refresh cookie, and `POST /api/auth/refresh` + cookie-backed `POST /api/auth/logout` additionally enforce **double-submit CSRF verification** (`X-CSRF-Token` header compared via `hmac.compare_digest` against the `ryuu_csrf_token` cookie).
- **Cross-tab rotation**: Tabs coordinate refresh calls using `navigator.locks` + `BroadcastChannel('ryuu_auth_sync')` so sibling tabs reuse the newly rotated in-memory access token without triggering server-side refresh-token reuse detection.

## 2. Distributed Redis Sliding-Window Rate Limiter
`RedisSlidingWindowRateLimiter` (`backend/app/core/rate_limit.py`) executes an atomic Lua sorted-set sliding window (`ZREMRANGEBYSCORE` + `ZCARD` + `ZADD` + `PEXPIRE`) per IP and per authenticated user:
- **Auth endpoints (`/api/auth/login`, `/signup`, `/refresh`)**: **Fail closed (`HTTP 503`)** if Redis is unreachable so brute-force protection is never silently bypassed.
- **Read / Write / AI endpoints**: **Fail open** with structured warning logs and `rate_limit.fallback_open` metric increments so transient Redis outages do not take down user workflows.

## 3. Process-Local Observability Audit
- `MetricsRegistry` (`backend/app/core/observability.py`) remains in-process until Phase 5's OpenTelemetry + Prometheus multiprocess/collector migration.
