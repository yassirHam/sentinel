"""At-least-once Redis Streams worker with durable audit and guarded local recovery."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import sqlite3
import time
import urllib.error
import urllib.request
import uuid

import redis.asyncio as redis
from prometheus_client import Gauge
from redis.exceptions import RedisError, ResponseError

from .incident_store import IncidentStore

log = logging.getLogger("sentinel.ops")
BUS_UP = Gauge("sentinel_bus_up", "Whether the control plane can reach Redis.")
OUTBOX = Gauge("sentinel_outbox_pending", "Events awaiting publication to Redis.")
INCIDENTS = Gauge("sentinel_incidents", "Persistent incident count by state.", ["state"])
ACTIONS = Gauge("sentinel_ops_actions", "Persistent remediation count by result.", ["result"])
DEAD = Gauge("sentinel_dead_letters", "Events permanently failed after three deliveries.")
WORKER = Gauge("sentinel_ops_worker_up", "Whether the local consumer task is running.")
STREAM = "sentinel:events"
DEAD_LETTERS = "sentinel:deadletters"
GROUP = "sentinelops"


class OpsRuntime:
    def __init__(
        self,
        store: IncidentStore,
        service_state,
        token: str,
        redis_url: str,
        verify_url: str = "http://127.0.0.1:8000",
        cooldown: float = 30,
    ):
        self.store, self.service_state, self.token = store, service_state, token
        self.redis = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=3,
        )
        self.verify_url, self.cooldown = verify_url, cooldown
        self.consumer = "api-" + str(uuid.uuid4())
        self.bus_up = False
        self.last_error = None
        self.reclaim_ms = int(os.getenv("OPS_RECLAIM_MS", "5000"))
        self.tasks = []

    async def start(self):
        self.tasks = [asyncio.create_task(self.dispatch_loop()), asyncio.create_task(self.consume_loop())]

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.redis.aclose()

    async def dispatch_loop(self):
        while True:
            try:
                await self.redis.ping()
                self.bus_up, self.last_error = True, None
                for event in await asyncio.to_thread(self.store.pending):
                    # Crash after XADD but before marking published causes a duplicate;
                    # the ledger's event UUID makes the consumer idempotent.
                    stream_id = await self.redis.xadd(
                        STREAM,
                        {
                            "event_id": event["id"],
                            "id": event["id"],
                            "datacontenttype": "application/json",
                            "type": event["kind"],
                            "subject": event["incident_id"],
                            "specversion": "1.0",
                            "source": "sentinel/control-plane",
                            "time": dt.datetime.fromtimestamp(event["created_at"], tz=dt.UTC).isoformat(),
                            "data": json.dumps(event["payload"]),
                        },
                    )
                    await asyncio.to_thread(self.store.published, event["id"], stream_id)
                stats = await asyncio.to_thread(self.store.stats)
                OUTBOX.set(stats["outbox_pending"])
                DEAD.set(stats["deliveries"].get("dead", 0))
                WORKER.set(int(bool(self.tasks) and all(not task.done() for task in self.tasks)))
                for state in ("open", "acknowledged", "resolved", "needs_attention"):
                    INCIDENTS.labels(state=state).set(stats["incidents"].get(state, 0))
                for result in ("started", "dry_run", "denied", "succeeded", "rolled_back"):
                    ACTIONS.labels(result=result).set(stats["actions"].get(result, 0))
            except (RedisError, OSError, sqlite3.Error) as exc:
                self.bus_up = False
                self.last_error = type(exc).__name__
                try:
                    OUTBOX.set((await asyncio.to_thread(self.store.stats))["outbox_pending"])
                except sqlite3.Error:
                    log.error("incident_store_unavailable")
            BUS_UP.set(int(self.bus_up))
            await asyncio.sleep(0.5)

    async def consume_loop(self):
        while True:
            try:
                try:
                    await self.redis.xgroup_create(STREAM, GROUP, id="0-0", mkstream=True)
                except ResponseError as exc:
                    if "BUSYGROUP" not in str(exc):
                        raise
                recovered = await self.redis.xautoclaim(
                    STREAM,
                    GROUP,
                    self.consumer,
                    self.reclaim_ms,
                    start_id="0-0",
                    count=20,
                )
                messages = recovered[1]
                if not messages:
                    batches = await self.redis.xreadgroup(
                        GROUP, self.consumer, {STREAM: ">"}, count=20, block=1000
                    )
                    messages = [entry for _, entries in batches for entry in entries]
                for stream_id, fields in messages:
                    await self.deliver(stream_id, fields)
            except (RedisError, OSError, sqlite3.Error):
                await asyncio.sleep(1)

    async def deliver(self, stream_id: str, fields: dict):
        event_id = fields.get("event_id", "poison:" + stream_id)
        attempt = await asyncio.to_thread(self.store.begin_delivery, event_id)
        if attempt == 0:
            await self.redis.xack(STREAM, GROUP, stream_id)
            return
        try:
            event = await asyncio.to_thread(self.store.event, event_id)
            if event is None:
                raise ValueError("event UUID does not exist in the authoritative outbox")
            if event["kind"] in {"incident.opened", "incident.retry"}:
                await self.remediate(event)
            await asyncio.to_thread(self.store.finish_delivery, event_id)
            await self.redis.xack(STREAM, GROUP, stream_id)
        except Exception as exc:  # worker survives malformed events and retries pending deliveries
            error = type(exc).__name__ + ": " + str(exc)[:200]
            log.warning(
                "event_delivery_failed", extra={"event_id": event_id, "attempt": attempt, "error": error}
            )
            if attempt >= 3:
                # Write DLQ before committing dead state/ACK: failures remain pending.
                await self.redis.xadd(
                    DEAD_LETTERS, {"event_id": event_id, "error": error, "attempts": attempt}
                )
                await asyncio.to_thread(self.store.finish_delivery, event_id, "dead", error)
                await self.redis.xack(STREAM, GROUP, stream_id)

    async def verify(self) -> bool:
        def check():
            for path in ("/readyz", "/work?ms=0"):
                # Fixed operator-configured loopback URL, never an event-supplied URL.
                with urllib.request.urlopen(self.verify_url + path, timeout=1) as response:  # noqa: S310
                    if response.status != 200:
                        return False
            return True

        for _ in range(3):
            try:
                if await asyncio.to_thread(check):
                    return True
            except (OSError, urllib.error.URLError):
                pass
            await asyncio.sleep(0.2)
        return False

    async def remediate(self, event: dict):
        incident = await asyncio.to_thread(self.store.get, event["incident_id"])
        if incident is None or incident["status"] in {"resolved", "acknowledged"}:
            return
        labels = incident["labels"]
        reason = None
        if self.store.mode() != "automatic":
            result, reason = "dry_run", "observation_mode"
        elif incident["source"] != "alertmanager" or labels.get("job") != "sentinel-service":
            result, reason = "denied", "target_not_allowlisted"
        elif labels.get("alertname") not in {"SentinelNotReady", "SentinelHighErrorRate"}:
            result, reason = "denied", "alert_not_allowlisted"
        elif not self.service_state.fault_injection_enabled:
            result, reason = "denied", "fault_injection_disabled"
        elif self.store.recent_success(self.cooldown):
            result, reason = "denied", "cooldown"
        elif not (self.service_state.fault_rate or self.service_state.forced_unready):
            result, reason = "denied", "no_local_fault"
        if reason:
            self.store.action(event["id"], incident["id"], result, {"reason": reason})
            log.info(
                "remediation_decision",
                extra={"incident_id": incident["id"], "result": result, "reason": reason},
            )
            return

        snapshot = {
            "fault_rate": self.service_state.fault_rate,
            "forced_unready": self.service_state.forced_unready,
        }
        self.store.action(event["id"], incident["id"], "started", {"snapshot": snapshot})
        self.service_state.fault_rate, self.service_state.forced_unready = 0.0, False
        if await self.verify():
            result = "succeeded"
            self.store.transition(incident["id"], "resolved", "verified_local_recovery")
        else:
            # Compensate an unverified action with its pre-action runtime state.
            self.service_state.fault_rate = snapshot["fault_rate"]
            self.service_state.forced_unready = snapshot["forced_unready"]
            result = "rolled_back"
            self.store.transition(incident["id"], "needs_attention", "recovery_verification_failed")
        self.store.action(
            event["id"], incident["id"], result, {"snapshot": snapshot, "verified_at": time.time()}
        )
        log.warning("remediation_finished", extra={"incident_id": incident["id"], "result": result})

    def status(self):
        return {
            "mode": self.store.mode(),
            "bus_up": self.bus_up,
            "last_error": self.last_error,
            "consumer": self.consumer,
            **self.store.stats(),
        }
