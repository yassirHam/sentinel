"""Incident transactions, API authorization, durable delivery and recovery invariants."""

from __future__ import annotations

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.backup import copy_database, verify
from app.incident_store import IncidentStore
from app.ops_api import router
from app.sentinelops import OpsRuntime


@pytest.fixture
def store(tmp_path):
    return IncidentStore(str(tmp_path / "incidents.sqlite3"))


@pytest.fixture
def ops(store):
    state = SimpleNamespace(fault_rate=1.0, forced_unready=True, fault_injection_enabled=True)
    return OpsRuntime(store, state, "test-only-token-" * 4, "redis://127.0.0.1:1/0", cooldown=0)


def incident(store, **kwargs):
    values = dict(
        title="SentinelNotReady",
        severity="critical",
        source="alertmanager",
        labels={"job": "sentinel-service", "alertname": "SentinelNotReady"},
        dedupe_key=str(uuid.uuid4()),
    )
    values.update(kwargs)
    return store.create(**values)[0]


def test_concurrent_deduplication_commits_exactly_one_incident_and_event(store):
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda _: incident(store, dedupe_key="same-alert-occurrence"), range(20)))
    assert len({row["id"] for row in rows}) == 1
    assert len(store.list("events")) == 1
    assert store.stats()["outbox_pending"] == 1
    assert store.pending()[0]["payload"]["incident"]["labels"]["job"] == "sentinel-service"


def test_resolved_before_firing_is_not_reopened(store):
    row = incident(store, dedupe_key="reordered", resolved=True)
    duplicate = incident(store, dedupe_key="reordered")
    assert duplicate["id"] == row["id"]
    assert duplicate["status"] == "resolved"
    with pytest.raises(ValueError, match="cannot be reopened"):
        store.transition(row["id"], "open", "retry")


def test_unconfirmed_publication_is_reconciled_after_broker_data_loss(store):
    incident(store)
    event = store.pending()[0]
    store.published(event["id"], "1-0")
    assert store.pending() == []
    with store.connection() as db:
        db.execute("UPDATE events SET published_at=0 WHERE id=?", (event["id"],))
    assert store.pending()[0]["id"] == event["id"]
    store.begin_delivery(event["id"])
    store.finish_delivery(event["id"])
    assert store.pending() == []


def test_api_auth_validation_and_idempotent_intake(ops):
    app = FastAPI()
    app.include_router(router)
    app.state.ops = ops
    headers = {"Authorization": "Bearer " + ops.token}
    with TestClient(app) as client:
        assert client.get("/api/v1/incidents").status_code == 401
        assert client.put("/api/v1/ops/mode", json={"mode": "automatic"}).status_code == 401
        body = {"title": "Manually reported incident", "dedupe_key": str(uuid.uuid4())}
        first = client.post("/api/v1/incidents", headers=headers, json=body)
        repeated = client.post("/api/v1/incidents", headers=headers, json=body)
        assert first.status_code == 202
        assert first.json()["created"]
        assert not repeated.json()["created"]
        assert first.json()["incident"]["id"] == repeated.json()["incident"]["id"]
        assert client.get("/api/v1/incidents?limit=201", headers=headers).status_code == 422
        assert client.post("/api/v1/incidents", headers=headers, json={"title": "x" * 241}).status_code == 422
        app.state.ops = None
        assert client.get("/api/v1/incidents", headers=headers).status_code == 404


def test_webhook_deduplicates_and_resolves(ops):
    app = FastAPI()
    app.include_router(router)
    app.state.ops = ops
    headers = {"Authorization": "Bearer " + ops.token}
    alert = {
        "fingerprint": "fixed",
        "startsAt": "2026-12-23T12:00:00Z",
        "status": "firing",
        "labels": {"alertname": "SentinelNotReady", "job": "sentinel-service"},
    }
    with TestClient(app) as client:
        for _ in range(3):
            assert client.post("/api/v1/alerts", headers=headers, json={"alerts": [alert]}).status_code == 202
        alert["status"] = "resolved"
        client.post("/api/v1/alerts", headers=headers, json={"alerts": [alert]})
    assert len(ops.store.list("incidents")) == 1
    assert ops.store.list("incidents")[0]["status"] == "resolved"
    assert [row["kind"] for row in ops.store.list("events")][::-1] == ["incident.opened", "incident.resolved"]


class RecordingBus:
    def __init__(self):
        self.acked, self.dead = [], []

    async def xack(self, *args):
        self.acked.append(args)

    async def xadd(self, *args):
        self.dead.append(args)


def test_duplicate_stream_delivery_does_not_repeat_a_decision(ops):
    incident(ops.store)
    event = ops.store.pending()[0]
    ops.redis = bus = RecordingBus()

    async def scenario():
        await ops.deliver("1-0", {"event_id": event["id"]})
        await ops.deliver("2-0", {"event_id": event["id"]})

    asyncio.run(scenario())
    assert len(ops.store.list("actions")) == 1
    assert ops.store.list("actions")[0]["status"] == "dry_run"
    assert ops.service_state.fault_rate == 1
    assert len(bus.acked) == 2


def test_unknown_event_is_retried_then_dead_lettered(ops):
    ops.redis = bus = RecordingBus()

    async def scenario():
        for _ in range(3):
            await ops.deliver("1-0", {"event_id": "not-authorized-by-outbox"})

    asyncio.run(scenario())
    assert len(bus.dead) == 1
    assert bus.dead[0][0] == "sentinel:deadletters"
    assert len(bus.acked) == 1
    assert ops.store.stats()["deliveries"] == {"dead": 1}


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("source", "manual", "target_not_allowlisted"),
        ("labels", {"job": "other", "alertname": "SentinelNotReady"}, "target_not_allowlisted"),
        ("labels", {"job": "sentinel-service", "alertname": "UnknownAlert"}, "alert_not_allowlisted"),
    ],
)
def test_automatic_mode_does_not_bypass_allowlist(ops, field, value, reason):
    incident(ops.store, **{field: value})
    ops.store.mode("automatic")
    asyncio.run(ops.remediate(ops.store.pending()[0]))
    assert ops.store.list("actions")[0]["detail"]["reason"] == reason
    assert ops.service_state.fault_rate == 1


@pytest.mark.parametrize("healthy", [True, False])
def test_recovery_is_verified_or_compensated(ops, monkeypatch, healthy):
    row = incident(ops.store)
    ops.store.mode("automatic")

    async def verify_response():
        return healthy

    monkeypatch.setattr(ops, "verify", verify_response)
    asyncio.run(ops.remediate(ops.store.pending()[0]))
    action = ops.store.list("actions")[0]
    assert action["status"] == ("succeeded" if healthy else "rolled_back")
    assert ops.service_state.fault_rate == (0 if healthy else 1)
    assert ops.store.get(row["id"])["status"] == ("resolved" if healthy else "needs_attention")


def test_production_fault_guard_and_cooldown(ops):
    incident(ops.store)
    event = ops.store.pending()[0]
    ops.store.mode("automatic")
    ops.service_state.fault_injection_enabled = False
    asyncio.run(ops.remediate(event))
    assert ops.store.list("actions")[0]["detail"]["reason"] == "fault_injection_disabled"
    ops.service_state.fault_injection_enabled = True
    ops.cooldown = 60
    ops.store.action("prior-event", event["incident_id"], "succeeded", {})
    asyncio.run(ops.remediate(event))
    assert (
        next(a for a in ops.store.list("actions") if a["event_id"] == event["id"])["detail"]["reason"]
        == "cooldown"
    )


def test_backup_restores_ledger_without_overwriting_source(store, tmp_path):
    row = incident(store)
    backup, restored = tmp_path / "backup.sqlite3", tmp_path / "restored.sqlite3"
    assert copy_database(Path(store.path), backup)["incidents"] == 1
    assert copy_database(backup, restored)["events"] == 1
    assert IncidentStore(str(restored)).get(row["id"])["id"] == row["id"]
    assert verify(Path(store.path))["incidents"] == 1
    with pytest.raises(FileExistsError):
        copy_database(backup, restored)
