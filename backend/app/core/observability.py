import contextvars
import json
import logging
import os
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    multiprocess,
)

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "hashed_password",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "api_key",
        "groq_api_key",
        "gemini_api_key",
        "embedding_api_key",
        "secret_key",
        "content",
        "chunk_text",
    }
)

_PROM_REGISTRY = CollectorRegistry()
if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
    multiprocess.MultiProcessCollector(_PROM_REGISTRY)  # type: ignore[no-untyped-call]

PROM_REQUESTS_TOTAL = Counter(
    "ryuu_requests_total",
    "Total HTTP requests and operational events",
    ["metric_name"],
    registry=_PROM_REGISTRY,
)
PROM_DURATION_MS = Histogram(
    "ryuu_operation_duration_ms",
    "Operation latency in milliseconds",
    ["metric_name"],
    buckets=(5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 15000),
    registry=_PROM_REGISTRY,
)
PROM_OUTBOX_QUEUE_DEPTH = Gauge(
    "ryuu_outbox_queue_depth",
    "Current indexing outbox jobs by status",
    ["status"],
    registry=_PROM_REGISTRY,
)
PROM_OUTBOX_LAG_SECONDS = Gauge(
    "ryuu_outbox_oldest_pending_seconds",
    "Age in seconds of oldest pending outbox job",
    registry=_PROM_REGISTRY,
)
PROM_DB_POOL = Gauge(
    "ryuu_db_pool_connections",
    "SQLAlchemy connection pool gauges",
    ["state"],
    registry=_PROM_REGISTRY,
)


def configure_otel(app: Any = None, db_engine: Any = None) -> None:
    """Initialize OpenTelemetry TracerProvider and auto-instrument FastAPI, SQLAlchemy, and HTTPX."""
    resource = Resource.create({"service.name": "ryuu-api", "service.version": "2.1.0"})
    provider = TracerProvider(resource=resource)
    otlp_endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint)))
    trace.set_tracer_provider(provider)

    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        httpx_instrumentor: Any = HTTPXClientInstrumentor
        httpx_instrumentor().instrument()
    except Exception:
        pass

    if app is not None:
        try:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

            FastAPIInstrumentor.instrument_app(app)
        except Exception:
            pass

    if db_engine is not None:
        try:
            from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

            sqla_instrumentor: Any = SQLAlchemyInstrumentor
            sqla_instrumentor().instrument(engine=db_engine)
        except Exception:
            pass


def get_tracer(name: str = "ryuu") -> trace.Tracer:
    return trace.get_tracer(name)


def inject_traceparent() -> Optional[str]:
    """Serialize the current active OTel span context as a W3C traceparent string."""
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    carrier: Dict[str, str] = {}
    TraceContextTextMapPropagator().inject(carrier)
    return carrier.get("traceparent")


def extract_trace_link(traceparent: Optional[str]) -> Optional[trace.Link]:
    """Build an OTel span Link pointing back to the originating request's traceparent."""
    if not traceparent:
        return None
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    ctx = TraceContextTextMapPropagator().extract({"traceparent": traceparent})
    span_ctx = trace.get_current_span(ctx).get_span_context()
    if span_ctx and span_ctx.is_valid:
        return trace.Link(span_ctx)
    return None


def _current_trace_context() -> Dict[str, str]:
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and ctx.is_valid:
        return {
            "trace_id": format(ctx.trace_id, "032x"),
            "span_id": format(ctx.span_id, "016x"),
        }
    return {}


def _redact_dict(data: Dict[str, Any]) -> Dict[str, Any]:
    redacted: Dict[str, Any] = {}
    for k, v in data.items():
        if k.lower() in SENSITIVE_KEYS:
            redacted[k] = "[REDACTED]"
        elif isinstance(v, dict):
            redacted[k] = _redact_dict(v)
        else:
            redacted[k] = v
    return redacted


class StructuredJsonFormatter(logging.Formatter):
    """Structured JSON log formatter with request correlation IDs, OTel trace IDs, and secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get(),
            "message": record.getMessage(),
        }
        payload.update(_current_trace_context())
        extra_fields = getattr(record, "structured", None)
        if isinstance(extra_fields, dict):
            payload.update(_redact_dict(extra_fields))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.setFormatter(StructuredJsonFormatter())
    root.handlers = [handler]


class MetricsRegistry:
    """Thread-safe metrics registry backed by Prometheus counters/histograms + in-process summary."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._counters: Dict[str, int] = defaultdict(int)
            self._latencies_ms: Dict[str, list[float]] = defaultdict(list)
            self._started_at = time.monotonic()

    def inc(self, name: str, value: int = 1) -> None:
        PROM_REQUESTS_TOTAL.labels(metric_name=name).inc(value)
        with self._lock:
            self._counters[name] += value

    def observe_ms(self, name: str, duration_ms: float) -> None:
        PROM_DURATION_MS.labels(metric_name=name).observe(duration_ms)
        with self._lock:
            samples = self._latencies_ms[name]
            samples.append(round(duration_ms, 2))
            if len(samples) > 1000:
                del samples[: len(samples) - 1000]

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            latency_summary: Dict[str, Dict[str, float]] = {}
            for name, vals in self._latencies_ms.items():
                if not vals:
                    continue
                ordered = sorted(vals)
                p95_idx = min(len(ordered) - 1, int(0.95 * len(ordered)))
                latency_summary[name] = {
                    "count": len(ordered),
                    "avg_ms": round(sum(ordered) / len(ordered), 2),
                    "p95_ms": ordered[p95_idx],
                    "max_ms": ordered[-1],
                }
            return {
                "uptime_seconds": round(time.monotonic() - self._started_at, 1),
                "counters": dict(self._counters),
                "latencies": latency_summary,
            }


def render_prometheus_metrics(
    queue_depth: Optional[Dict[str, Any]] = None, pool_stats: Optional[Dict[str, Any]] = None
) -> tuple[bytes, str]:
    if queue_depth:
        for st in ("pending", "processing", "completed", "failed", "superseded"):
            if st in queue_depth and isinstance(queue_depth[st], (int, float)):
                PROM_OUTBOX_QUEUE_DEPTH.labels(status=st).set(float(queue_depth[st]))
        lag = queue_depth.get("oldest_pending_age_seconds")
        PROM_OUTBOX_LAG_SECONDS.set(float(lag) if isinstance(lag, (int, float)) else 0.0)
    if pool_stats:
        for st in ("size", "checkedin", "checkedout", "overflow"):
            if st in pool_stats and isinstance(pool_stats[st], (int, float)):
                PROM_DB_POOL.labels(state=st).set(float(pool_stats[st]))
    return generate_latest(_PROM_REGISTRY), CONTENT_TYPE_LATEST


metrics = MetricsRegistry()
