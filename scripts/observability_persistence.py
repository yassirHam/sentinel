"""Restart local metric/log storage and verify historical evidence survives.

Run after observability_test.py. Restarts only this Compose project's
Prometheus, Loki and Alloy; does not stop unrelated containers or delete data.
"""
from __future__ import annotations

import json
import subprocess
import time
import urllib.parse
from pathlib import Path

from observability_test import document, wait_for

ROOT = Path(__file__).resolve().parents[1]


def main():
    source = ROOT / "docs/evidence/observability-run.json"
    evidence = json.loads(source.read_text(encoding="utf-8"))
    assert evidence["result"] == "PASS", "Run the successful end-to-end test first"
    request_id = evidence["checks"]["correlation_id"]
    timestamp = time.time() - 10
    prom_url = "http://127.0.0.1:9090/api/v1/query?" + urllib.parse.urlencode({
        "query": 'sentinel_requests_total{job="sentinel-service",path="/work"}', "time": timestamp,
    })
    loki_url = "http://127.0.0.1:3100/loki/api/v1/query_range?" + urllib.parse.urlencode({
        "query": '{service_name="sentinel-sample-service"} | json | request_id="' + request_id + '"',
        "since": "1h", "limit": 100,
    })
    before = document(prom_url)["data"]["result"]
    old_logs = document(loki_url)["data"]["result"]
    assert before and old_logs
    subprocess.run(["docker", "compose", "restart", "prometheus", "loki", "alloy"], check=True, cwd=ROOT)
    wait_for("historical Prometheus samples survive restart", lambda: (
        document(prom_url)["data"]["result"] == before
    ))
    wait_for("historical Loki correlation survives restart", lambda: (
        document(loki_url)["data"]["result"] == old_logs
    ))
    output = {
        "result": "PASS", "restarted_services": ["prometheus", "loki", "alloy"],
        "historical_query_time": timestamp, "prometheus_samples": before,
        "correlation_id": request_id, "loki_streams": len(old_logs),
    }
    (ROOT / "docs/evidence/persistence.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
    print("PASS metric and log persistence across storage/collector restart")


if __name__ == "__main__":
    main()
