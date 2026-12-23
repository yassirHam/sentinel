"""Exercise real metrics -> alerts -> logs -> Grafana -> recovery, saving evidence.

Run against the LOCAL Compose stack only; deliberately injects a 100% fault.
Python standard library only. Always clears its fault in a finally block.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def request(url, method="GET", headers=None, payload=None):
    req = urllib.request.Request(url, data=payload, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, response.read().decode(), {k.lower(): v for k, v in response.headers.items()}
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(), {k.lower(): v for k, v in exc.headers.items()}


def document(url):
    code, body, _ = request(url)
    assert code == 200, f"{url}: HTTP {code}: {body[:300]}"
    return json.loads(body)


def wait_for(label, predicate, timeout=120):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            result = predicate()
        except (OSError, AssertionError) as exc:
            last_error = exc
            result = None
        if result:
            print(f"PASS {label}", flush=True)
            return result
        time.sleep(2)
    raise AssertionError(f"Timed out: {label}; last error: {last_error}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", default="http://127.0.0.1:8000")
    parser.add_argument("--prometheus", default="http://127.0.0.1:9090")
    parser.add_argument("--loki", default="http://127.0.0.1:3100")
    parser.add_argument("--grafana", default="http://127.0.0.1:3000")
    parser.add_argument("--alertmanager", default="http://127.0.0.1:9093")
    parser.add_argument("--screenshots", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/evidence/observability-run.json")
    args = parser.parse_args()
    evidence = {"started_at": dt.datetime.now(dt.UTC).isoformat(), "checks": {}, "phases": {}}
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def capture(phase):
        if args.screenshots:
            subprocess.run(
                ["node", str(ROOT / "scripts/capture_observability.cjs"), phase,
                 args.grafana, args.prometheus, args.alertmanager], check=True, cwd=ROOT,
            )

    def query(expression):
        result = document(args.prometheus + "/api/v1/query?" + urllib.parse.urlencode({"query": expression}))
        assert result["status"] == "success"
        return result["data"]["result"]

    def alerts():
        return document(args.prometheus + "/api/v1/alerts")["data"]["alerts"]

    def active_names():
        return {item["labels"]["alertname"] for item in alerts() if item["state"] == "firing"}

    def error_count():
        _, text, _ = request(args.service + "/metrics")
        return sum(float(line.rsplit(" ", 1)[1]) for line in text.splitlines()
                   if line.startswith("sentinel_errors_total{"))

    def load(label, seconds=0, count=40, expected=200):
        before = error_count()
        codes = Counter()
        started = time.monotonic()
        while (time.monotonic() - started < seconds) if seconds else (sum(codes.values()) < count):
            code, _, _ = request(args.service + "/work?ms=10")
            codes[code] += 1
            assert code == expected, f"{label}: unexpected HTTP {code}"
            if seconds:
                time.sleep(0.2)
        delta = error_count() - before
        assert delta == (sum(codes.values()) if expected == 500 else 0), (label, codes, delta)
        evidence["phases"][label] = {"http_status_counts": dict(codes), "error_counter_delta": delta}
        print(f"PASS {label}: {dict(codes)}, errors +{delta:.0f}", flush=True)

    try:
        wait_for("service alive", lambda: request(args.service + "/healthz")[0] == 200)
        wait_for("service ready", lambda: request(args.service + "/readyz")[0] == 200)
        targets = wait_for("all 5 Prometheus targets UP", lambda: (
            result if len(result := query("up")) == 5 and all(row["value"][1] == "1" for row in result)
            else None
        ))
        evidence["checks"]["targets"] = targets
        wait_for("Grafana database ready", lambda: document(args.grafana + "/api/health")["database"] == "ok")
        dashboard = document(args.grafana + "/api/dashboards/uid/sentinel-observability")["dashboard"]
        assert len(dashboard["panels"]) == 13
        load("baseline", seconds=15)
        evidence["baseline_alerts"] = alerts()
        capture("baseline")

        assert request(args.service + "/fault?rate=1&unready=true", "POST")[0] == 200
        correlation_id = str(uuid.uuid4())
        code, _, headers = request(args.service + "/work", headers={"X-Request-ID": correlation_id})
        assert code == 500
        assert headers.get("x-request-id") == correlation_id
        assert request(args.service + "/readyz")[0] == 503
        load("fault", seconds=60, expected=500)
        required = {"SentinelNotReady", "SentinelHighErrorRate"}
        wait_for("readiness and error alerts FIRING", lambda: required <= active_names())
        evidence["fault_alerts"] = alerts()
        def received_alerts():
            rows = document(args.alertmanager + "/api/v2/alerts")
            return rows if required <= {row["labels"]["alertname"] for row in rows} else None

        received = wait_for("alerts delivered to Alertmanager", received_alerts)
        evidence["checks"]["alertmanager_received"] = received
        logql = '{service_name="sentinel-sample-service"} | json | request_id="' + correlation_id + '"'

        def matching_logs():
            params = urllib.parse.urlencode({"query": logql, "since": "10m", "limit": 100})
            result = document(args.loki + "/loki/api/v1/query_range?" + params)
            streams = result["data"]["result"]
            rows = [json.loads(value[1]) for stream in streams for value in stream["values"]]
            return rows if {"request", "unhandled_exception"} <= {row["msg"] for row in rows} else None

        evidence["checks"]["correlated_logs"] = wait_for("request ID and exception ingested into Loki", matching_logs)
        evidence["checks"]["correlation_id"] = correlation_id

        # Execute every dashboard query through Grafana's real datasource proxy.
        checked = []
        for panel in dashboard["panels"]:
            for target in panel.get("targets", []):
                expr = target["expr"]
                if panel["datasource"]["uid"] == "prometheus":
                    params = urllib.parse.urlencode({"query": expr})
                    response = document(args.grafana + "/api/datasources/proxy/uid/prometheus/api/v1/query?" + params)
                else:
                    params = urllib.parse.urlencode({"query": expr, "limit": 20})
                    response = document(args.grafana + "/api/datasources/proxy/uid/loki/loki/api/v1/query_range?" + params)
                assert response["status"] == "success", panel["title"]
                assert response["data"]["result"], f"No data: {panel['title']}"
                checked.append(panel["title"] + ":" + target["refId"])
        evidence["checks"]["grafana_queries"] = checked
        capture("fault")
        assert request(args.service + "/recover", "POST")[0] == 200
        load("recovered", count=40)
        assert request(args.service + "/readyz")[0] == 200
        wait_for("Sentinel alerts resolved", lambda: not {name for name in active_names()
                                                         if name.startswith("Sentinel")})
        wait_for("Alertmanager has no active alerts", lambda: not document(args.alertmanager + "/api/v2/alerts"))
        evidence["recovery_alerts"] = alerts()
        evidence["checks"]["ready_after_recovery"] = query('sentinel_ready{job="sentinel-service"}')
        capture("recovered")
        evidence["result"] = "PASS"
    except Exception as exc:
        evidence["result"] = "FAIL"
        evidence["error"] = str(exc)
        raise
    finally:
        # A failed assertion or screenshot must never leave the local app broken.
        try:
            request(args.service + "/recover", "POST")
        finally:
            evidence["finished_at"] = dt.datetime.now(dt.UTC).isoformat()
            args.output.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            print(f"Evidence: {args.output}", flush=True)


if __name__ == "__main__":
    main()
