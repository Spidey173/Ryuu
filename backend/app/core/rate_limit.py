import ipaddress
import logging
import threading
import time
import uuid
from typing import Any, Literal, Optional, Sequence

import redis
from fastapi import HTTPException, Request, status

from app.core.config import settings
from app.core.observability import metrics

logger = logging.getLogger(__name__)

RateLimitCategory = Literal["auth", "read", "write", "ai"]

# Atomic Redis sliding-window rate limiter using a sorted set (ZSET).
# KEYS[1] = rate-limit key
# ARGV[1] = current timestamp in ms
# ARGV[2] = window size in ms
# ARGV[3] = max requests allowed in window
# ARGV[4] = unique member id for this request
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
    return 0
end
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return 1
"""


class RedisSlidingWindowRateLimiter:
    """
    Distributed Redis-backed sliding-window rate limiter using an atomic Lua script.

    Failure policy when Redis is unavailable:
    - 'auth' endpoints: fail CLOSED (HTTP 503) to prevent brute-force/credential stuffing.
    - 'read' / 'write' / 'ai' endpoints: fail OPEN (log warning + allow) so Redis
      degradation does not cause a full outage for authenticated/read traffic.
    """

    def __init__(self, redis_url: Optional[str] = None, key_prefix: str = "ryuu:rl:") -> None:
        self._redis_url = redis_url
        self._key_prefix = key_prefix
        self._lock = threading.Lock()
        self._client: Optional[redis.Redis] = None
        self._script: Optional[Any] = None

    def _get_client(self) -> redis.Redis:
        url = self._redis_url or settings.REDIS_URL
        with self._lock:
            if self._client is None:
                self._client = redis.Redis.from_url(
                    url,
                    socket_connect_timeout=settings.REDIS_TIMEOUT_SECONDS,
                    socket_timeout=settings.REDIS_TIMEOUT_SECONDS,
                    decode_responses=True,
                )
                self._script = self._client.register_script(_SLIDING_WINDOW_LUA)
            return self._client

    def reset_client(self) -> None:
        with self._lock:
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:
                    pass
            self._client = None
            self._script = None

    def check(
        self,
        key: str,
        limit: int,
        window_seconds: int = 60,
        category: RateLimitCategory = "read",
    ) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return

        now_ms = int(time.time() * 1000)
        window_ms = int(window_seconds * 1000)
        redis_key = f"{self._key_prefix}{key}"
        member = f"{now_ms}:{uuid.uuid4().hex}"

        try:
            self._get_client()
            assert self._script is not None
            allowed = int(self._script(keys=[redis_key], args=[now_ms, window_ms, limit, member]))
        except redis.exceptions.RedisError as exc:
            if category == "auth":
                metrics.inc("rate_limit.fallback_closed")
                logger.error(
                    "Redis rate limiter unavailable on auth endpoint; failing closed",
                    extra={"structured": {"key": key, "category": category, "error": str(exc)}},
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Authentication rate-limit service temporarily unavailable.",
                ) from exc

            metrics.inc("rate_limit.fallback_open")
            logger.warning(
                "Redis rate limiter unavailable; failing open",
                extra={"structured": {"key": key, "category": category, "error": str(exc)}},
            )
            return

        if allowed == 0:
            metrics.inc("rate_limit.rejected")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please retry shortly.",
                headers={"Retry-After": str(window_seconds)},
            )

    def check_ip_and_user(
        self,
        request: Request,
        scope: str,
        ip_limit: int,
        user_id: Optional[str] = None,
        user_limit: Optional[int] = None,
        window_seconds: int = 60,
        category: RateLimitCategory = "read",
    ) -> None:
        """Enforce both per-IP and (when authenticated) per-user sliding-window limits."""
        ip_key = client_identifier(request, scope)
        self.check(ip_key, limit=ip_limit, window_seconds=window_seconds, category=category)
        if user_id and user_limit is not None:
            user_key = f"user:{user_id}:{scope}"
            self.check(user_key, limit=user_limit, window_seconds=window_seconds, category=category)

    def reset(self) -> None:
        """Clear rate-limit keys in Redis (best-effort, used in tests)."""
        try:
            client = self._get_client()
            cursor = 0
            while True:
                cursor, keys = client.scan(cursor=cursor, match=f"{self._key_prefix}*", count=200)
                if keys:
                    client.delete(*keys)
                if cursor == 0:
                    break
        except redis.exceptions.RedisError:
            pass


# Backwards-compatible alias
SlidingWindowRateLimiter = RedisSlidingWindowRateLimiter
rate_limiter = RedisSlidingWindowRateLimiter()


def _is_ip_in_trusted_cidrs(ip_str: str, trusted_cidrs: Sequence[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    for cidr in trusted_cidrs:
        try:
            network = ipaddress.ip_network(cidr.strip(), strict=False)
            if addr in network:
                return True
        except ValueError:
            continue
    return False


def resolve_client_ip(request: Request) -> str:
    """
    Resolve the client IP address safely:
    - When TRUST_PROXY_HEADERS is False (default), always use the direct socket peer IP
      and ignore client-supplied X-Forwarded-For headers.
    - When TRUST_PROXY_HEADERS is True, only honor X-Forwarded-For if the immediate peer
      belongs to TRUSTED_PROXY_CIDRS, and walk the forwarded chain right-to-left to pick
      the rightmost non-trusted IP (preventing leftmost header spoofing).
    """
    peer_host = request.client.host if request.client and request.client.host else "unknown"
    if not settings.TRUST_PROXY_HEADERS:
        return peer_host

    trusted = settings.TRUSTED_PROXY_CIDRS
    if not trusted or not _is_ip_in_trusted_cidrs(peer_host, trusted):
        return peer_host

    forwarded = request.headers.get("x-forwarded-for")
    if not forwarded:
        return peer_host

    hops = [part.strip() for part in forwarded.split(",") if part.strip()]
    for hop in reversed(hops):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not _is_ip_in_trusted_cidrs(hop, trusted):
            return hop

    return peer_host


def client_identifier(request: Request, suffix: str = "") -> str:
    host = resolve_client_ip(request)
    return f"ip:{host}:{suffix}" if suffix else f"ip:{host}"
