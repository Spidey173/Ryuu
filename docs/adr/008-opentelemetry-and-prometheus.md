# ADR-008: OpenTelemetry Distributed Tracing and Prometheus Metrics

## Status
Accepted & Implemented (2026-12-01)

## Decision
1. **OpenTelemetry End-to-End Tracing**:
   - `configure_otel()` initializes `TracerProvider` with optional OTLP HTTP export (`OTEL_EXPORTER_OTLP_ENDPOINT`) and instruments FastAPI, SQLAlchemy, and HTTPX.
   - Custom spans cover `ryuu.rag.hybrid_search` and `ryuu.outbox.execute_job`.
   - `StructuredJsonFormatter` automatically injects active `trace_id` and `span_id` into every JSON log line for log-to-trace correlation.
2. **Prometheus Multiprocess-Ready Metrics**:
   - `prometheus_client` exports counters, histograms, and gauges at `GET /api/metrics/prometheus` (supporting `PROMETHEUS_MULTIPROC_DIR` for multi-worker Uvicorn/Gunicorn), alongside a Grafana dashboard at `docs/grafana/ryuu-dashboard.json`.
