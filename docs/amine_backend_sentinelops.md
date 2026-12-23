# Amine's backend, event bus and SentinelOps

This extends the observability delivery to the remaining implementation work
assigned to Amine Essaouiqui in `Sentinel_Repartition.pdf`: backend/event bus,
SentinelOps detection, guarded recovery and rollback, Argo CD/Kyverno rotation,
integration/chaos tests, and local disaster recovery.

## Start and connect

```sh
python scripts/setup_ops.py
docker compose -f docker-compose.yml -f compose.ops.yml up -d --build
python scripts/ops_integration.py --screenshots
```

The optional Compose overlay preserves the ordinary monitoring-only workflow.
Set `SERVICE_PORT=18000` in `.env` if port 8000 is occupied. Add
`--service http://127.0.0.1:18000` to the integration test on this workstation.
Open `/ops/` on that service and use the token in `.secrets/sentinel_ops_token`.
The browser keeps the token in memory; screenshots show a masked input.
The private secret directory is excluded from Git. Its selected file is
readable by the API and Alertmanager container users through Compose secrets.

The control API is disabled unless `ENABLE_CONTROL_API=true`; startup requires
a token file with at least 32 characters. Every `/api/v1` endpoint checks a
Bearer token. Default mode is `observe`, persisted in the incident ledger.
Work/health endpoints retain the reference service's existing behavior.

| Endpoint | Behavior |
|---|---|
| `POST /api/v1/incidents` | typed incident intake, UUID dedupe key, durable 202 response |
| `GET /api/v1/incidents` | bounded listing, maximum 200 records per request |
| `GET /api/v1/incidents/{id}` | inspect one incident |
| `POST /api/v1/incidents/{id}/acknowledge` | record operator acknowledgement |
| `POST /api/v1/incidents/{id}/resolve` | resolve and publish a lifecycle event |
| `POST /api/v1/incidents/{id}/remediate` | enqueue a fresh guarded attempt |
| `POST /api/v1/alerts` | authenticated Alertmanager firing/resolved webhook |
| `GET /api/v1/events`, `/actions` | transactional outbox and remediation audit |
| `GET /api/v1/ops/status` | mode, broker/worker health, queue and audit counts |
| `PUT /api/v1/ops/mode` | choose `observe` or `automatic` |

Alert occurrences deduplicate by fingerprint plus `startsAt`. A resolved
notification arriving before a firing notification creates a tombstone; the
late firing delivery cannot reopen that occurrence. New occurrences need a
new start time. API limits bound titles, labels, batch sizes and list sizes.

## Delivery and recovery model

```mermaid
flowchart LR
    Prometheus --> Alertmanager
    Alertmanager -->|authenticated webhook| API[Incident API]
    API -->|one SQLite transaction| Ledger[Incident + outbox]
    Ledger --> Publisher
    Publisher -->|XADD| Redis[Redis Streams]
    Redis -->|consumer group + reclaim| Worker[SentinelOps worker]
    Worker --> Guard[Observe / allowlist / cooldown]
    Guard --> Recovery[Recover local injected fault]
    Recovery --> Verify[Verify readiness and real work]
    Verify --> Audit[Resolve or compensate + audit]
    Redis --> Other[Independent team consumers]
```

SQLite WAL with full synchronization stores incidents, events, delivery
receipts, action history and response mode. Incident intake and outbox insertion
commit together. Redis outages leave the intake durable; the publisher retries
when connectivity returns. An unconfirmed publication is reconciled after
30 seconds, covering a broker losing a recently accepted but unconsumed entry.
Delivery receipts suppress repeat actions after duplicate publication.

Redis uses AOF persistence, a memory cap and `noeviction`; it has no published
host port. Consumer groups deliver at least once. The worker reclaims abandoned
entries after five seconds. Failed deliveries remain pending; after three
attempts they enter `sentinel:deadletters` before being acknowledged. The
SQLite event UUID is authoritative: a forged/unknown stream ID cannot request
an action. External event fields do not choose URLs or commands.

The stream name is `sentinel:events`, the operations consumer group is
`sentinelops`. A versioned envelope contains these string fields:

| Field | Meaning |
|---|---|
| `id`, `event_id` | the same immutable event UUID |
| `specversion` | `1.0`, CloudEvents-style envelope metadata |
| `type` | `incident.opened`, `incident.resolved`, `incident.retry`, etc. |
| `source` | `sentinel/control-plane` |
| `subject` | incident UUID |
| `time` | UTC creation timestamp |
| `datacontenttype` | `application/json` |
| `data` | JSON-encoded incident snapshot and transition reason |

Other axes can create their own Redis consumer group and receive complete
incident snapshots without sharing SQLite. Deduplicate using the event UUID,
not the Redis stream ID. The integration test verifies an independent consumer.
No exactly-once network-delivery guarantee is claimed.

## Guarded actions and rollback

Observation mode records `dry_run` without changing the service. Automatic
local recovery requires all of the following:

- an authenticated Alertmanager occurrence for `job=sentinel-service`;
- `SentinelNotReady` or `SentinelHighErrorRate`;
- fault injection explicitly enabled and an active local injected fault;
- the global cooldown has expired.

The worker snapshots runtime fault settings, clears the injected fault, and
checks both `/readyz` and `/work` on a fixed loopback target. Success resolves
the incident and persists the audit. Failed verification restores the snapshot
and marks the incident `needs_attention`. Manual incidents and unrelated
targets cannot trigger the action. The engine executes no arbitrary shell or
event-supplied URL. This recovery action is a verified local reference adapter;
production fault injection stays disabled.

For deployment rollout failure, `scripts/rollout_guard.py` implements a
separate local adapter: preview by default, explicit `--apply`, an opt-in
workload label, resourceVersion checks, rollout verification, then automatic
restoration and verification of the original image on failure. Exit code 2
means the candidate failed and rollback succeeded; promotion must still fail.
It refuses Argo-managed workloads. Those roll back through a Git revert, which
the rotation test also executes, so Argo self-heal cannot fight a direct patch.

## Kubernetes and rotations

```sh
python tools/tools.py install --only helm kind kyverno actionlint
python scripts/amine_platform.py bootstrap
python scripts/amine_platform.py test
```

The bootstrap assumes the application image `sentinel-sample-service:0.1.0`
and `redis:7.4.7-alpine` were built/pulled by the Compose startup above.
It uses only the isolated `kind-sentinel-amine` context, one node, and pinned
versions from the existing project: Kubernetes 1.36.4, Kyverno chart 3.9.2 and
Argo CD chart 10.11.6. It deploys a local Gitea fixture and loads local images.
Git test commits and pushes remain inside that fixture; GitHub is untouched.

`deploy/helm/sentinel-ops` deploys one API writer with a Redis sidecar bound to
loopback, separate persistent volumes, Secret-file authentication, resource
requests/limits, probes, restricted pod settings and a NetworkPolicy. It mounts
no Kubernetes API token and receives no workload-changing RBAC permissions.
Fault injection defaults to false. The Argo child application limits deployment
to `sentinel-ops`; developer sync permission and the AppProject destination
are explicitly configured.

The new `sentinel-no-plaintext-credentials` Kyverno policy rejects literal
cloud/control-plane credentials, including init containers. Secret references
and workload identity remain permitted. Five CLI fixtures and five server-side
admission requests verify the policy. The platform test then verifies initial
Argo sync, repair of manual drift, Git-driven rollout, a bad image candidate,
rollback by Git revert, service-account restrictions and a failed standalone
rollout automatically restored by the rollout guard.

## Chaos, backup and disaster recovery

The live integration script stops only this project's Redis/API containers,
creates incidents during a broker outage, simulates an abandoned consumer,
injects an invalid event, drives a real Alertmanager-triggered local recovery,
and sends concurrent work. Cleanup starts the service/broker, restores
observation mode and clears the fault. Abrupt external termination can bypass
cleanup; start the stack and use `/recover` plus `/api/v1/ops/mode` if needed.

`python -m app.backup backup SOURCE DESTINATION` uses SQLite's online backup
API and verifies database integrity and record counts. `restore` verifies the
source and copies into a new destination; it refuses overwriting an existing
database. Stop the API before switching to a restored ledger. Keep backups
outside the source volume, and protect them like the incident data itself.
The integration test exports a real consistent backup, restores it into an
isolated database, compares the counts and measures local restore time. It
also restarts Redis/API and checks incident and resolution persistence.

## Evidence and limits

- `docs/evidence/amine/ops-integration.json`: intake, bus, recovery, load and DR.
- `docs/evidence/amine/platform.json`: live GitOps and admission results.
- `docs/evidence/amine/rollout-guard.json`: failed candidate and verified rollback.
- `docs/evidence/amine/screenshots/`: real browser captures.
- `docs/amine_full_report.pdf`: combined report and task mapping.

This is a locally verified reference implementation, not a claim of AWS/EKS
execution. The ledger is single-writer SQLite; Redis is a local trusted broker
and requires authentication/TLS and durable remote storage before shared
deployment. Move the ledger to the team's PostgreSQL foundation before HA.
Ledger/stream/audit retention requires an operator policy; Redis memory is
bounded and fails writes rather than silently evicting events. Local DR does
not prove regional disaster recovery. Peer review by another specialty,
publishing the changes and observing hosted CI require the team's workflow.

References: [Redis Streams](https://redis.io/docs/latest/develop/data-types/streams/),
[consumer recovery](https://redis.io/docs/latest/commands/XAUTOCLAIM/),
[Argo CD sync options](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-options/),
[Kyverno ValidatingPolicy](https://kyverno.io/docs/policy-types/validating-policy/).
