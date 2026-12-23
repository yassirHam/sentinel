"""Telemetry correctness: readiness freshness, correlation and JSON log delivery."""
from __future__ import annotations

import json
import logging
import uuid

from fastapi.testclient import TestClient

from app.logging_config import JsonFormatter
from app.main import app, state


def test_scrape_updates_readiness_without_readiness_probe():
    previous = (state.warmup_seconds, state.forced_unready)
    try:
        state.warmup_seconds = 0
        with TestClient(app) as client:
            assert "sentinel_ready 1.0" in client.get("/metrics").text
            state.forced_unready = True
            assert "sentinel_ready 0.0" in client.get("/metrics").text
            state.forced_unready = False
            assert "sentinel_ready 1.0" in client.get("/metrics").text
    finally:
        state.warmup_seconds, state.forced_unready = previous


def test_request_id_survives_failure_and_reaches_json_log(tmp_path, monkeypatch):
    log_file = tmp_path / "service.jsonl"
    monkeypatch.setenv("LOG_FILE", str(log_file))
    previous = (state.fault_injection_enabled, state.fault_rate)
    request_id = str(uuid.uuid4())
    try:
        state.fault_injection_enabled = True
        with TestClient(app, raise_server_exceptions=False) as client:
            state.fault_rate = 1
            response = client.get("/work", headers={"X-Request-ID": request_id})
            assert response.status_code == 500
            assert response.headers["X-Request-ID"] == request_id
            invalid = client.get("/healthz", headers={"X-Request-ID": "untrusted" * 200})
            assert str(uuid.UUID(invalid.headers["X-Request-ID"])) == invalid.headers["X-Request-ID"]
            rows = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            correlated = [row for row in rows if row.get("request_id") == request_id]
            assert {row["msg"] for row in correlated} == {"request", "unhandled_exception"}
            assert next(row for row in correlated if row["msg"] == "request")["status"] == 500
            assert request_id not in client.get("/metrics").text
    finally:
        state.fault_injection_enabled, state.fault_rate = previous
        root = logging.getLogger()
        for handler in root.handlers[:]:
            if isinstance(handler, logging.FileHandler):
                root.removeHandler(handler)
                handler.close()


def test_json_formatter_preserves_exception_as_one_line():
    try:
        raise RuntimeError("example\nmultiline")
    except RuntimeError:
        import sys

        record = logging.LogRecord("sentinel.app", logging.ERROR, __file__, 1, "failure", (), sys.exc_info())
    encoded = JsonFormatter().format(record)
    assert "\n" not in encoded
    decoded = json.loads(encoded)
    assert "RuntimeError" in decoded["exc"]
    assert decoded["service_name"] == "sentinel-sample-service"
