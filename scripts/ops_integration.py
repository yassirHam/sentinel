"""Live incident/bus/SentinelOps, outage, consumer replay, load and DR experiment.

Run only against the opt-in local Compose stack. Restores observation mode and
clears local fault injection in finally. No cloud resources or GitHub writes.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from observability_test import wait_for

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "compose.ops.yml"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", default="http://127.0.0.1:8000")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    token = (ROOT / ".secrets/sentinel_ops_token").read_text(encoding="utf-8").strip()
    evidence = {"started_at": dt.datetime.now(dt.UTC).isoformat(), "checks": {}}
    output = ROOT / "docs/evidence/amine/ops-integration.json"
    output.parent.mkdir(parents=True, exist_ok=True)

    def command(argv):
        result = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                cwd=ROOT, timeout=120)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def http(path, method="GET", data=None, authenticated=True):
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(args.service + path, method=method, headers=headers,
                                     data=json.dumps(data).encode() if data is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def api(path, method="GET", data=None):
        code, body = http("/api/v1" + path, method, data)
        assert code < 300, (path, code, body)
        return body

    def status():
        return api("/ops/status")

    def actions():
        return api("/actions?limit=200")["items"]

    def create(label):
        body = {"title": label, "dedupe_key": str(uuid.uuid4())}
        first = api("/incidents", "POST", body)
        repeated = api("/incidents", "POST", body)
        assert first["created"] and not repeated["created"]
        return first["incident"]

    def redis_cli(*args):
        return command([*COMPOSE, "exec", "-T", "redis", "redis-cli", *args])

    def record(name, value=True):
        evidence["checks"][name] = value
        print("PASS " + name, flush=True)

    try:
        wait_for("control plane and Redis ready", lambda: status()["bus_up"] and status()["worker_running"])
        api("/ops/mode", "PUT", {"mode": "observe"})
        assert http("/api/v1/incidents", authenticated=False)[0] == 401
        assert http("/api/v1/ops/mode", "PUT", {"mode": "automatic"}, authenticated=False)[0] == 401
        record("unauthorized_control_requests_rejected")
        manual = create("Amine integration / idempotent intake")
        wait_for("observe mode records a dry run", lambda: any(
            row["incident_id"] == manual["id"] and row["status"] == "dry_run" for row in actions()
        ))
        record("idempotent_intake_and_observation", {"incident_id": manual["id"]})

        command([*COMPOSE, "stop", "redis"])
        wait_for("Redis outage detected", lambda: not status()["bus_up"])
        queued = [create(f"Amine queued incident {i}") for i in range(3)]
        assert status()["outbox_pending"] >= 3
        assert http("/work")[0] == 200
        record("broker_outage_retains_events_and_service_health", {"queued_incidents": [row["id"] for row in queued]})
        command([*COMPOSE, "start", "redis"])
        wait_for("outbox drains after Redis recovery", lambda: status()["bus_up"] and status()["outbox_pending"] == 0)
        wait_for("queued events consumed", lambda: {row["id"] for row in queued} <= {
            row["incident_id"] for row in actions()
        })
        record("outbox_replayed_after_broker_recovery")

        independent_group = "integration-" + uuid.uuid4().hex[:8]
        redis_cli("XGROUP", "CREATE", "sentinel:events", independent_group, "0")
        external = json.loads(redis_cli("--json", "XREADGROUP", "GROUP", independent_group, "mlops-example",
                                       "COUNT", "1000", "STREAMS", "sentinel:events", ">"))
        streams = external.items() if isinstance(external, dict) else external
        envelopes = [fields if isinstance(fields, dict) else dict(zip(fields[::2], fields[1::2], strict=True))
                     for _, entries in streams for _, fields in entries]
        assert any(row.get("specversion") == "1.0" and json.loads(row["data"])["incident"]["id"] == manual["id"]
                   for row in envelopes if "data" in row)
        redis_cli("XGROUP", "DESTROY", "sentinel:events", independent_group)
        record("independent_consumer_receives_self_contained_events", {"specversion": "1.0"})

        known_event = next(row for row in api("/events")["items"] if row["incident_id"] == manual["id"])
        action_count = len([row for row in actions() if row["incident_id"] == manual["id"]])
        command([*COMPOSE, "stop", "service"])
        stream_id = redis_cli("XADD", "sentinel:events", "*", "event_id", known_event["id"])
        redis_cli("XREADGROUP", "GROUP", "sentinelops", "crashed-test-consumer", "COUNT", "1",
                  "STREAMS", "sentinel:events", ">")
        command([*COMPOSE, "start", "service"])
        wait_for("service restart and bus ready", lambda: status()["bus_up"])
        wait_for("abandoned message reclaimed and acknowledged", lambda: json.loads(redis_cli(
            "--json", "XPENDING", "sentinel:events", "sentinelops"
        ))[0] == 0)
        assert len([row for row in actions() if row["incident_id"] == manual["id"]]) == action_count
        record("consumer_crash_reclaim_is_idempotent", {"stream_id": stream_id, "actions": action_count})

        poison = str(uuid.uuid4())
        redis_cli("XADD", "sentinel:events", "*", "event_id", poison)
        wait_for("poison event dead-lettered after three attempts", lambda: poison in redis_cli(
            "XRANGE", "sentinel:deadletters", "-", "+"
        ), timeout=60)
        record("poison_event_dead_lettered", {"event_id": poison, "attempts": 3})

        api("/ops/mode", "PUT", {"mode": "automatic"})
        started = time.time()
        assert http("/fault?rate=1&unready=true", "POST")[0] == 200
        codes = {}
        successful_action = None
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            code, _ = http("/work?ms=10")
            codes[str(code)] = codes.get(str(code), 0) + 1
            successful_action = next((row for row in actions()
                                      if row["status"] == "succeeded" and row["updated_at"] >= started), None)
            if successful_action:
                break
            time.sleep(0.2)
        assert successful_action, "No verified autonomous recovery after real Alertmanager detection"
        assert http("/readyz")[0] == 200
        assert http("/work")[0] == 200
        recovered_incident = api("/incidents/" + successful_action["incident_id"])
        assert recovered_incident["source"] == "alertmanager" and recovered_incident["status"] == "resolved"
        record("real_alertmanager_to_bus_to_verified_recovery", {
            "action": successful_action, "incident": recovered_incident, "http_counts": codes,
            "detection_and_recovery_seconds": round(time.time() - started, 3),
        })
        api("/incidents/" + manual["id"] + "/remediate", "POST")
        wait_for("manual source cannot invoke automatic action", lambda: any(
            row["incident_id"] == manual["id"] and row["detail"].get("reason") == "target_not_allowlisted"
            for row in actions()
        ))
        api("/ops/mode", "PUT", {"mode": "observe"})
        record("automatic_action_target_guard")

        def load(_):
            t0 = time.perf_counter()
            code, _ = http("/work?ms=30")
            return code, time.perf_counter() - t0

        with ThreadPoolExecutor(max_workers=12) as pool:
            measured = list(pool.map(load, range(60)))
        assert all(code == 200 for code, _ in measured)
        durations = sorted(duration for _, duration in measured)
        record("concurrent_load", {"requests": 60, "concurrency": 12, "http_200": 60,
                                   "p50_seconds": round(statistics.median(durations), 4),
                                   "p95_seconds": round(durations[56], 4)})

        backup_name = "amine-" + uuid.uuid4().hex
        container_backup = "/tmp/" + backup_name + ".sqlite3"  # noqa: S108 - UUID path, exclusive new destination
        backup_result = json.loads(command([*COMPOSE, "exec", "-T", "service", "python", "-m", "app.backup",
                                           "backup", "/var/lib/sentinel/incidents.sqlite3", container_backup]))
        local_backup = ROOT / ".tools" / (backup_name + ".sqlite3")
        local_backup.parent.mkdir(parents=True, exist_ok=True)
        restored = ROOT / ".tools" / (backup_name + "-restored.sqlite3")
        # Docker's archive API may omit tmpfs mounts; read the backup inside
        # the running container instead of relying on docker cp for /tmp.
        encoded_backup = command([*COMPOSE, "exec", "-T", "service", "python", "-c",
                                  "import base64,pathlib,sys; print(base64.b64encode(pathlib.Path(sys.argv[1]).read_bytes()).decode())",
                                  container_backup])
        local_backup.write_bytes(base64.b64decode(encoded_backup, validate=True))
        start_restore = time.monotonic()
        restore_result = json.loads(command([sys.executable, "-m", "app.backup", "restore",
                                             str(local_backup), str(restored)]))
        assert backup_result == restore_result
        record("online_backup_and_isolated_disaster_restore", {
            **restore_result, "restore_seconds": round(time.monotonic() - start_restore, 3),
        })
        restarted = time.monotonic()
        command([*COMPOSE, "restart", "redis", "service"])
        wait_for("persistent ledger and Redis recover", lambda: status()["bus_up"])
        assert api("/incidents/" + manual["id"])["id"] == manual["id"]
        assert api("/incidents/" + recovered_incident["id"])["status"] == "resolved"
        record("service_and_broker_restart_preserves_ledger", {"recovery_seconds": round(time.monotonic()-restarted, 3)})
        evidence["final_status"] = status()
        if args.screenshots:
            command(["node", "scripts/capture_ops.cjs", args.service])
            record("real_browser_screenshots")
        evidence["result"] = "PASS"
    except Exception as exc:
        evidence["result"], evidence["error"] = "FAIL", str(exc)
        raise
    finally:
        try:
            command([*COMPOSE, "start", "redis", "service"])
            wait_for("cleanup service available", lambda: http("/healthz")[0] == 200)
            api("/ops/mode", "PUT", {"mode": "observe"})
            http("/recover", "POST")
        finally:
            evidence["finished_at"] = dt.datetime.now(dt.UTC).isoformat()
            output.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            print("Evidence: " + str(output), flush=True)


if __name__ == "__main__":
    main()
