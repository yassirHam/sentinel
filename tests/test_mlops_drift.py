"""Tests for Jalal's MLOps axis: PSI/KS/JSD drift detection, MLflow registry, and DVC pipeline."""

from __future__ import annotations

from pathlib import Path

import pytest

from mlops.drift import DriftDetector, compute_jsd, compute_ks, compute_psi
from mlops.dvc_pipeline import run_all
from mlops.mlflow_registry import ModelRegistry


def test_statistical_detectors_baseline_vs_shifted():
    ref = [0.5 + 0.01 * (i % 10) for i in range(100)]
    same_psi = compute_psi(ref, list(ref))
    assert same_psi < 0.01

    shifted = [v + 0.35 for v in ref]
    shifted_psi = compute_psi(ref, shifted)
    assert shifted_psi > 0.25

    d_same, p_same = compute_ks(ref, list(ref))
    assert d_same == 0.0 and p_same == 1.0

    d_shift, p_shift = compute_ks(ref, shifted)
    assert d_shift > 0.5 and p_shift < 0.01

    assert compute_jsd({"ok": 80, "defect": 20}, {"ok": 80, "defect": 20}) < 1e-6
    assert compute_jsd({"ok": 80, "defect": 20}, {"ok": 20, "defect": 80}) > 0.2


def test_drift_detector_severity_and_concept_drift():
    detector = DriftDetector(model_name="test-orion")
    r_ok = detector.simulate_batch("none")
    assert r_ok.status == "ok"
    assert r_ok.recommended_action == "none"

    r_mod = detector.simulate_batch("moderate")
    assert r_mod.status in {"warning", "critical"}

    r_sev = detector.simulate_batch("severe")
    assert r_sev.status == "critical"
    assert r_sev.recommended_action == "rollback_and_retrain"
    assert r_sev.f1_drop >= 0.08
    assert len(r_sev.reasons) >= 1


def test_mlflow_registry_lifecycle_gates_and_rollback(tmp_path: Path):
    reg = ModelRegistry(str(tmp_path / "registry.sqlite3"))

    # Quality gate rejects poor model
    bad = reg.log_run(
        "exp", "orion-test", {"lr": 0.1}, {"f1": 0.62, "brier_score": 0.45}, dataset_hash="h0"
    )
    with pytest.raises(ValueError, match="Quality gate failed"):
        reg.promote("orion-test", bad["version"])

    # Promote v2 then v3 -> v2 becomes Archived
    r2 = reg.log_run("exp", "orion-test", {"lr": 0.05}, {"f1": 0.91, "brier_score": 0.20}, dataset_hash="h1")
    reg.promote("orion-test", r2["version"])
    r3 = reg.log_run("exp", "orion-test", {"lr": 0.02}, {"f1": 0.96, "brier_score": 0.18}, dataset_hash="h2")
    reg.promote("orion-test", r3["version"])

    assert reg.production_version("orion-test")["version"] == r3["version"]

    # Rollback quarantines v3 and restores v2
    rb = reg.rollback("orion-test", reason="drift_critical")
    assert rb["rolled_back_from"] == r3["version"]
    assert rb["restored_version"] == r2["version"]
    assert reg.production_version("orion-test")["version"] == r2["version"]
    stages = {v["version"]: v["stage"] for v in reg.list_versions("orion-test")}
    assert stages[r3["version"]] == "Quarantined"
    assert stages[r2["version"]] == "Production"


def test_dvc_pipeline_reproducible(tmp_path: Path):
    db = str(tmp_path / "reg.sqlite3")
    res1 = run_all(Path("params.yaml"), tmp_path / "run1", registry_db=db)
    res2 = run_all(Path("params.yaml"), tmp_path / "run2", registry_db=db)

    assert res1["prepare"]["dataset_hash"] == res2["prepare"]["dataset_hash"]
    assert res1["evaluate"]["metrics"]["f1"] >= 0.85
    assert res1["evaluate"]["promoted"] is True
    assert res1["drift"]["status"] == "ok"
    assert (tmp_path / "run1/models/dvc_metrics.json").is_file()
    assert (tmp_path / "run1/models/drift_report.json").is_file()
