import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import ai, auth, dashboard, notes, tags
from app.core.config import settings
from app.core.observability import (
    configure_logging,
    configure_otel,
    metrics,
    render_prometheus_metrics,
    request_id_ctx,
)
from app.db.database import engine as db_engine, get_db
from app.services.indexing_service import get_queue_depth, run_indexing_worker_loop

configure_logging(settings.LOG_LEVEL)
logger = logging.getLogger(__name__)


def _validate_startup_config() -> None:
    settings.validate_production_settings()


def _apply_security_headers(response: Response, path: str) -> None:
    """Attach defensive HTTP security headers to every API response."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if path.startswith(("/api/docs", "/api/redoc")):
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    else:
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        )
    if settings.ENV.lower() == "production":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    _validate_startup_config()
    stop_event = asyncio.Event()
    worker_task = None

    should_run_worker = (
        settings.INDEXING_WORKER_ENABLED
        and settings.ENV.lower() != "test"
        and not os.environ.get("PYTEST_CURRENT_TEST")
    )
    if should_run_worker:
        worker_task = asyncio.create_task(run_indexing_worker_loop(stop_event))

    try:
        yield
    finally:
        if worker_task is not None:
            stop_event.set()
            try:
                await asyncio.wait_for(worker_task, timeout=5.0)
            except asyncio.TimeoutError:
                worker_task.cancel()


app = FastAPI(
    title="Ryuu API",
    description="Production-grade AI-powered Markdown workspace with Hybrid RAG and atomic OCC",
    version="2.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    lifespan=lifespan,
)
configure_otel(app, db_engine)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-CSRF-Token"],
    expose_headers=["X-Request-ID", "X-Total-Count"],
)


@app.middleware("http")
async def observability_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    token = request_id_ctx.set(req_id)
    start = time.perf_counter()
    try:
        response: Response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000
        response.headers["X-Request-ID"] = req_id
        _apply_security_headers(response, request.url.path)
        metrics.inc("http.requests_total")
        if response.status_code >= 500:
            metrics.inc("http.errors_5xx")
        elif response.status_code >= 400:
            metrics.inc("http.errors_4xx")
        metrics.observe_ms("http.request_duration", duration_ms)
        logger.info(
            "HTTP request completed",
            extra={
                "structured": {
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": round(duration_ms, 2),
                }
            },
        )
        return response
    except Exception:
        metrics.inc("http.errors_5xx")
        logger.exception(
            "Unhandled HTTP exception",
            extra={"structured": {"method": request.method, "path": request.url.path}},
        )
        raise
    finally:
        request_id_ctx.reset(token)


# Register routers
app.include_router(auth.router, prefix="/api")
app.include_router(notes.router, prefix="/api")
app.include_router(tags.router, prefix="/api")
app.include_router(ai.router, prefix="/api")
app.include_router(dashboard.router, prefix="/api")


@app.get("/api/health")
def health() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok", "service": "ryuu-api", "version": app.version}


@app.get("/api/ready")
def readiness(response: Response, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Readiness probe verifying PostgreSQL connectivity and pgvector extension."""
    start = time.perf_counter()
    try:
        ext = db.execute(text("SELECT extname FROM pg_extension WHERE extname = 'vector'")).scalar()
        db_ms = round((time.perf_counter() - start) * 1000, 2)
        metrics.observe_ms("db.healthcheck", db_ms)
        if ext != "vector":
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "degraded", "database": "connected", "pgvector": "missing", "db_latency_ms": db_ms}
        return {
            "status": "ready",
            "database": "connected",
            "pgvector": "enabled",
            "embedding_provider": settings.EMBEDDING_PROVIDER,
            "embedding_model": settings.EMBEDDING_MODEL,
            "db_latency_ms": db_ms,
        }
    except Exception:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable", "database": "error"}


@app.get("/api/metrics")
def get_metrics(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    """
    Protected operational metrics snapshot including indexing queue depth and DB pool status.
    - In production: requires X-Metrics-Key header matching METRICS_API_KEY (fails closed if unset).
    - In development/test: accepts matching X-Metrics-Key OR a valid Bearer JWT access token.
    """
    from app.core.security import decode_access_token
    from app.db.database import engine as db_engine

    provided_key = request.headers.get("X-Metrics-Key", "")
    authorized = False
    if settings.METRICS_API_KEY and provided_key == settings.METRICS_API_KEY:
        authorized = True
    elif settings.ENV.lower() != "production":
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer ") and decode_access_token(auth_header[7:]):
            authorized = True

    if not authorized:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Metrics endpoint requires valid X-Metrics-Key or authentication",
        )

    snap = metrics.snapshot()
    try:
        snap["indexing_queue"] = get_queue_depth(db)
    except Exception:
        snap["indexing_queue"] = {"error": "unavailable"}

    pool = db_engine.pool
    pool_stats: dict[str, Any] = {"pool_class": type(pool).__name__}
    for attr in ("size", "checkedin", "checkedout", "overflow"):
        fn = getattr(pool, attr, None)
        if callable(fn):
            try:
                pool_stats[attr] = fn()
            except Exception:
                pass
    snap["db_pool"] = pool_stats
    return snap


@app.get("/api/metrics/prometheus")
def get_prometheus_metrics(request: Request, db: Session = Depends(get_db)) -> Response:
    """Prometheus exposition endpoint (supports PROMETHEUS_MULTIPROC_DIR)."""
    from app.core.security import decode_access_token

    provided_key = request.headers.get("X-Metrics-Key", "")
    authorized = False
    if settings.METRICS_API_KEY and provided_key == settings.METRICS_API_KEY:
        authorized = True
    elif settings.ENV.lower() != "production":
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer ") and decode_access_token(auth_header[7:]):
            authorized = True
    if not authorized:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Metrics auth required")

    queue_depth = None
    try:
        queue_depth = get_queue_depth(db)
    except Exception:
        pass
    pool = db_engine.pool
    pool_stats: dict[str, Any] = {}
    for attr in ("size", "checkedin", "checkedout", "overflow"):
        fn = getattr(pool, attr, None)
        if callable(fn):
            try:
                pool_stats[attr] = fn()
            except Exception:
                pass
    payload, content_type = render_prometheus_metrics(queue_depth=queue_depth, pool_stats=pool_stats)
    return Response(content=payload, media_type=content_type)
