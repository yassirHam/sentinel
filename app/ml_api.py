"""FastAPI router for Jalal's MLOps, LLMOps/vLLM/GPU, FinOps, and Bus Consumer APIs."""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from finops.engine import FinOpsEngine
from llmops.gateway import PRIMARY_MODEL, VLLMGateway
from llmops.gpu_telemetry import GPUTelemetry
from mlops.drift import DriftDetector
from mlops.dvc_pipeline import run_all as run_dvc_pipeline
from mlops.mlflow_registry import ModelRegistry

from .mlops_consumer import MLOpsEventConsumer

router = APIRouter(prefix="/api/v1", tags=["MLOps-LLMOps-FinOps"])


class MLRuntime:
    """Holds MLOps, LLMOps/GPU, FinOps, and event-bus consumer state for the service."""

    def __init__(self, registry_db: str | None = None) -> None:
        default_db = str(Path(tempfile.gettempdir()) / "sentinel_ml_registry.sqlite3")
        db_path = registry_db or os.getenv("MLFLOW_REGISTRY_DB", default_db)
        self.registry = ModelRegistry(db_path)
        self.drift = DriftDetector(model_name="orion-defect-detector")
        self.gpu = GPUTelemetry(primary_model=PRIMARY_MODEL)
        self.gateway = VLLMGateway(gpu=self.gpu)
        self.finops = FinOpsEngine(
            environment=os.getenv("SENTINEL_ENV", "dev"),
            monthly_budget_usd=float(os.getenv("FINOPS_MONTHLY_BUDGET_USD", "500")),
        )
        self.consumer = MLOpsEventConsumer(
            registry=self.registry,
            drift=self.drift,
            gateway=self.gateway,
            finops=self.finops,
            auto_remediate=os.getenv("MLOPS_AUTO_REMEDIATE", "false").lower() in {"1", "true", "yes"},
        )
        self._seed_initial_models()
        self.finops.evaluate(
            gpu_replicas=self.gpu.state.replicas,
            gpu_utilization=self.gpu.state.utilization_ratio,
        )

    def _seed_initial_models(self) -> None:
        """Seed verified ORION baseline v1 (Archived) and v2 (Production) if registry is empty."""
        if self.registry.list_versions("orion-defect-detector"):
            return
        r1 = self.registry.log_run(
            experiment="sentinel-orion-evaluation",
            model_name="orion-defect-detector",
            params={"seed": 42, "epochs": 25, "lr": 0.01},
            metrics={"f1": 0.921, "brier_score": 0.211, "accuracy": 0.917},
            tags={"stage": "baseline", "axis": "jalal-mlops"},
            dataset_hash="baseline-seed-42",
        )
        self.registry.promote("orion-defect-detector", r1["version"], reason="initial_baseline")
        r2 = self.registry.log_run(
            experiment="sentinel-orion-evaluation",
            model_name="orion-defect-detector",
            params={"seed": 42, "epochs": 40, "lr": 0.005},
            metrics={"f1": 0.957, "brier_score": 0.194, "accuracy": 0.95},
            tags={"stage": "candidate", "orion.revision": "3ae7055", "axis": "jalal-mlops"},
            dataset_hash="orion-3ae7055-seed-42",
        )
        self.registry.promote("orion-defect-detector", r2["version"], reason="orion_verified_promotion")


def _get_ml(request: Request) -> MLRuntime:
    ml = getattr(request.app.state, "ml", None)
    if ml is None:
        ml = MLRuntime()
        request.app.state.ml = ml
    return ml


def _emit_incident_if_ops_active(
    request: Request,
    title: str,
    severity: str,
    alertname: str,
    domain: str,
    extra_labels: dict[str, str] | None = None,
) -> str | None:
    """Bridge critical ML/GPU/FinOps alerts into Amine's IncidentStore when control API is active."""
    ops = getattr(request.app.state, "ops", None)
    if ops is None:
        return None
    labels = {"alertname": alertname, "domain": domain, "job": "sentinel-mlops", **(extra_labels or {})}
    incident, _ = ops.store.create(
        title[:240],
        severity,
        "mlops-monitor",
        labels,
        f"mlops:{alertname}:{uuid.uuid4()}",
    )
    return incident["id"]


# --------------------------------------------------------------------------- #
#  Pydantic request models                                                    #
# --------------------------------------------------------------------------- #
class DriftEvaluateInput(BaseModel):
    features: dict[str, list[float]]
    predictions: dict[str, int] | None = None
    current_f1: float | None = Field(default=None, ge=0.0, le=1.0)
    current_brier: float | None = Field(default=None, ge=0.0, le=1.0)


class DriftSimulateInput(BaseModel):
    severity: Literal["none", "moderate", "severe"] = "none"


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"] = "user"
    content: str = Field(min_length=1, max_length=8000)


class ChatCompletionInput(BaseModel):
    model: str = PRIMARY_MODEL
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)
    max_tokens: int = Field(default=256, ge=1, le=2048)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    team: str = Field(default="mlops", min_length=1, max_length=40)


class GPUFaultInput(BaseModel):
    mode: Literal["none", "kv_cache_saturated", "oom_pressure", "idle", "thermal_throttle"]


class GPUScaleInput(BaseModel):
    replicas: int = Field(ge=0, le=4)


class FinOpsBudgetInput(BaseModel):
    monthly_budget_usd: float = Field(gt=0, le=1_000_000)


class FinOpsSimulateInput(BaseModel):
    multiplier: float = Field(default=1.0, ge=0.5, le=10.0)


# --------------------------------------------------------------------------- #
#  MLOps endpoints (MLflow registry, DVC pipeline, Drift detection)           #
# --------------------------------------------------------------------------- #
@router.get("/ml/status")
def ml_overview(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    finops_snap = ml.finops.evaluate(
        gpu_replicas=ml.gpu.state.replicas,
        gpu_utilization=ml.gpu.state.utilization_ratio,
    )
    return {
        "production_model": ml.registry.production_version(ml.drift.model_name),
        "drift": ml.drift.last_report.to_dict() if ml.drift.last_report else None,
        "gpu": ml.gpu.snapshot(),
        "finops": finops_snap,
        "consumer": ml.consumer.status(),
    }


@router.get("/ml/registry")
def ml_registry(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    return {
        "versions": ml.registry.list_versions(),
        "runs": ml.registry.list_runs(limit=20),
        "transitions": ml.registry.list_transitions(limit=20),
    }


@router.post("/ml/registry/rollback")
def ml_rollback(request: Request, model_name: str = "orion-defect-detector") -> dict[str, Any]:
    ml = _get_ml(request)
    try:
        return ml.registry.rollback(model_name, reason="operator_manual_rollback")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/ml/dvc/run")
def ml_run_dvc(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    default_work = str(Path(tempfile.gettempdir()) / "sentinel_dvc_work")
    work_dir = Path(os.getenv("MLOPS_WORK_DIR", default_work))
    return run_dvc_pipeline(
        params_path=Path("params.yaml"),
        work_dir=work_dir,
        registry_db=ml.registry.db_path,
    )


@router.get("/ml/drift")
def ml_drift_status(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    return {
        "model": ml.drift.model_name,
        "latest": ml.drift.last_report.to_dict() if ml.drift.last_report else None,
        "history": ml.drift.history[-15:],
    }


@router.post("/ml/drift/evaluate")
def ml_drift_evaluate(body: DriftEvaluateInput, request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    report = ml.drift.evaluate(
        current_features=body.features,
        current_predictions=body.predictions,
        current_f1=body.current_f1,
        current_brier=body.current_brier,
    )
    incident_id = None
    if report.status == "critical":
        incident_id = _emit_incident_if_ops_active(
            request,
            f"Critical model drift on {report.model} (PSI={report.max_psi:.3f})",
            "critical",
            "SentinelModelDriftCritical",
            "mlops",
            {"model": report.model},
        )
    return {**report.to_dict(), "incident_id": incident_id}


@router.post("/ml/drift/simulate")
def ml_drift_simulate(body: DriftSimulateInput, request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    report = ml.drift.simulate_batch(body.severity)
    incident_id = None
    if report.status == "critical":
        incident_id = _emit_incident_if_ops_active(
            request,
            f"Critical model drift on {report.model} (PSI={report.max_psi:.3f})",
            "critical",
            "SentinelModelDriftCritical",
            "mlops",
            {"model": report.model},
        )
    return {**report.to_dict(), "incident_id": incident_id}


# --------------------------------------------------------------------------- #
#  LLMOps / vLLM / GPU endpoints                                              #
# --------------------------------------------------------------------------- #
@router.get("/llm/models")
def llm_models(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    return {"object": "list", "data": ml.gateway.list_models()}


@router.post("/llm/chat/completions")
def llm_chat_completions(body: ChatCompletionInput, request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    try:
        result = ml.gateway.chat_completions(
            messages=[m.model_dump() for m in body.messages],
            model=body.model,
            max_tokens=body.max_tokens,
            temperature=body.temperature,
            team=body.team,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    ml.finops.record_llm_usage(
        team=body.team,
        model=result["model"],
        tokens=result["usage"]["total_tokens"],
        cost_usd=result["sentinel_telemetry"]["estimated_cost_usd"],
    )
    ml.finops.evaluate(
        gpu_replicas=ml.gpu.state.replicas,
        gpu_utilization=ml.gpu.state.utilization_ratio,
    )
    return result


@router.get("/llm/gpu")
def llm_gpu_status(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    return {
        "gpu": ml.gpu.snapshot(),
        "recent_requests": ml.gateway.recent_requests[-10:],
    }


@router.post("/llm/gpu/fault")
def llm_gpu_fault(body: GPUFaultInput, request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    snap = ml.gpu.inject_fault(body.mode)
    ml.finops.evaluate(gpu_replicas=ml.gpu.state.replicas, gpu_utilization=ml.gpu.state.utilization_ratio)
    incident_id = None
    if body.mode in {"kv_cache_saturated", "oom_pressure"}:
        incident_id = _emit_incident_if_ops_active(
            request,
            f"GPU/vLLM saturation ({body.mode}) on {snap['instance_type']}",
            "critical",
            "SentinelGPUKVCacheSaturated",
            "llmops",
            {"instance_type": snap["instance_type"]},
        )
    elif body.mode == "idle":
        incident_id = _emit_incident_if_ops_active(
            request,
            f"Idle GPU waste detected on {snap['instance_type']}",
            "warning",
            "SentinelGPUIdleWaste",
            "finops",
            {"instance_type": snap["instance_type"]},
        )
    return {"gpu": snap, "incident_id": incident_id}


@router.post("/llm/gpu/scale")
def llm_gpu_scale(body: GPUScaleInput, request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    snap = ml.gpu.scale(body.replicas)
    finops_snap = ml.finops.evaluate(
        gpu_replicas=ml.gpu.state.replicas,
        gpu_utilization=ml.gpu.state.utilization_ratio,
    )
    return {"gpu": snap, "finops": finops_snap}


@router.post("/llm/gpu/recover")
def llm_gpu_recover(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    snap = ml.gpu.recover()
    ml.finops.evaluate(gpu_replicas=ml.gpu.state.replicas, gpu_utilization=ml.gpu.state.utilization_ratio)
    return {"gpu": snap}


# --------------------------------------------------------------------------- #
#  FinOps endpoints                                                           #
# --------------------------------------------------------------------------- #
@router.get("/finops/summary")
def finops_summary(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    return ml.finops.evaluate(
        gpu_replicas=ml.gpu.state.replicas,
        gpu_utilization=ml.gpu.state.utilization_ratio,
    )


@router.put("/finops/budget")
def finops_set_budget(body: FinOpsBudgetInput, request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    ml.finops.set_budget(body.monthly_budget_usd)
    return ml.finops.evaluate(
        gpu_replicas=ml.gpu.state.replicas,
        gpu_utilization=ml.gpu.state.utilization_ratio,
    )


@router.post("/finops/simulate")
def finops_simulate(body: FinOpsSimulateInput, request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    ml.finops.simulate_spike(body.multiplier)
    snap = ml.finops.evaluate(
        gpu_replicas=ml.gpu.state.replicas,
        gpu_utilization=ml.gpu.state.utilization_ratio,
    )
    incident_id = None
    if snap["budget_status"] == "critical":
        incident_id = _emit_incident_if_ops_active(
            request,
            f"FinOps monthly budget exceeded (${snap['monthly_forecast_usd']}/mo)",
            "critical",
            "SentinelFinOpsBudgetWarning",
            "finops",
            {"environment": snap["environment"]},
        )
    return {**snap, "incident_id": incident_id}


# --------------------------------------------------------------------------- #
#  Event Bus Consumer rotation endpoint                                       #
# --------------------------------------------------------------------------- #
@router.get("/ml/consumer/status")
def ml_consumer_status(request: Request) -> dict[str, Any]:
    ml = _get_ml(request)
    return ml.consumer.status()
