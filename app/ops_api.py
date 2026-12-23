"""Authenticated incident intake, Alertmanager receiver and audit queries."""

from __future__ import annotations

import hmac
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

router = APIRouter(prefix="/api/v1", tags=["SentinelOps"])
bearer = HTTPBearer(auto_error=False)


def runtime(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    ops = getattr(request.app.state, "ops", None)
    if ops is None:
        raise HTTPException(404, "Control API is disabled")
    if credentials is None or not hmac.compare_digest(credentials.credentials, ops.token):
        raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})
    return ops


Ops = Annotated[Any, Depends(runtime)]


class Labels(BaseModel):
    labels: dict[str, str] = Field(default_factory=dict, max_length=32)

    @field_validator("labels")
    @classmethod
    def bounded_labels(cls, values):
        if any(len(key) > 100 or len(value) > 500 for key, value in values.items()):
            raise ValueError("label names/values exceed 100/500 characters")
        return values


class IncidentInput(Labels):
    title: str = Field(min_length=1, max_length=240)
    severity: Literal["info", "warning", "critical"] = "warning"
    dedupe_key: uuid.UUID = Field(default_factory=uuid.uuid4)


class Alert(Labels):
    status: Literal["firing", "resolved"]
    fingerprint: str = Field(min_length=1, max_length=128)
    startsAt: str = Field(min_length=1, max_length=100)


class AlertBatch(BaseModel):
    alerts: list[Alert] = Field(max_length=100)


class ModeInput(BaseModel):
    mode: Literal["observe", "automatic"]


@router.post("/incidents", status_code=202)
def create_incident(body: IncidentInput, ops: Ops):
    incident, created = ops.store.create(
        body.title, body.severity, "manual", body.labels, "manual:" + str(body.dedupe_key)
    )
    return {"incident": incident, "created": created}


@router.get("/incidents")
def list_incidents(ops: Ops, limit: int = Query(100, ge=1, le=200)):
    return {"items": ops.store.list("incidents", limit)}


@router.get("/incidents/{incident_id}")
def get_incident(incident_id: uuid.UUID, ops: Ops):
    if incident := ops.store.get(str(incident_id)):
        return incident
    raise HTTPException(404, "Incident not found")


@router.post("/incidents/{incident_id}/{operation}")
def change_incident(
    incident_id: uuid.UUID, operation: Literal["acknowledge", "resolve", "remediate"], ops: Ops
):
    status = {"acknowledge": "acknowledged", "resolve": "resolved", "remediate": "open"}[operation]
    try:
        return ops.store.transition(str(incident_id), status, "operator_" + operation)
    except KeyError as exc:
        raise HTTPException(404, "Incident not found") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/alerts", status_code=202)
def receive_alerts(body: AlertBatch, ops: Ops):
    result = []
    for alert in body.alerts:
        severity = alert.labels.get("severity", "warning")
        incident, created = ops.store.create(
            alert.labels.get("alertname", "Alertmanager alert")[:240],
            severity if severity in {"info", "warning", "critical"} else "warning",
            "alertmanager",
            alert.labels,
            "alert:" + alert.fingerprint + ":" + alert.startsAt,
            resolved=alert.status == "resolved",
        )
        result.append({"incident_id": incident["id"], "created": created})
    return {"accepted": result}


@router.get("/events")
def events(ops: Ops, limit: int = Query(100, ge=1, le=200)):
    return {"items": ops.store.list("events", limit)}


@router.get("/actions")
def actions(ops: Ops, limit: int = Query(100, ge=1, le=200)):
    return {"items": ops.store.list("actions", limit)}


@router.get("/ops/status")
def status(ops: Ops):
    return {**ops.status(), "worker_running": bool(ops.tasks) and all(not task.done() for task in ops.tasks)}


@router.put("/ops/mode")
def set_mode(body: ModeInput, ops: Ops):
    ops.store.mode(body.mode)
    return {"mode": body.mode}
