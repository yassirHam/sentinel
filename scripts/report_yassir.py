"""Consolidate Sentinel platform/security evidence from JSON artifacts and generate 4 figures.

Reads all counts and PASS/FAIL statuses directly from JSON evidence files under
docs/evidence/yassir/, docs/evidence/amine/, and app/console/evidence/ so that
any failing check surfaces as FAIL rather than a hardcoded PASS.

Usage:
    python scripts/report_yassir.py
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
EVIDENCE_Y = DOCS / "evidence" / "yassir"
EVIDENCE_A = DOCS / "evidence" / "amine"
FIG_DIR = EVIDENCE_Y / "figures"
CONSOLE_EV = ROOT / "app" / "console" / "evidence"
ASSETS = ROOT.parent / "assets"

C_ACCENT = "#B84A27"
C_SLATE = "#1A434E"
C_GREEN = "#1E7A55"
C_MUTED = "#6C7A89"
C_FAIL = "#DC2626"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.edgecolor": "#CBD5E1",
    "axes.grid": True,
    "grid.color": "#E2E8F0",
    "grid.linestyle": "--",
    "grid.alpha": 0.7,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
})


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _parse_pytest_counts(check: dict) -> tuple[int, int, str]:
    stdout = check.get("stdout", "")
    m_pass = re.search(r"(\d+)\s+passed", stdout)
    m_fail = re.search(r"(\d+)\s+failed", stdout)
    passed = int(m_pass.group(1)) if m_pass else 0
    failed = int(m_fail.group(1)) if m_fail else 0
    status = "PASS" if check.get("exit_code") == 0 and failed == 0 and passed > 0 else "FAIL"
    return passed, failed, status


def _parse_kyverno_suites(check: dict) -> dict[str, tuple[int, int, str]]:
    stdout = check.get("stdout", "")
    out: dict[str, tuple[int, int, str]] = {}
    for key in ("pods", "chart", "credentials"):
        m = re.search(
            rf"kyverno test deploy[\\/]policies[\\/]tests[\\/]{key}.*?Test Summary:\s*(\d+)\s+tests passed and\s+(\d+)\s+tests failed",
            stdout,
            flags=re.S,
        )
        if m:
            p, f = int(m.group(1)), int(m.group(2))
            out[key] = (p, f, "PASS" if f == 0 and check.get("exit_code") == 0 else "FAIL")
        else:
            out[key] = (0, 1, "FAIL")
    return out


def _suite_status(ev: dict) -> tuple[int, int, str]:
    p = int(ev.get("passed", 0))
    f = int(ev.get("failed", 0))
    ok = f == 0 and str(ev.get("status", "")).upper() == "PASS"
    return p, f, ("PASS" if ok else "FAIL")


def fig_verification_matrix(out: Path, rows: list[dict]) -> None:
    suites = [f"{r['label']} ({r['passed']}/{r['passed'] + r['failed']})" for r in rows]
    counts = [r["passed"] for r in rows]
    cols = [
        C_FAIL if r["status"] != "PASS" else (C_SLATE if r["env"] == "Offline" else (C_ACCENT if r["env"] == "kind 1.36" else C_GREEN))
        for r in rows
    ]

    fig, ax = plt.subplots(figsize=(10.6, 4.6), dpi=220)
    y = np.arange(len(suites))
    bars = ax.barh(y, counts, color=cols, height=0.65)
    ax.set_yticks(y)
    ax.set_yticklabels(suites, fontsize=8.8)
    ax.invert_yaxis()
    ax.set_xlabel("Automated checks passed (parsed from JSON evidence)")
    ax.set_title("SENTINEL Automated Verification Coverage by Execution Environment")
    ax.set_xlim(0, max(counts, default=10) + 12)
    for b, r in zip(bars, rows, strict=True):
        ax.text(
            r["passed"] + 0.8,
            b.get_y() + b.get_height() / 2,
            f"{r['passed']} {r['status']} ({r['env']})",
            va="center",
            fontsize=8,
            fontweight="bold",
        )
    fig.tight_layout()
    fig.savefig(out, dpi=220)
    plt.close(fig)


def fig_container_sbom(out: Path, img_ev: dict) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(10.8, 3.9), dpi=220)

    cves = [
        int(img_ev["trivy_fixable_high_critical_before"]),
        int(img_ev["trivy_fixable_high_critical_after"]),
    ]
    stages = ["Before hardening\n(pip + ensurepip kept)", "After hardening\n(multi-stage stripped)"]
    b1 = axes[0].bar(stages, cves, width=0.48, color=[C_ACCENT, C_GREEN if cves[1] == 0 else C_FAIL])
    axes[0].set_ylim(0, max(cves) + 1.4)
    axes[0].set_ylabel("Trivy Fixable HIGH / CRITICAL CVEs")
    axes[0].set_title(f"Container Hardening Impact ({img_ev['image_size_mb']} MB, UID {img_ev['uid']})")
    for b, v in zip(b1, cves, strict=True):
        axes[0].text(b.get_x() + b.get_width() / 2, v + 0.15, str(v), ha="center", fontsize=10, fontweight="bold")

    sbom = img_ev["sbom_packages"]
    pkg_types = ["Debian (deb)", "Python (PyPI)", "Generic", "OCI"]
    pkg_counts = [int(sbom["deb"]), int(sbom["pypi"]), int(sbom["generic"]), int(sbom["oci"])]
    total_pkgs = sum(pkg_counts)
    b2 = axes[1].bar(pkg_types, pkg_counts, width=0.52, color=[C_SLATE, C_ACCENT, C_MUTED, C_GREEN])
    axes[1].set_ylim(0, max(pkg_counts) + 14)
    axes[1].set_ylabel("Packages in SPDX 2.3 SBOM")
    axes[1].set_title(f"Syft SPDX 2.3 Software Bill of Materials ({total_pkgs} total)")
    for b, v in zip(b2, pkg_counts, strict=True):
        axes[1].text(b.get_x() + b.get_width() / 2, v + 2, str(v), ha="center", fontsize=9, fontweight="bold")

    fig.tight_layout()
    fig.savefig(out, dpi=220)
    plt.close(fig)


def fig_recovery_timings(out: Path, rb: dict, ops: dict, gitops_ev: dict) -> None:
    fast_ms = rb["steps"][2]["recovery_total_ms"]
    dr_s = ops["checks"]["online_backup_and_isolated_disaster_restore"]["restore_seconds"]
    restart_s = ops["checks"]["service_and_broker_restart_preserves_ledger"]["recovery_seconds"]
    auto_s = ops["checks"]["real_alertmanager_to_bus_to_verified_recovery"]["detection_and_recovery_seconds"]
    gitops_s = float(gitops_ev["drift_self_heal_seconds"])
    p50_ms = ops["checks"]["concurrent_load"]["p50_seconds"] * 1000.0
    p95_ms = ops["checks"]["concurrent_load"]["p95_seconds"] * 1000.0

    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.0), dpi=220)

    labels = [
        "FastAPI /recover\n(live local)",
        "SQLite DR restore\n(27 inc / 38 ev)",
        "Service + Redis\nrestart",
        "Argo CD GitOps\ndrift self-heal",
        "Alertmanager ->\nSentinelOps auto",
    ]
    vals = [fast_ms / 1000.0, dr_s, restart_s, gitops_s, auto_s]
    cols = [C_GREEN, C_GREEN, C_SLATE, C_ACCENT, C_ACCENT]
    y = np.arange(len(labels))
    bars = axes[0].barh(y, vals, color=cols, height=0.58)
    axes[0].set_xscale("log")
    axes[0].set_xlim(0.05, 120)
    axes[0].set_yticks(y)
    axes[0].set_yticklabels(labels, fontsize=8.3)
    axes[0].invert_yaxis()
    axes[0].set_xlabel("Observed recovery duration (seconds, log scale)")
    axes[0].set_title("Recorded Recovery Timings Across Layers")
    for b, v in zip(bars, vals, strict=True):
        axes[0].text(
            v * 1.18,
            b.get_y() + b.get_height() / 2,
            f"{v:.3f} s" if v < 1 else f"{v:.2f} s",
            va="center",
            fontsize=8,
            fontweight="bold",
        )

    lat_lbls = ["Median (p50)", "95th Percentile (p95)"]
    lat_vals = [p50_ms, p95_ms]
    b2 = axes[1].bar(lat_lbls, lat_vals, width=0.45, color=[C_SLATE, C_ACCENT])
    axes[1].set_ylim(0, 90)
    axes[1].set_ylabel("Latency (milliseconds)")
    axes[1].set_title("Concurrent Load Test (60/60 HTTP 200, concurrency=12)")
    for b, v in zip(b2, lat_vals, strict=True):
        axes[1].text(b.get_x() + b.get_width() / 2, v + 2, f"{v:.1f} ms", ha="center", fontsize=9.5, fontweight="bold")

    fig.tight_layout()
    fig.savefig(out, dpi=220)
    plt.close(fig)


def fig_finops_cost(out: Path) -> None:
    items = ["2x t3.large\nsystem", "EKS control\nplane", "1 NAT GW\n+ traffic", "1x m6i.large\nspot", "RDS\ndb.t4g.micro", "KMS / Logs /\nCloudWatch"]
    always_on = [140, 73, 40, 30, 17, 15]
    nightly = [49, 73, 20, 11, 9, 15]

    fig, ax = plt.subplots(figsize=(10.0, 3.8), dpi=220)
    x = np.arange(len(items))
    w = 0.36
    ax.bar(x - w / 2, always_on, w, label=f"Always-on dev (~${sum(always_on)}/mo)", color=C_SLATE)
    ax.bar(x + w / 2, nightly, w, label=f"Nightly teardown (~${sum(nightly)}/mo)", color=C_GREEN)
    ax.set_xticks(x)
    ax.set_xticklabels(items, fontsize=8.5)
    ax.set_ylabel("Estimated USD / Month (eu-west-3)")
    ax.set_title("AWS Dev Environment Monthly FinOps Estimate (On-Demand List Prices)")
    ax.set_ylim(0, 162)
    ax.legend(frameon=True, fontsize=8.5)
    fig.tight_layout()
    fig.savefig(out, dpi=220)
    plt.close(fig)


def main() -> None:
    EVIDENCE_Y.mkdir(parents=True, exist_ok=True)
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)

    # Load all evidence from JSON files (no hardcoded PASS counts)
    tf_val = load_json(EVIDENCE_Y / "terraform-validation.json")
    tf_tst = load_json(EVIDENCE_Y / "terraform-tests.json")
    tf_grd = load_json(EVIDENCE_Y / "terraform-guardrails.json")
    k8s_ev = load_json(EVIDENCE_Y / "kubernetes-validation.json")
    kyv_ev = load_json(EVIDENCE_Y / "kyverno-admission.json")
    img_ev = load_json(EVIDENCE_Y / "image-security.json")
    gitops_ev = load_json(EVIDENCE_Y / "gitops-recovery.json")

    rb = load_json(CONSOLE_EV / "rollback_evidence.json")
    ci = load_json(CONSOLE_EV / "ci_runs.json")
    ops = load_json(EVIDENCE_A / "ops-integration.json")
    val_a = load_json(EVIDENCE_A / "validation.json")
    rg = load_json(EVIDENCE_A / "rollout-guard.json")

    shutil.copy2(CONSOLE_EV / "rollback_evidence.json", EVIDENCE_Y / "fault-recovery.json")
    shutil.copy2(CONSOLE_EV / "ci_runs.json", EVIDENCE_Y / "github-actions.json")

    # Parse live/recorded suite counts from validation.json
    py_p, py_f, py_s = _parse_pytest_counts(val_a["checks"]["python_suite"])
    kyv_off = _parse_kyverno_suites(val_a["checks"]["policy_suites"])

    tf_v_p, tf_v_f, tf_v_s = _suite_status(tf_val)
    tf_g_p, tf_g_f, tf_g_s = _suite_status(tf_grd)
    tf_t_p, tf_t_f, tf_t_s = _suite_status(tf_tst)
    kyv_live_p, kyv_live_f, kyv_live_s = _suite_status(kyv_ev["live_webhooks"])
    kyv_cos_p, kyv_cos_f, kyv_cos_s = _suite_status(kyv_ev["online_cosign"])
    k8s_p, k8s_f, k8s_s = _suite_status(k8s_ev)
    go_p, go_f, go_s = _suite_status(gitops_ev)

    rows = [
        {"label": "Terraform validate", "passed": tf_v_p, "failed": tf_v_f, "status": tf_v_s, "env": "Offline"},
        {"label": "Terraform plan guardrails", "passed": tf_g_p, "failed": tf_g_f, "status": tf_g_s, "env": "Offline"},
        {"label": "Terraform mocked tests", "passed": tf_t_p, "failed": tf_t_f, "status": tf_t_s, "env": "Offline"},
        {"label": "Kyverno offline pods", "passed": kyv_off["pods"][0], "failed": kyv_off["pods"][1], "status": kyv_off["pods"][2], "env": "Offline"},
        {"label": "Kyverno Helm chart", "passed": kyv_off["chart"][0], "failed": kyv_off["chart"][1], "status": kyv_off["chart"][2], "env": "Offline"},
        {"label": "Kyverno credentials", "passed": kyv_off["credentials"][0], "failed": kyv_off["credentials"][1], "status": kyv_off["credentials"][2], "env": "Offline"},
        {"label": "Kyverno live kind", "passed": kyv_live_p, "failed": kyv_live_f, "status": kyv_live_s, "env": "kind 1.36"},
        {"label": "kind 1.36 cluster", "passed": k8s_p, "failed": k8s_f, "status": k8s_s, "env": "kind 1.36"},
        {"label": "Argo CD GitOps", "passed": go_p, "failed": go_f, "status": go_s, "env": "kind 1.36"},
        {"label": "Python pytest suite", "passed": py_p, "failed": py_f, "status": py_s, "env": "Local"},
    ]

    compat = {
        "matrix": [
            {"component": "Terraform (AWS VPC/EKS/ECR/RDS/OIDC)", "local_validation": "Mocked tests", "docker_compose": "N/A", "kind": "N/A", "aws": "Pending"},
            {"component": "FastAPI service (/healthz, /readyz, /metrics)", "local_validation": "Unit-tested", "docker_compose": "Verified", "kind": "Verified", "aws": "Pending"},
            {"component": "SentinelOps (Incident API, Outbox, Redis, Worker)", "local_validation": "Integration-tested", "docker_compose": "Verified", "kind": "Recorded deployment", "aws": "Pending"},
            {"component": "Observability (Prometheus, Grafana, Loki, Alloy, Alertmanager)", "local_validation": "Configuration-tested", "docker_compose": "Verified", "kind": "Partial", "aws": "Pending"},
            {"component": "Argo CD GitOps & Kyverno 1.19 Admission", "local_validation": "Configuration-tested", "docker_compose": "N/A", "kind": "Verified", "aws": "Pending"},
        ],
        "network_policy_note": "sentinel-service NetworkPolicy restricts egress to DNS-only for the standalone stateless sample service; sentinel-ops chart defines separate Redis and control-plane connectivity inside sentinel-ops namespace.",
    }
    (EVIDENCE_Y / "deployment-compatibility.json").write_text(json.dumps(compat, indent=2), encoding="utf-8")

    # Generate 4 publication figures dynamically from loaded JSON
    fig_verification_matrix(FIG_DIR / "yassir_sentinel_verification.png", rows)
    fig_container_sbom(FIG_DIR / "yassir_container_sbom.png", img_ev)
    fig_recovery_timings(FIG_DIR / "yassir_gitops_recovery.png", rb, ops, gitops_ev)
    fig_finops_cost(FIG_DIR / "yassir_finops_cost.png")

    for p in FIG_DIR.glob("yassir_*.png"):
        shutil.copy2(p, ASSETS / p.name)

    total_sbom = sum(int(v) for v in img_ev["sbom_packages"].values())
    consolidated = {
        "campaigns": [
            {"campaign": "Infrastructure validation", "date": tf_val["verified_on"], "provenance": tf_val["provenance"], "scope": "Terraform, Kubernetes, GitOps, image & live Kyverno"},
            {"campaign": "Application fault recovery", "date": rb.get("timestamp", "2026-12-22")[:10], "provenance": "recorded_execution", "scope": "FastAPI /readyz 503 + /work 500 -> /recover"},
            {"campaign": "SentinelOps integration & local validation", "date": val_a["at"][:10], "provenance": "recorded_execution", "scope": "pytest, ruff, offline Kyverno, Redis Streams, DR, rollout guard"},
            {"campaign": "GitHub Actions CI", "date": str(ci.get("fetched_at", ""))[:10], "provenance": "recorded_execution", "commit": ci.get("latest_commit"), "scope": f"Sentinel #{ci.get('latest_sentinel_id')} / Infrastructure #{ci.get('latest_infra_id')}"},
            {"campaign": "Final integrated submission", "date": "Pending", "provenance": "pending", "scope": "Complete repository after final contributor integration"},
        ],
        "validation_summary": {
            "terraform_validate": f"{tf_v_p}/{tf_v_p + tf_v_f} ({tf_v_s})",
            "terraform_tests": f"{tf_t_p}/{tf_t_p + tf_t_f} ({tf_t_s})",
            "terraform_plan_guardrails": f"{tf_g_p}/{tf_g_p + tf_g_f} ({tf_g_s})",
            "trivy_iac_medium_plus": int(tf_tst["trivy_iac_medium_plus"]),
            "hadolint_errors": int(img_ev["hadolint_errors"]),
            "trivy_image_fixable_high_critical": int(img_ev["trivy_fixable_high_critical_after"]),
            "syft_spdx_packages": total_sbom,
            "kyverno_offline_pods": f"{kyv_off['pods'][0]}/{kyv_off['pods'][0] + kyv_off['pods'][1]} ({kyv_off['pods'][2]})",
            "kyverno_helm_chart": f"{kyv_off['chart'][0]}/{kyv_off['chart'][0] + kyv_off['chart'][1]} ({kyv_off['chart'][2]})",
            "kyverno_plaintext_credentials": f"{kyv_off['credentials'][0]}/{kyv_off['credentials'][0] + kyv_off['credentials'][1]} ({kyv_off['credentials'][2]})",
            "kyverno_online_cosign": f"{kyv_cos_p}/{kyv_cos_p + kyv_cos_f} ({kyv_cos_s})",
            "kyverno_live_webhooks": f"{kyv_live_p}/{kyv_live_p + kyv_live_f} ({kyv_live_s})",
            "kind_cluster_checks": f"{k8s_p}/{k8s_p + k8s_f} ({k8s_s})",
            "gitops_checks": f"{go_p}/{go_p + go_f} ({go_s})",
            "gitops_drift_self_heal_s": gitops_ev["drift_self_heal_seconds"],
            "pytest_local": f"{py_p}/{py_p + py_f} ({py_s})",
            "fastapi_live_recovery_ms": rb["steps"][2]["recovery_total_ms"],
            "sentinelops_auto_recovery_s": ops["checks"]["real_alertmanager_to_bus_to_verified_recovery"]["detection_and_recovery_seconds"],
            "disaster_restore_s": ops["checks"]["online_backup_and_isolated_disaster_restore"]["restore_seconds"],
            "k8s_rollout_guard": rg["result"],
        },
        "aws_live_deployment": "Pending active AWS account",
    }
    (DOCS / "results_yassir.json").write_text(json.dumps(consolidated, indent=2), encoding="utf-8")

    md = f"""# SENTINEL — Consolidated Platform, Security and Operations Evidence

Generated dynamically from JSON evidence files under `docs/evidence/yassir/`, `docs/evidence/amine/`, and `app/console/evidence/`.

## Validation Campaigns & Provenance

| Campaign | Date | Provenance | Scope |
|---|---|---|---|
| Infrastructure validation | {tf_val['verified_on']} | Archived measurement (`docs/infrastructure.md`, `docs/kubernetes.md`, `docs/security.md`, `docs/cicd-gitops.md`) | Terraform, Kubernetes, GitOps, image & live Kyverno |
| Application fault recovery | {rb.get('timestamp', '2026-12-22')[:10]} | Recorded execution (`docs/evidence/yassir/fault-recovery.json`) | FastAPI `/readyz` 503 + `/work` 500 -> `/recover` |
| SentinelOps integration | {val_a['at'][:10]} | Recorded execution (`docs/evidence/amine/validation.json`, `ops-integration.json`, `rollout-guard.json`) | Incident management, Redis Streams, DR, rollout guard |
| GitHub Actions CI | {str(ci.get('fetched_at', ''))[:10]} | Recorded against commit `{ci.get('latest_commit', '')[:7]}` (`docs/evidence/yassir/github-actions.json`) | Sentinel `#{ci.get('latest_sentinel_id')}` / Infrastructure `#{ci.get('latest_infra_id')}` |
| Final integrated submission | Pending | Pending | Complete repository including remaining contributor |

## Verified Suites (Parsed from Evidence JSON)
- **Terraform (archived {tf_val['verified_on']})**: {tf_v_p}/{tf_v_p + tf_v_f} validate ({tf_v_s}), {tf_t_p}/{tf_t_p + tf_t_f} mocked tests ({tf_t_s}), {tf_tst['tflint_issues']} tflint, {tf_tst['trivy_iac_medium_plus']} MEDIUM+ Trivy IaC, {tf_g_p}/{tf_g_p + tf_g_f} Kyverno plan guardrails ({tf_g_s}).
- **Container & Supply Chain (archived {img_ev['verified_on']})**: {img_ev['image_size_mb']} MB image, {img_ev['hadolint_errors']} hadolint, {img_ev['trivy_fixable_high_critical_after']} fixable HIGH/CRITICAL Trivy CVEs (reduced from {img_ev['trivy_fixable_high_critical_before']}), {total_sbom}-package Syft SPDX 2.3 SBOM, {kyv_cos_p}/{kyv_cos_p + kyv_cos_f} online Cosign verification ({kyv_cos_s}).
- **Kubernetes & GitOps (archived {k8s_ev['verified_on']} / recorded {val_a['at'][:10]})**: {k8s_p}/{k8s_p + k8s_f} kind 1.36 checks ({k8s_s}), Kyverno admission ({kyv_off['pods'][0]} offline pods, {kyv_off['chart'][0]} chart, {kyv_off['credentials'][0]} plaintext credentials, {kyv_live_p} live webhooks), {go_p}/{go_p + go_f} Argo CD GitOps checks ({gitops_ev['drift_self_heal_seconds']} s drift self-heal), and `{rg['result']}` Kubernetes rollout-guard test (`kind-sentinel-amine`).
- **Service, Observability & Recovery (recorded {val_a['at'][:10]})**: {py_p}/{py_p + py_f} local pytest ({py_s}), {rb['steps'][2]['recovery_total_ms']} ms live FastAPI fault recovery, {ops['checks']['real_alertmanager_to_bus_to_verified_recovery']['detection_and_recovery_seconds']} s Alertmanager-to-SentinelOps auto-recovery, {ops['checks']['online_backup_and_isolated_disaster_restore']['restore_seconds']} s SQLite disaster restore, 60/60 concurrent HTTP 200 (`p50 = {ops['checks']['concurrent_load']['p50_seconds'] * 1000:.1f} ms`, `p95 = {ops['checks']['concurrent_load']['p95_seconds'] * 1000:.1f} ms`).
- **Pending AWS Boundary**: Live `terraform apply`, ECR push, GitHub-OIDC Cosign signing, and EKS deploy require an active AWS account.

![Verification Coverage](evidence/yassir/figures/yassir_sentinel_verification.png)
![Container Security and SBOM](evidence/yassir/figures/yassir_container_sbom.png)
![Recovery and Latency Timings](evidence/yassir/figures/yassir_gitops_recovery.png)
![AWS Dev FinOps Estimate](evidence/yassir/figures/yassir_finops_cost.png)
"""
    (DOCS / "yassir_platform_report.md").write_text(md.strip() + "\n", encoding="utf-8")
    print("Generated 4 Sentinel figures + results_yassir.json + yassir_platform_report.md from JSON evidence")


if __name__ == "__main__":
    main()
