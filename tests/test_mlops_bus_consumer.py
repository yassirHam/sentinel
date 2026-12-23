"""Tests for Jalal's Event Bus Consumer rotation (independent Redis Streams consumer logic)."""

from __future__ import annotations

import json
from pathlib import Path

from app.mlops_consumer import MLOpsEventConsumer
from finops.engine import FinOpsEngine
from llmops.gateway import VLLMGateway
from llmops.gpu_telemetry import GPUTelemetry
from mlops.drift import DriftDetector
from mlops.mlflow_registry import ModelRegistry


def _make_consumer(tmp_path: Path, auto_remediate: bool = True) -> MLOpsEventConsumer:
    reg = ModelRegistry(str(tmp_path / "reg.sqlite3"))
    r1 = reg.log_run("exp", "orion-defect-detector", {}, {"f1": 0.91, "brier_score": 0.20})
    reg.promote("orion-defect-detector", r1["version"])
    r2 = reg.log_run("exp", "orion-defect-detector", {}, {"f1": 0.96, "brier_score": 0.18})
    reg.promote("orion-defect-detector", r2["version"])
    gpu = GPUTelemetry()
    return MLOpsEventConsumer(
        registry=reg,
        drift=DriftDetector("orion-defect-detector"),
        gateway=VLLMGateway(gpu),
        finops=FinOpsEngine("dev", 500.0),
        auto_remediate=auto_remediate,
    )


def test_consumer_deduplicates_and_rolls_back_on_critical_drift(tmp_path: Path):
    consumer = _make_consumer(tmp_path, auto_remediate=True)
    event = {
        "event_id": "evt-drift-001",
        "type": "incident.opened",
        "subject": "inc-1",
        "data": json.dumps(
            {
                "incident": {
                    "id": "inc-1",
                    "title": "Critical drift",
                    "labels": {"alertname": "SentinelModelDriftCritical", "domain": "mlops"},
                }
            }
        ),
    }

    first = consumer.process_event(event)
    assert first["action"] == "mlflow_model_rollback"
    assert first["status"] == "succeeded"
    assert consumer.registry.production_version("orion-defect-detector")["version"] == 1

    # Duplicate delivery with same event_id must be ignored idempotently
    dup = consumer.process_event(event)
    assert dup["status"] == "duplicate"
    assert consumer.status()["processed_count"] == 1


def test_consumer_scales_idle_gpu_to_zero_on_finops_alert(tmp_path: Path):
    consumer = _make_consumer(tmp_path, auto_remediate=True)
    consumer.gateway.gpu.inject_fault("idle")
    event = {
        "event_id": "evt-finops-001",
        "type": "incident.opened",
        "data": json.dumps(
            {
                "incident": {
                    "id": "inc-2",
                    "labels": {"alertname": "SentinelGPUIdleWaste", "domain": "finops"},
                }
            }
        ),
    }
    res = consumer.process_event(event)
    assert res["action"] == "finops_gpu_scale_to_zero"
    assert res["status"] == "succeeded"
    assert consumer.gateway.gpu.state.replicas == 0


def test_consumer_rejects_missing_event_id_and_respects_dry_run(tmp_path: Path):
    consumer = _make_consumer(tmp_path, auto_remediate=False)
    assert consumer.process_event({"type": "incident.opened"})["status"] == "ignored"

    res = consumer.process_event(
        {
            "event_id": "evt-dry-1",
            "type": "incident.opened",
            "data": json.dumps({"incident": {"labels": {"alertname": "SentinelModelDriftCritical"}}}),
        }
    )
    assert res["status"] == "dry_run"
    assert consumer.registry.production_version("orion-defect-detector")["version"] == 2
