# Sentinel — Amine Essaouiqui: observability report

Date: 2026-12-23. Base revision: bcc452a. Branch: feat/amine-observability.

## Delivery

Implemented Amine's highlighted Month 2 observability scope: Prometheus, Grafana, Loki, Alloy collection and Alertmanager routing. The PDF's separate event-bus, later SentinelOps remediation and Argo CD/Kyverno rotations are not claimed complete.

Added persistent storage, a 13-panel Grafana dashboard, five alert rules, native rule tests, end-to-end checks and a CI job. Fixed stale readiness metrics and added request correlation IDs with bounded log labels.

## Executed results

- Python: 17 passed, 9 optional Kyverno infrastructure tests skipped; one upstream deprecation warning.
- Ruff: passed. Prometheus/Loki/Alloy/Alertmanager native configuration checks: passed.
- Seven Prometheus rule scenarios: passed, covering all five rule types.
- Prometheus targets: 5/5 UP.
- Grafana: 15 dashboard queries returned data through its datasource proxy.
- Readiness/error alerts fired, reached Alertmanager and resolved after recovery.
- Failed request and exception found in Loki using request ID `ddff04c2-61d6-477e-ab05-af95d164e4d4`.
- Historical metrics/logs survived Prometheus, Loki and Alloy restart.

| Phase | HTTP 200 | HTTP 500 | Error counter delta |
|---|---:|---:|---:|
| baseline | 68 | 0 | 0 |
| fault | 0 | 262 | 262 |
| recovered | 40 | 0 | 0 |

## Screenshots

### Service health during the fault

Grafana replay of the recorded fault period: readiness, work request rates, 5xx errors, work latency and telemetry health. The zero readiness value and firing alert count agree with the injected failure.

![Service health during the fault](evidence/screenshots/fault-grafana.png)

### Five monitored targets

Prometheus scrapes Sentinel, itself, Loki, Alloy and Alertmanager. Internal Docker DNS is used for scrapes; published interfaces are bound to the local machine.

![Five monitored targets](evidence/screenshots/baseline-prometheus-targets.png)

### Detection in Prometheus

SentinelNotReady and SentinelHighErrorRate entered FIRING under controlled failure. Rule unit tests separately validate down, latency and collector-outage scenarios.

![Detection in Prometheus](evidence/screenshots/fault-prometheus-alerts.png)

### Alert delivery and grouping

The firing alerts reached Alertmanager. The local receiver retains visibility in the UI and sends no external notifications.

![Alert delivery and grouping](evidence/screenshots/fault-alertmanager.png)

### Centralized log evidence

Loki query results for the recorded fault period, rendered in Grafana. The automated check additionally matched a failed request and its exception by the same UUID request ID.

![Centralized log evidence](evidence/screenshots/fault-loki-logs.png)

### Recovery verified

Grafana replay at the recorded recovery time: the service is ready again and the active alert count returns to zero. Historical graphs retain the failure period for investigation.

![Recovery verified](evidence/screenshots/recovered-grafana.png)

## Handover and limits

[Runbook](observability.md) · [Live test evidence](evidence/observability-run.json) · [Persistence evidence](evidence/persistence.json) · [PDF report](amine_observability_report.pdf)

Grafana: http://127.0.0.1:3000/d/sentinel-observability. Sentinel uses port 18000 on this machine; set SERVICE_PORT=18000 in .env and pass --service http://127.0.0.1:18000 to the live test.

Local stack verified; hosted CI, cloud/EKS, external notifications, automatic remediation and peer review are not verified. The local receiver sends no messages. Production requires TLS/authentication, secrets, object storage and HA.
