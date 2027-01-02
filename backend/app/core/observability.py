"""OpenTelemetry tracing and Prometheus metrics registry for TrustSQL observability."""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

ASK_STAGE_NAMES: tuple[str, ...] = (
    "retrieval",
    "llm_generation",
    "sql_validation",
    "query_execution",
    "semantic_verification",
    "result_formatting",
)

_HISTOGRAM_BUCKETS_MS: tuple[float, ...] = (
    5.0,
    10.0,
    25.0,
    50.0,
    100.0,
    250.0,
    500.0,
    1000.0,
    2500.0,
    5000.0,
    10000.0,
)

_UUID_SEGMENT_RE = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def normalize_route_path(path: str) -> str:
    """Collapse dynamic UUID segments into `/{id}` to prevent metric label cardinality explosion."""
    return _UUID_SEGMENT_RE.sub("/{id}", path)


class RingBufferSpanExporter(SpanExporter):
    """Bounded in-memory OpenTelemetry span buffer for diagnostics and integration testing."""

    def __init__(self, max_spans: int = 500) -> None:
        """Initialize thread-safe ring buffer holding up to `max_spans` recent spans."""
        self._max_spans = max_spans
        self._lock = threading.Lock()
        self._spans: list[ReadableSpan] = []

    def export(self, spans: Any) -> SpanExportResult:
        """Store exported spans in bounded FIFO buffer."""
        with self._lock:
            self._spans.extend(spans)
            if len(self._spans) > self._max_spans:
                self._spans = self._spans[-self._max_spans :]
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        """No-op shutdown."""

    def get_finished_spans(self) -> list[ReadableSpan]:
        """Return a snapshot of recorded spans."""
        with self._lock:
            return list(self._spans)

    def clear(self) -> None:
        """Clear recorded spans."""
        with self._lock:
            self._spans.clear()


_span_exporter = RingBufferSpanExporter(max_spans=500)
_otel_initialized = False
_otel_lock = threading.Lock()


def ensure_tracing_configured(service_name: str = "trustsql-backend") -> RingBufferSpanExporter:
    """Configure OpenTelemetry TracerProvider idempotently and return the span buffer."""
    global _otel_initialized
    with _otel_lock:
        if not _otel_initialized:
            current = trace.get_tracer_provider()
            if isinstance(current, TracerProvider):
                current.add_span_processor(SimpleSpanProcessor(_span_exporter))
            else:
                provider = TracerProvider(
                    resource=Resource.create({"service.name": service_name})
                )
                provider.add_span_processor(SimpleSpanProcessor(_span_exporter))
                trace.set_tracer_provider(provider)
            _otel_initialized = True
    return _span_exporter


def get_recent_spans() -> list[ReadableSpan]:
    """Return recently finished OpenTelemetry spans."""
    ensure_tracing_configured()
    return _span_exporter.get_finished_spans()


def clear_recent_spans() -> None:
    """Clear the OpenTelemetry ring buffer (used by tests)."""
    _span_exporter.clear()


@contextmanager
def trace_span(
    name: str,
    attributes: dict[str, str | int | float | bool] | None = None,
) -> Iterator[trace.Span]:
    """Start and record an OpenTelemetry span with optional attributes."""
    ensure_tracing_configured()
    tracer = trace.get_tracer("trustsql")
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for k, v in attributes.items():
                span.set_attribute(k, v)
        yield span


def _fmt_labels(labels: dict[str, str]) -> str:
    """Format Prometheus label key-value pairs safely."""
    if not labels:
        return ""
    parts: list[str] = []
    for k, v in sorted(labels.items()):
        escaped = str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        parts.append(f'{k}="{escaped}"')
    return "{" + ",".join(parts) + "}"


class MetricsRegistry:
    """Thread-safe Prometheus metrics registry for HTTP, Ask stages, DB pool, and workers."""

    def __init__(self) -> None:
        """Initialize counters and histograms."""
        self._lock = threading.Lock()
        self._http_requests: dict[tuple[str, str, str], int] = defaultdict(int)
        self._http_latency_count: dict[tuple[str, str], int] = defaultdict(int)
        self._http_latency_sum: dict[tuple[str, str], float] = defaultdict(float)

        self._ask_queries: dict[tuple[str, str], int] = defaultdict(int)
        self._stage_counts: dict[str, int] = defaultdict(int)
        self._stage_sums: dict[str, float] = defaultdict(float)
        self._stage_buckets: dict[tuple[str, float], int] = defaultdict(int)
        self._errors_total: dict[str, int] = defaultdict(int)

    def observe_http_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
    ) -> None:
        """Record an HTTP request counter and duration."""
        norm_path = normalize_route_path(path)
        status_str = str(status_code)
        with self._lock:
            self._http_requests[(method, norm_path, status_str)] += 1
            self._http_latency_count[(method, norm_path)] += 1
            self._http_latency_sum[(method, norm_path)] += max(0.0, float(duration_ms))

    def observe_ask_stage(self, stage: str, duration_ms: float) -> None:
        """Record execution duration (ms) for one of the 6 Ask pipeline stages."""
        ms = max(0.0, float(duration_ms))
        with self._lock:
            self._stage_counts[stage] += 1
            self._stage_sums[stage] += ms
            for bound in _HISTOGRAM_BUCKETS_MS:
                if ms <= bound:
                    self._stage_buckets[(stage, bound)] += 1

    def record_ask_outcome(self, *, status: str, dialect: str) -> None:
        """Increment total Ask query counter by final status and SQL dialect."""
        with self._lock:
            self._ask_queries[(status, dialect)] += 1

    def record_error(self, code: str) -> None:
        """Increment application error counter by error code."""
        with self._lock:
            self._errors_total[code or "UNKNOWN"] += 1

    @contextmanager
    def measure_stage(
        self,
        stage: str,
        timings_out: dict[str, float] | None = None,
        span_attrs: dict[str, str | int | float | bool] | None = None,
    ) -> Iterator[None]:
        """Measure wall-clock ms for `stage`, emit an OTel span, and update Prometheus histogram."""
        t0 = time.perf_counter()
        with trace_span(f"ask.{stage}", attributes=span_attrs):
            try:
                yield
            finally:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                self.observe_ask_stage(stage, elapsed_ms)
                if timings_out is not None:
                    timings_out[stage] = round(timings_out.get(stage, 0.0) + elapsed_ms, 2)

    def render_prometheus(
        self,
        *,
        db_pool_stats: dict[str, int] | None = None,
        worker_stats: dict[str, int] | None = None,
    ) -> str:
        """Render all registered metrics in Prometheus text exposition format 0.0.4."""
        lines: list[str] = [
            "# HELP trustsql_up Service liveness indicator",
            "# TYPE trustsql_up gauge",
            "trustsql_up 1",
        ]

        with self._lock:
            http_reqs = dict(self._http_requests)
            http_cnt = dict(self._http_latency_count)
            http_sum = dict(self._http_latency_sum)
            ask_q = dict(self._ask_queries)
            st_cnt = dict(self._stage_counts)
            st_sum = dict(self._stage_sums)
            st_bkt = dict(self._stage_buckets)
            errs = dict(self._errors_total)

        lines.append("# HELP trustsql_http_requests_total Total HTTP requests processed")
        lines.append("# TYPE trustsql_http_requests_total counter")
        for (method, path, status_code), count in sorted(http_reqs.items()):
            lbl = _fmt_labels({"method": method, "path": path, "status": status_code})
            lines.append(f"trustsql_http_requests_total{lbl} {count}")

        lines.append("# HELP trustsql_http_request_duration_ms HTTP request latency summary in ms")
        lines.append("# TYPE trustsql_http_request_duration_ms summary")
        for (method, path), count in sorted(http_cnt.items()):
            lbl = _fmt_labels({"method": method, "path": path})
            lines.append(f"trustsql_http_request_duration_ms_count{lbl} {count}")
            lines.append(
                f"trustsql_http_request_duration_ms_sum{lbl} {http_sum[(method, path)]:.2f}"
            )

        lines.append("# HELP trustsql_ask_queries_total Total Ask queries by status and dialect")
        lines.append("# TYPE trustsql_ask_queries_total counter")
        for (st, dial), count in sorted(ask_q.items()):
            lbl = _fmt_labels({"status": st, "dialect": dial})
            lines.append(f"trustsql_ask_queries_total{lbl} {count}")

        lines.append(
            "# HELP trustsql_ask_stage_duration_ms Ask pipeline stage execution latency in ms"
        )
        lines.append("# TYPE trustsql_ask_stage_duration_ms histogram")
        all_stages = sorted(set(ASK_STAGE_NAMES) | set(st_cnt.keys()))
        for stage in all_stages:
            total_c = st_cnt.get(stage, 0)
            total_s = st_sum.get(stage, 0.0)
            for bound in _HISTOGRAM_BUCKETS_MS:
                b_cnt = st_bkt.get((stage, bound), 0)
                lbl = _fmt_labels({"stage": stage, "le": str(bound)})
                lines.append(f"trustsql_ask_stage_duration_ms_bucket{lbl} {b_cnt}")
            inf_lbl = _fmt_labels({"stage": stage, "le": "+Inf"})
            lines.append(f"trustsql_ask_stage_duration_ms_bucket{inf_lbl} {total_c}")
            st_lbl = _fmt_labels({"stage": stage})
            lines.append(f"trustsql_ask_stage_duration_ms_sum{st_lbl} {total_s:.2f}")
            lines.append(f"trustsql_ask_stage_duration_ms_count{st_lbl} {total_c}")

        lines.append("# HELP trustsql_errors_total Application and domain errors by code")
        lines.append("# TYPE trustsql_errors_total counter")
        for code, count in sorted(errs.items()):
            lbl = _fmt_labels({"code": code})
            lines.append(f"trustsql_errors_total{lbl} {count}")

        if db_pool_stats is not None:
            lines.append(
                "# HELP trustsql_db_pool_connections Application DB connection pool gauges"
            )
            lines.append("# TYPE trustsql_db_pool_connections gauge")
            for state_key, val in sorted(db_pool_stats.items()):
                lbl = _fmt_labels({"state": state_key})
                lines.append(f"trustsql_db_pool_connections{lbl} {val}")

        if worker_stats is not None:
            lines.append("# HELP trustsql_worker_capacity Maximum background worker threads")
            lines.append("# TYPE trustsql_worker_capacity gauge")
            lines.append(f"trustsql_worker_capacity {worker_stats.get('max_workers', 0)}")
            lines.append("# HELP trustsql_worker_active Currently active background worker tasks")
            lines.append("# TYPE trustsql_worker_active gauge")
            lines.append(f"trustsql_worker_active {worker_stats.get('active_workers', 0)}")
            lines.append("# HELP trustsql_background_jobs_total Background jobs by status")
            lines.append("# TYPE trustsql_background_jobs_total gauge")
            for job_status in ("queued", "running", "succeeded", "failed", "cancelled"):
                lbl = _fmt_labels({"status": job_status})
                lines.append(
                    f"trustsql_background_jobs_total{lbl} {worker_stats.get(job_status, 0)}"
                )

        return "\n".join(lines) + "\n"


metrics_registry = MetricsRegistry()
