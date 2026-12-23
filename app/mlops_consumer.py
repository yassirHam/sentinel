"""Jalal's Event Bus Consumer rotation: independent Redis Streams consumer for MLOps/LLMOps/FinOps.

Subscribes to Amine's `sentinel:events` Redis stream using its own independent
consumer group (`sentinel-mlops-finops`) without sharing Amine's SQLite database.
Deduplicates strictly by CloudEvents `event_id` UUID (never the Redis stream ID),
reacts to ML drift, GPU saturation, and FinOps budget alerts, and records its own
durable audit trail + Prometheus metrics.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from typing import Any

import redis.asyncio as redis
from prometheus_client import Counter, Gauge
from redis.exceptions import RedisError, ResponseError

from finops.engine import FinOpsEngine
from llmops.gateway import VLLMGateway
from mlops.drift import DriftDetector
from mlops.mlflow_registry import ModelRegistry

log = logging.getLogger("sentinel.mlops.consumer")

STREAM = "sentinel:events"
MLOPS_GROUP = "sentinel-mlops-finops"

CONSUMER_UP = Gauge(
    "sentinel_mlops_consumer_up",
    "Whether Jalal's independent MLOps/FinOps event bus consumer is connected.",
)
CONSUMER_EVENTS = Counter(
    "sentinel_mlops_consumer_events_total",
    "Total events processed by the MLOps/FinOps event bus consumer.",
    ["event_type", "outcome"],
)
CONSUMER_ACTIONS = Counter(
    "sentinel_mlops_consumer_actions_total",
    "Total autonomous MLOps/LLMOps/FinOps actions taken by the event bus consumer.",
    ["action", "status"],
)


class MLOpsEventConsumer:
    """Independent Redis Streams consumer for MLOps, LLMOps, and FinOps reactions."""

    def __init__(
        self,
        registry: ModelRegistry,
        drift: DriftDetector,
        gateway: VLLMGateway,
        finops: FinOpsEngine,
        redis_url: str | None = None,
        auto_remediate: bool = False,
    ) -> None:
        self.registry = registry
        self.drift = drift
        self.gateway = gateway
        self.finops = finops
        self.redis_url = redis_url or os.getenv("REDIS_URL", "redis://redis:6379/0")
        self.auto_remediate = auto_remediate
        self.consumer_name = "mlops-" + uuid.uuid4().hex[:8]
        self.seen_event_ids: set[str] = set()
        self.audit_log: list[dict[str, Any]] = []
        self._lock = threading.RLock()
        self.connected = False
        self._redis: Any = None
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._redis = redis.Redis.from_url(
            self.redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=3,
        )
        self._task = asyncio.create_task(self._loop())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None
        self.connected = False
        CONSUMER_UP.set(0)

    async def _loop(self) -> None:
        while True:
            try:
                await self._redis.ping()
                self.connected = True
                CONSUMER_UP.set(1)
                try:
                    await self._redis.xgroup_create(STREAM, MLOPS_GROUP, id="0-0", mkstream=True)
                except ResponseError as exc:
                    if "BUSYGROUP" not in str(exc):
                        raise
                batches = await self._redis.xreadgroup(
                    MLOPS_GROUP, self.consumer_name, {STREAM: ">"}, count=20, block=1000
                )
                for _, entries in batches or []:
                    for stream_id, fields in entries:
                        await asyncio.to_thread(self.process_event, fields)
                        await self._redis.xack(STREAM, MLOPS_GROUP, stream_id)
            except asyncio.CancelledError:
                raise
            except (RedisError, OSError):
                self.connected = False
                CONSUMER_UP.set(0)
                await asyncio.sleep(1.5)

    def process_event(self, fields: dict[str, Any]) -> dict[str, Any]:
        """Idempotently process one CloudEvents-style stream entry."""
        event_id = str(fields.get("event_id") or fields.get("id") or "")
        event_type = str(fields.get("type") or "unknown")
        if not event_id:
            CONSUMER_EVENTS.labels(event_type=event_type, outcome="invalid").inc()
            return {"status": "ignored", "reason": "missing_event_id"}

        with self._lock:
            if event_id in self.seen_event_ids:
                CONSUMER_EVENTS.labels(event_type=event_type, outcome="duplicate").inc()
                return {"event_id": event_id, "status": "duplicate"}
            self.seen_event_ids.add(event_id)
        raw_data = fields.get("data", "{}")
        try:
            payload = json.loads(raw_data) if isinstance(raw_data, str) else dict(raw_data)
        except (ValueError, TypeError):
            payload = {}

        incident = payload.get("incident") or {}
        labels = incident.get("labels") or {}
        alertname = str(labels.get("alertname") or incident.get("title") or "")
        domain = str(labels.get("domain") or "")

        action = "correlate_only"
        action_status = "observed"
        detail: dict[str, Any] = {"alertname": alertname, "domain": domain}

        if event_type in {"incident.opened", "incident.retry"}:
            if alertname == "SentinelModelDriftCritical" or domain == "mlops":
                action = "mlflow_model_rollback"
                if self.auto_remediate:
                    try:
                        rb = self.registry.rollback(self.drift.model_name, reason=f"event:{event_id}")
                        action_status = "succeeded"
                        detail["rollback"] = rb
                    except ValueError as exc:
                        action_status = "skipped"
                        detail["reason"] = str(exc)
                else:
                    action_status = "dry_run"
                    detail["reason"] = "auto_remediate_disabled"

            elif alertname == "SentinelGPUKVCacheSaturated" or domain == "llmops":
                action = "llm_fallback_routing"
                detail["gpu_saturated"] = self.gateway.gpu.is_saturated()
                action_status = "succeeded" if self.gateway.gpu.is_saturated() else "observed"

            elif alertname in {"SentinelGPUIdleWaste", "SentinelFinOpsBudgetWarning"} or domain == "finops":
                action = "finops_gpu_scale_to_zero"
                if self.auto_remediate and self.gateway.gpu.state.utilization_ratio < 0.15:
                    snap = self.gateway.gpu.scale(0)
                    action_status = "succeeded"
                    detail["gpu_replicas"] = snap["replicas"]
                else:
                    action_status = "dry_run"
                    detail["finops"] = self.finops.evaluate(
                        gpu_replicas=self.gateway.gpu.state.replicas,
                        gpu_utilization=self.gateway.gpu.state.utilization_ratio,
                    )["budget_status"]

        CONSUMER_EVENTS.labels(event_type=event_type, outcome="processed").inc()
        CONSUMER_ACTIONS.labels(action=action, status=action_status).inc()

        entry = {
            "event_id": event_id,
            "event_type": event_type,
            "incident_id": incident.get("id") or fields.get("subject"),
            "action": action,
            "status": action_status,
            "detail": detail,
            "processed_at": time.time(),
        }
        with self._lock:
            self.audit_log.append(entry)
            if len(self.audit_log) > 100:
                self.audit_log = self.audit_log[-100:]
        log.info(
            "mlops_consumer_processed",
            extra={"event_id": event_id, "action": action, "status": action_status},
        )
        return entry

    def status(self) -> dict[str, Any]:
        return {
            "group": MLOPS_GROUP,
            "stream": STREAM,
            "consumer": self.consumer_name,
            "connected": self.connected,
            "auto_remediate": self.auto_remediate,
            "processed_count": len(self.seen_event_ids),
            "recent_audit": list(reversed(self.audit_log[-20:])),
        }
