"""Validate the running local stack with native tools; save exact command evidence."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = [
    ["docker", "compose", "config", "--quiet"],
    ["docker", "compose", "exec", "-T", "prometheus", "promtool", "check", "config",
     "/etc/prometheus/prometheus.yml"],
    ["docker", "compose", "exec", "-T", "-w", "/etc/prometheus", "prometheus", "promtool", "test", "rules",
     "alerts.test.yml"],
    ["docker", "compose", "exec", "-T", "loki", "/usr/bin/loki", "-config.file=/etc/loki/config.yml",
     "-verify-config=true"],
    ["docker", "compose", "exec", "-T", "alloy", "alloy", "validate", "/etc/alloy/config.alloy"],
    ["docker", "compose", "exec", "-T", "alertmanager", "amtool", "check-config",
     "/etc/alertmanager/alertmanager.yml"],
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ops", action="store_true", help="also validate the active SentinelOps receiver")
    args = parser.parse_args()
    commands = list(COMMANDS)
    if args.ops:
        commands.append(["docker", "compose", "exec", "-T", "alertmanager", "amtool", "check-config",
                         "/etc/alertmanager/sentinelops.yml"])
    results = []
    for argv in commands:
        result = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                cwd=ROOT, timeout=90)
        results.append({"command": argv, "exit_code": result.returncode,
                        "stdout": result.stdout, "stderr": result.stderr})
        print(("PASS " if result.returncode == 0 else "FAIL ") + " ".join(argv), flush=True)
        if result.returncode:
            print(result.stdout + result.stderr)
    evidence = {"at": dt.datetime.now(dt.UTC).isoformat(), "checks": results,
                "result": "PASS" if all(row["exit_code"] == 0 for row in results) else "FAIL"}
    output = ROOT / "docs/evidence/config-checks.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    return 0 if evidence["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
