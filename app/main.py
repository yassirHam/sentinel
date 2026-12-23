"""
Sentinel sample service — Sprint 1.

A small HTTP service that demonstrates the health-monitoring foundation:
  * /healthz   liveness   (is the process up?)
  * /readyz    readiness  (is it ready to serve traffic?)
  * /metrics   Prometheus metrics (request count, error count, latency)
  * /          a trivial work endpoint
  * /work      simulated unit of work (optional ?ms= to add latency)
  * /fault     controlled fault injection (S1.5)

Design notes
------------
Telemetry is exposed with prometheus_client. A middleware records, for every
request: the total count, the error count (HTTP 5xx or raised exception) and
the request latency as a histogram. Logs are emitted as single-line JSON so a
log collector can parse them without a regex.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

from .logging_config import configure_logging, request_logger
from .ml_api import MLRuntime
from .ml_api import router as ml_router
from .ops_api import router as ops_router

SERVICE_NAME = os.getenv("SERVICE_NAME", "sentinel-sample-service")
VERSION = os.getenv("SERVICE_VERSION", "0.1.0")

# --------------------------------------------------------------------------- #
#  Prometheus metrics (S1.4)                                                  #
# --------------------------------------------------------------------------- #
REQUESTS = Counter(
    "sentinel_requests_total",
    "Total HTTP requests processed.",
    ["method", "path", "status"],
)
ERRORS = Counter(
    "sentinel_errors_total",
    "Total HTTP requests that resulted in an error (status >= 500).",
    ["method", "path"],
)
LATENCY = Histogram(
    "sentinel_request_latency_seconds",
    "Request latency in seconds.",
    ["method", "path"],
    # Buckets tuned for a fast local service (1ms .. 2.5s).
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
IN_PROGRESS = Gauge(
    "sentinel_requests_in_progress",
    "Number of requests currently being processed.",
)
READY = Gauge(
    "sentinel_ready",
    "Whether the service reports itself ready (1) or not (0).",
)

log = logging.getLogger("sentinel.app")


class ServiceState:
    """Mutable runtime state used to drive readiness and fault injection."""

    def __init__(self) -> None:
        # Service starts "warming up": not ready for a short grace period so
        # readiness is observably distinct from liveness.
        self.started_at = time.time()
        self.warmup_seconds = float(os.getenv("WARMUP_SECONDS", "2"))
        # Fault injection (S1.5). fault_rate in [0,1]; when >0 a fraction of
        # /work (and /) requests fail with HTTP 500.
        self.fault_rate = 0.0
        self.forced_unready = False
        # Fault endpoints are opt-in (local compose / dev only).
        self.fault_injection_enabled = os.getenv("ENABLE_FAULT_INJECTION", "false").lower() in {
            "1", "true", "yes",
        }

    @property
    def ready(self) -> bool:
        if self.forced_unready:
            return False
        return (time.time() - self.started_at) >= self.warmup_seconds


state = ServiceState()


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    log.info(
        "service_starting",
        extra={"service": SERVICE_NAME, "version": VERSION, "pid": os.getpid()},
    )
    READY.set(0)
    app.state.ops = None
    app.state.ml = MLRuntime()
    if os.getenv("ENABLE_CONTROL_API", "false").lower() == "true":
        from .incident_store import IncidentStore
        from .sentinelops import OpsRuntime

        token = Path(os.environ["OPS_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
        if len(token) < 32:
            raise ValueError("OPS_TOKEN_FILE must contain at least 32 characters")
        app.state.ops = OpsRuntime(
            IncidentStore(os.getenv("OPS_DATABASE", "/var/lib/sentinel/incidents.sqlite3")), state, token,
            os.getenv("REDIS_URL", "redis://redis:6379/0"),
        )
        await app.state.ops.start()
        if os.getenv("ENABLE_MLOPS_CONSUMER", "true").lower() == "true":
            await app.state.ml.consumer.start()
    try:
        yield
    finally:
        await app.state.ml.consumer.close()
        if app.state.ops is not None:
            await app.state.ops.close()
        log.info("service_stopping", extra={"service": SERVICE_NAME})


app = FastAPI(title=SERVICE_NAME, version=VERSION, lifespan=lifespan)
app.include_router(ops_router)
app.include_router(ml_router)


# --------------------------------------------------------------------------- #
#  Telemetry middleware (S1.4)                                                #
# --------------------------------------------------------------------------- #
@app.middleware("http")
async def telemetry_middleware(request: Request, call_next):
    # /metrics is excluded from its own accounting to avoid feedback noise.
    raw_path = request.url.path
    method = request.method
    if raw_path == "/metrics":
        return await call_next(request)

    # Keep correlation IDs in log bodies, never in metric/stream labels.
    candidate = request.headers.get("X-Request-ID", "")
    try:
        request_id = str(uuid.UUID(candidate))
    except ValueError:
        request_id = str(uuid.uuid4())

    IN_PROGRESS.inc()
    start = time.perf_counter()
    status_code = 500
    path = raw_path
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception:  # noqa: BLE001 — convert unexpected errors to 500 + metric
        # status_code stays 500; the error is counted exactly once in `finally`
        # (Sprint-1 counted it twice: here and in the 5xx branch below).
        log.exception(
            "unhandled_exception", extra={"path": path, "method": method, "request_id": request_id}
        )
        return JSONResponse(
            status_code=500, content={"error": "internal_error"}, headers={"X-Request-ID": request_id}
        )
    finally:
        # Label by route *template*, never the raw URL: a scanner probing
        # thousands of random paths must not create thousands of time series
        # (unbounded label cardinality is a memory DoS on the service and on
        # Prometheus). Unmatched paths collapse into one "<unmatched>" label.
        path = _route_label(request)
        elapsed = time.perf_counter() - start
        LATENCY.labels(method=method, path=path).observe(elapsed)
        REQUESTS.labels(method=method, path=path, status=str(status_code)).inc()
        if status_code >= 500:
            ERRORS.labels(method=method, path=path).inc()
        IN_PROGRESS.dec()
        request_logger().info(
            "request",
            extra={
                "method": method,
                "path": raw_path,
                "route": path,
                "status": status_code,
                "latency_ms": round(elapsed * 1000, 2),
                "request_id": request_id,
            },
        )


def _route_label(request: Request) -> str:
    if request.scope.get("endpoint") is console_files:
        return "/console/*"
    if request.scope.get("endpoint") is ops_files:
        return "/ops/*"
    if request.scope.get("endpoint") is ml_files:
        return "/ml/*"
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    return template if template else "<unmatched>"


# --------------------------------------------------------------------------- #
#  Health & readiness (S1.3)                                                  #
# --------------------------------------------------------------------------- #
@app.get("/healthz")
async def healthz() -> JSONResponse:
    """Liveness: the process is running and can serve this handler."""
    return JSONResponse({"status": "ok", "service": SERVICE_NAME, "version": VERSION})


@app.get("/readyz")
async def readyz() -> JSONResponse:
    """Readiness: the service is ready to accept traffic."""
    ready = state.ready
    READY.set(1 if ready else 0)
    code = 200 if ready else 503
    return JSONResponse(
        status_code=code,
        content={
            "ready": ready,
            "warmup_seconds": state.warmup_seconds,
            "forced_unready": state.forced_unready,
        },
    )


@app.get("/metrics")
async def metrics() -> Response:
    """Prometheus scrape endpoint (S1.4)."""
    # A scrape must reflect current readiness even if nobody called /readyz.
    READY.set(1 if state.ready else 0)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# --------------------------------------------------------------------------- #
#  Work endpoints                                                             #
# --------------------------------------------------------------------------- #
@app.get("/")
async def root() -> dict:
    _maybe_fail()
    return {"message": "hello from sentinel", "service": SERVICE_NAME}


@app.get("/work")
async def work(ms: int = 0) -> dict:
    """Simulate a unit of work. ?ms=N adds N milliseconds of latency (max 5 s)."""
    ms = max(0, min(ms, 5000))
    if ms > 0:
        # asyncio.sleep, not time.sleep: a blocking sleep inside an async
        # handler froze the whole event loop (every concurrent request,
        # including /healthz, waited behind it).
        await asyncio.sleep(ms / 1000.0)
    _maybe_fail()
    return {"did_work": True, "slept_ms": ms}


def _maybe_fail() -> None:
    """Raise a 500-equivalent error according to the configured fault rate."""
    if state.fault_rate > 0 and random.random() < state.fault_rate:  # noqa: S311 - fault sampling, not crypto
        raise RuntimeError("injected fault (S1.5)")


# --------------------------------------------------------------------------- #
#  Controlled fault experiment (S1.5)                                         #
# --------------------------------------------------------------------------- #
@app.post("/fault")
async def set_fault(rate: float = 1.0, unready: bool = False) -> dict:
    """
    Enable a controlled fault.
      rate     : fraction of /work and / requests that fail (0..1).
      unready  : if true, force /readyz to report not-ready.

    Disabled unless ENABLE_FAULT_INJECTION=true: an unauthenticated endpoint
    that breaks the service must never be reachable in production.
    """
    _require_fault_injection()
    state.fault_rate = max(0.0, min(1.0, rate))
    state.forced_unready = unready
    log.warning(
        "fault_enabled",
        extra={"fault_rate": state.fault_rate, "forced_unready": unready},
    )
    return {"fault_rate": state.fault_rate, "forced_unready": unready}


@app.post("/recover")
async def recover() -> dict:
    """Clear any injected fault and restore normal operation."""
    _require_fault_injection()
    state.fault_rate = 0.0
    state.forced_unready = False
    log.info("fault_cleared")
    return {"fault_rate": 0.0, "forced_unready": False}


def _require_fault_injection() -> None:
    if not state.fault_injection_enabled:
        raise HTTPException(status_code=404, detail="Not Found")


if __name__ == "__main__":  # pragma: no cover - manual local run
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        reload=False,
    )

console_files = StaticFiles(directory=Path(__file__).with_name("console"), html=True)
app.mount("/console", console_files, name="console")
ops_files = StaticFiles(directory=Path(__file__).with_name("ops_console"), html=True)
app.mount("/ops", ops_files, name="ops-console")
ml_files = StaticFiles(directory=Path(__file__).with_name("ml_console"), html=True)
app.mount("/ml", ml_files, name="ml-console")
