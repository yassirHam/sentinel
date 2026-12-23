"""Collect the complete local code/config validation evidence for Amine's report."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["PATH"] = str(ROOT / ".tools/bin") + os.pathsep + os.environ.get("PATH", "")


def main():
    commands = [
        ("python_suite", [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp",
                          str(ROOT / ".tools" / ("pytest-" + uuid.uuid4().hex))]),
        ("ruff", [sys.executable, "-m", "ruff", "check", "."]),
        ("policy_suites", [sys.executable, "scripts/policy_tests.py"]),
        ("service_chart", ["helm", "lint", "deploy/helm/sentinel-service"]),
        ("ops_chart", ["helm", "lint", "deploy/helm/sentinel-ops"]),
        ("workflows", ["actionlint"]),
        ("native_monitoring", [sys.executable, "scripts/check_observability.py", "--ops"]),
        ("whitespace", ["git", "diff", "--check"]),
    ]
    checks = {}
    for name, command in commands:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=300)
        checks[name] = {"command": command, "exit_code": result.returncode,
                        "stdout": result.stdout, "stderr": result.stderr}
        print(("PASS " if result.returncode == 0 else "FAIL ") + name, flush=True)
        if result.returncode:
            print(result.stdout[-3000:] + result.stderr[-3000:])
    result = "PASS" if all(row["exit_code"] == 0 for row in checks.values()) else "FAIL"
    output = ROOT / "docs/evidence/amine/validation.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"at": dt.datetime.now(dt.UTC).isoformat(), "result": result, "checks": checks},
                                 indent=2), encoding="utf-8")
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
