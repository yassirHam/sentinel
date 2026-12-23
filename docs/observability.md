# Observability — Amine Essaouiqui

This delivers the Month 2 observability work in `Sentinel_Repartition.pdf`:
Prometheus, Grafana and Loki, plus Alloy collection and Alertmanager routing.
The existing backend and infrastructure remain the integration foundation.
The backend/event bus, SentinelOps, Argo CD/Kyverno rotation and recovery work
is documented in the [complete Amine runbook](amine_backend_sentinelops.md).
The original observability report remains a record of the first delivery.

## Run locally

```sh
docker compose up -d --build
python scripts/smoke_test.py
python scripts/observability_test.py
python scripts/observability_persistence.py
```

If port 8000 is already used, put `SERVICE_PORT=18000` in `.env`, and pass
`--base-url http://127.0.0.1:18000` to the smoke test and
`--service http://127.0.0.1:18000` to the observability test. Other optional
Compose variables: `GRAFANA_PORT`, `PROMETHEUS_PORT`, `LOKI_PORT`, `ALLOY_PORT`,
`ALERTMANAGER_PORT`. The end-to-end test accepts corresponding URL options.
Grafana dashboard quick links assume the default monitoring ports.

| Interface | URL | Purpose |
|---|---|---|
| Grafana | http://127.0.0.1:3000/d/sentinel-observability | metrics, live logs, fault evidence |
| Prometheus | http://127.0.0.1:9090/targets | five scrape targets |
| Prometheus alerts | http://127.0.0.1:9090/alerts | inactive/pending/firing rules |
| Alertmanager | http://127.0.0.1:9093 | routed and grouped alerts |
| Loki | http://127.0.0.1:3100/ready | log backend readiness |
| Alloy | http://127.0.0.1:12345 | collector pipeline and health |

Anonymous Grafana access is Viewer only. Local administrator credentials remain
`admin/admin`. All published ports bind to loopback. These settings and the
opt-in fault endpoints are for a developer machine; use authentication, TLS,
secrets, object storage and HA before any shared/cloud deployment.

## Data flow and design

```mermaid
flowchart LR
    Client --> API[FastAPI service]
    API -->|/metrics every 5 seconds| Prometheus
    API -->|bounded rotating JSON file| Volume[service_logs volume]
    Volume -->|read only| Alloy
    Alloy -->|JSON + bounded labels| Loki
    Prometheus -->|rules every 5 seconds| Alertmanager
    Prometheus --> Grafana
    Loki --> Grafana
```

Alloy reads a shared named volume rather than the Docker socket or host logs.
The app runs as UID 10001, writes JSON to stdout and optionally `LOG_FILE`, and
rotates at 5 MiB with three backups. The collector persists its file offsets.
Loki indexes `service_name`, `environment`, `level`, plus a fixed filename.
`request_id`, raw URL and status remain JSON fields, parsed using `| json`.
Metrics continue to use bounded route templates. Only UUID request IDs are
accepted from clients; all other inputs get a new UUID. The response header and
request/exception JSON records share that ID. Query strings are not logged.

The readiness gauge is refreshed at scrape time, so readiness alerts work even
when no browser or readiness probe is polling. RED work panels filter to `/`
and `/work`; health probes, fault controls and console requests do not dilute
the error percentage or latency percentiles. Low-traffic error/latency alerts
require at least ten observations within a minute.

| Persistent volume | Content / bound |
|---|---|
| `prometheus_data` | time series, retention 15 days |
| `loki_data` | TSDB v13 index/chunks/WAL, retention 7 days via compactor |
| `alloy_data` | file offsets |
| `grafana_data` | Grafana SQLite state |
| `alertmanager_data` | silences and notification state |
| `service_logs` | active JSON log + three rotated backups, about 20 MiB total |

`docker compose down` preserves named volumes; `down -v` erases them. Retention
is asynchronous and does not impose a hard disk quota. Size disks accordingly.
File collection is a local single-process solution: long collector downtime
through several rotations can lose logs. Use Kubernetes stdout collection and
durable object storage for the cloud platform.

## Rules and response

| Rule | Trigger | Hold | First checks |
|---|---|---|---|
| `SentinelTargetDown` | scrape down or service target absent | 30 s | process, `/healthz`, target URL |
| `SentinelNotReady` | readiness = 0 | 20 s | warm-up, `/readyz`, fault logs |
| `SentinelHighErrorRate` | work 5xx > 5%, >= 10 work requests/min | 30 s | Loki exceptions, recent change |
| `SentinelHighLatency` | work p95 > 500 ms, >= 10 work samples/min | 1 min | load, saturation, dependency latency |
| `SentinelTelemetryDown` | Loki, Alloy or Alertmanager scrape down | 30 s | failed target and container logs |

Alertmanager groups by alert name/job. The `local-ui` receiver intentionally
has no external integration. Receiving alerts in its API/UI proves routing;
it does not prove delivery to Slack, email or an on-call system. Configure a
real receiver separately with secrets. No automated production remediation is
enabled. Investigate and approve the action before changing a real service.

For the local controlled experiment only:

```sh
curl -X POST 'http://127.0.0.1:8000/fault?rate=1&unready=true'
curl -X POST 'http://127.0.0.1:8000/recover'
```

The end-to-end script always attempts `/recover` in `finally` even if an
assertion or screenshot fails. Abrupt process termination can bypass cleanup;
the manual recovery command above restores the local fault state.

## Integration with the existing Kubernetes chart

The existing `deploy/helm/sentinel-service` chart already exposes `/metrics`
and has an optional ServiceMonitor. With Prometheus Operator installed, enable
`metrics.serviceMonitor.enabled` and set `metrics.serviceMonitor.labels` to
match the operator's ServiceMonitor selector. Its namespace selector must also
include the Sentinel release namespace. Without the CRD, the chart deliberately
omits the ServiceMonitor. The chart's NetworkPolicy already permits scrapes
from its configured `networkPolicy.monitoringNamespace` (default `monitoring`).

For Kubernetes, collect the application's JSON stdout using Alloy's Kubernetes
discovery/collection rather than mounting the local Compose log volume. This
delivery verifies Compose; it does not install a monitoring operator or a Loki
cluster into EKS, or change the existing Argo CD/Kyverno ownership boundaries.

## Useful queries

```promql
sum(rate(sentinel_requests_total{job="sentinel-service",path=~"/|/work"}[1m]))
sentinel_ready{job="sentinel-service"}
ALERTS{alertname=~"Sentinel.*",alertstate="firing"}
```

```logql
{service_name="sentinel-sample-service"} | json
{service_name="sentinel-sample-service"} | json | status >= 500
{service_name="sentinel-sample-service"} | json | request_id="PASTE_UUID"
{service_name="sentinel-sample-service",level="ERROR"}
```

## Validation and screenshots

```sh
python -m pytest -q
ruff check .
docker compose config --quiet
docker compose exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
docker compose exec -T -w /etc/prometheus prometheus promtool test rules alerts.test.yml
docker compose exec -T alloy alloy validate /etc/alloy/config.alloy
docker compose exec -T alertmanager amtool check-config /etc/alertmanager/alertmanager.yml
python scripts/observability_test.py
```

The rule unit tests check hold times, recovery, missing targets, healthy probe
traffic and low-traffic suppression. The live test checks five UP targets,
exactly one counter increment per failed request, readiness/error alerts,
delivery to Alertmanager, a correlated exception and request in Loki, every
dashboard query through Grafana, and recovery until alerts resolve. It saves
timestamped machine-readable evidence in `docs/evidence/observability-run.json`.
The GitHub Actions `observability` job repeats the container validation and
end-to-end experiment; its hosted execution must be observed after pushing.

`python scripts/check_observability.py` runs all the native checks above plus
Loki's configuration validator and saves `docs/evidence/config-checks.json`.
After a successful live experiment, `python scripts/observability_persistence.py`
restarts Prometheus, Loki and Alloy and confirms the same historical metrics
and correlated logs are still available. It currently uses the default
monitoring ports and saves `docs/evidence/persistence.json`.

Optional real browser captures (Chrome installed):

```sh
npm install --prefix .tools/browser playwright@1.58.2 --no-audit --no-fund
python scripts/observability_test.py --screenshots
# Edge: set BROWSER_CHANNEL=msedge in your shell before running.
```

Screenshots are saved in `docs/evidence/screenshots/` at baseline, during the
fault, and after recovery. They are actual browser renders of the running stack.
For a Grafana replay of a recorded incident, set `CAPTURE_FROM` and `CAPTURE_TO`
to epoch milliseconds and `CAPTURE_GRAFANA_ONLY=true`, then run
`node scripts/capture_observability.cjs fault` (or `baseline` / `recovered`).
This preserves the Prometheus/Alertmanager captures and records the Grafana
query range in the corresponding `*-capture.json` metadata file.

References: [Alloy file collection](https://grafana.com/docs/alloy/latest/reference/components/loki/loki.source.file/),
[Loki local TSDB configuration](https://grafana.com/docs/loki/latest/configure/examples/configuration-examples/),
[Loki labels](https://grafana.com/docs/loki/latest/get-started/labels/),
[Prometheus rule testing](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/).
