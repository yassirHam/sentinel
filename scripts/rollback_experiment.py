"""Execute a real fault-injection and automated rollback experiment against Sentinel and save evidence JSON."""
from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parents[1] / "app" / "console" / "evidence" / "rollback_evidence.json"


def call(method: str, path: str) -> tuple[int, str, float]:
    t0 = time.perf_counter()
    req = Request(BASE + path, method=method)
    try:
        with urlopen(req, timeout=5) as r:
            body = r.read().decode("utf-8", errors="replace")
            return r.status, body, round((time.perf_counter() - t0) * 1000, 1)
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return e.code, body, round((time.perf_counter() - t0) * 1000, 1)


def recover_with_backoff(max_attempts: int = 3, base_delay: float = 0.3) -> tuple[int, int]:
    last_code = 0
    for attempt in range(1, max_attempts + 1):
        try:
            code, _, _ = call("POST", "/recover")
            last_code = code
            if 200 <= code < 300:
                return code, attempt
        except Exception:
            last_code = 0
        if attempt < max_attempts:
            time.sleep(min(1.5, base_delay * (2 ** (attempt - 1))))
    return last_code, max_attempts


def sum_metric(text: str, prefix: str) -> float:
    total = 0.0
    for line in text.splitlines():
        if line.startswith(prefix):
            total += float(line.rsplit(" ", 1)[1])
    return total


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    steps = []
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # 1. Baseline check
    st_h, _, ms_h = call("GET", "/healthz")
    st_r, _, ms_r = call("GET", "/readyz")
    _, m0, _ = call("GET", "/metrics")
    err0 = sum_metric(m0, "sentinel_errors_total{")
    steps.append({
        "phase": "1. Baseline healthy",
        "healthz": st_h,
        "readyz": st_r,
        "latency_ms": ms_r,
        "errors_total": err0,
        "verdict": "PASS" if st_h == 200 and st_r == 200 else "FAIL",
    })

    # 2. Inject canary fault (100% 500s + unready) with guaranteed cleanup recovery
    fault_injected = False
    recovery_attempted = False
    try:
        st_f, _, _ = call("POST", "/fault?rate=1.0&unready=true")
        fault_injected = st_f == 200
        st_r_fault, _, ms_rf = call("GET", "/readyz")
        work_codes = [call("GET", "/work?ms=5")[0] for _ in range(3)]
        _, m1, _ = call("GET", "/metrics")
        err1 = sum_metric(m1, "sentinel_errors_total{")
        steps.append({
            "phase": "2. Fault detected (readiness gate tripped)",
            "fault_inject_http": st_f,
            "readyz": st_r_fault,
            "work_http_codes": work_codes,
            "latency_ms": ms_rf,
            "errors_delta": round(err1 - err0, 1),
            "verdict": "TRIPPED" if st_r_fault == 503 and all(c == 500 for c in work_codes) else "UNEXPECTED",
        })

        # 3. Service recovery & readiness verification
        t_rec = time.perf_counter()
        recovery_attempted = True
        st_rec, rec_attempts = recover_with_backoff(3, 0.3)
        st_r_ok, _, ms_ok = call("GET", "/readyz")
        work_ok = [call("GET", "/work?ms=5")[0] for _ in range(3)]
        rec_ms = round((time.perf_counter() - t_rec) * 1000, 1)
        _, m2, _ = call("GET", "/metrics")
        err2 = sum_metric(m2, "sentinel_errors_total{")
        steps.append({
            "phase": "3. Service recovery & readiness verification",
            "recover_http": st_rec,
            "recover_attempts": rec_attempts,
            "readyz": st_r_ok,
            "work_http_codes": work_ok,
            "recovery_total_ms": rec_ms,
            "errors_delta_after_recovery": round(err2 - err1, 1),
            "verdict": "RECOVERED" if 200 <= st_rec < 300 and st_r_ok == 200 and all(c == 200 for c in work_ok) and err2 == err1 else "FAIL",
        })
    finally:
        if fault_injected and not recovery_attempted:
            code, attempts = recover_with_backoff(3, 0.3)
            if not (200 <= code < 300):
                print(f"WARNING: cleanup POST /recover failed after {attempts} attempts (status={code})")

    evidence = {
        "executed_at": started,
        "target": BASE,
        "experiment": "Live FastAPI readiness gate + service fault-recovery verification (not a Kubernetes deployment rollback)",
        "passed": all(s["verdict"] in {"PASS", "TRIPPED", "RECOVERED"} for s in steps),
        "steps": steps,
    }
    OUT.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
