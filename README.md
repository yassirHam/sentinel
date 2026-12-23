# SENTINEL — Cloud-Native Platform, DevSecOps, Observability, MLOps & FinOps

## 1. Project Overview
SENTINEL combines locally validated infrastructure automation, Kubernetes admission controls, GitOps, observability, incident recovery, MLOps, LLMOps/vLLM GPU serving, and FinOps for operating AI workloads (specifically ORION). Recorded validation campaigns cover the implemented components across all three engineering axes, while live AWS deployment remains pending.

## 2. Engineering Objectives
- **Cloud Foundations**: Modular, unit-tested AWS Terraform stacks isolating `bootstrap` from `platform` with zero static CI keys (GitHub OIDC) and FinOps budget/anomaly guardrails.
- **Supply-Chain Security**: SHA-256 locked tooling, zero fixable HIGH/CRITICAL container CVEs, SPDX 2.3 SBOM, Cosign keyless signing, and Kyverno 1.19 CEL admission and plan guardrails.
- **Declarative GitOps & Rollback**: Argo CD app-of-apps reconciliation with 6-second dev drift self-heal, manual digest-only prod promotion, and automated Kubernetes rollout-guard rollback.
- **Observability & SentinelOps**: Prometheus, Grafana, Loki, Alloy, Alertmanager, SQLite WAL transactional outbox, Redis Streams consumer groups with dead-lettering, guarded recovery, and online backup/DR.
- **MLOps, LLMOps/vLLM & FinOps**: Deterministic DVC + MLflow registry with quality gates and rollback, statistical drift detection (PSI, KS, JSD, F1), OpenAI-compatible vLLM gateway with PII/injection guardrails and AWQ-INT4 saturation failover, AWS `eu-west-3` FinOps engine, and an independent `sentinel-mlops-finops` Redis Streams consumer.

## 3. Team Contributions
- **Yassir HAMRI**: AWS Terraform foundations (6 modules, bootstrap/platform, FinOps estimation), Kubernetes 1.36 hardening (Helm, PSA restricted, NetworkPolicy, kind 3-zone), CI/CD, Argo CD GitOps, DevSecOps (toolchain SHA-256 lock, image hardening, Trivy, Syft, Cosign, Kyverno CEL), and live operations console (`/console/`).
- **Amine ESSAOUIQUI**: Observability stack (Prometheus rules, Grafana dashboards, Loki, Alloy, Alertmanager), incident backend & event bus (SQLite WAL outbox, Redis Streams, Bearer API, `/ops/`), SentinelOps guarded recovery worker, Kubernetes rollout-guard rollback, backup/DR, and plaintext credential policy.
- **Jalal GRINI**: MLOps (reproducible DVC pipeline, MLflow model registry & rollback, PSI/KS/JSD/F1 drift detection), LLMOps/vLLM/GPU (OpenAI-compatible gateway, PII & prompt-injection guardrails, A10G KV-cache telemetry, AWQ-INT4 failover, `sentinel-llm` Helm/Argo CD), FinOps engine + Terraform `finops-budgets` module, independent `sentinel-mlops-finops` Redis Streams consumer, and `/ml/` console.

## 4. Global Architecture
Code pushes trigger pinned GitHub Actions workflows (tests, Hadolint, Trivy, Syft SBOM, Terraform validate/tflint/Trivy IaC, Helm/kubeconform, and `scripts/jalal_integration.py`). Argo CD reconciles Kyverno 1.19, admission policies, `sentinel-dev`, `sentinel-ops`, `sentinel-llm`, and `sentinel-prod` onto Kubernetes 1.36. At runtime, Prometheus scrapes `/metrics` (including 7 MLOps/LLMOps/FinOps metric families), Alloy ships rotating JSON logs to Loki, Alertmanager routes alerts to the Incident API, SQLite WAL commits incidents and outbox atomically, and Redis Streams (`sentinel:events`) fans out to both `sentinelops` (Amine) and `sentinel-mlops-finops` (Jalal) independent consumer groups.

## 5. Cloud Infrastructure (AWS Terraform)
Two privilege-separated stacks under `infra/terraform/`:
- `stacks/bootstrap`: S3 remote state bucket, immutable KMS-encrypted ECR repos, and 3 GitHub OIDC IAM roles (1 h sessions, explicit deny on `/sentinel-ci/`).
- `stacks/platform`: 3-AZ VPC (`10.40.0.0/16` dev, `10.41.0.0/16` prod, emptied default SG, 90-day KMS flow logs, S3 Gateway Endpoint), EKS 1.36 (private API, KMS secrets, IMDSv2 hop limit 1, Pod Identity, tainted `nvidia.com/gpu` pool for ORION/vLLM), S3 MLflow/DVC buckets, isolated RDS PostgreSQL 17, and `modules/finops-budgets` (KMS-encrypted SNS topic, AWS Budgets 80%/100%, Cost Anomaly Monitor).
- Dev FinOps estimate (`eu-west-3`): `~$315/mo` always-on (`~$172/mo` with nightly teardown).

## 6. Kubernetes and Containerization
- Multi-stage digest-pinned image (`python:3.13-slim-trixie`, `225 MB`, UID `10001`, read-only rootfs, `--no-server-header`); stripping `pip`, `setuptools`, `wheel`, and `ensurepip` eliminated all 5 fixable HIGH/CRITICAL CVEs (`0` remaining).
- Helm charts (`deploy/helm/sentinel-service`, `deploy/helm/sentinel-ops`, `deploy/helm/sentinel-llm`) hardened under Pod Security Admission `restricted`, non-root security contexts, dropped capabilities, resource limits, and liveness/readiness probes.

## 7. CI/CD and GitOps
- GitHub Actions (`sentinel-ci.yml`, `sentinel-terraform.yml`) pin all actions by full commit SHA.
- Argo CD (`v3.5.6`, `deploy/argocd/`) enforces wave-ordered app-of-apps delivery: Wave `-2` Kyverno, Wave `-1` CEL policies, Wave `0` workloads (`sentinel-dev` auto-sync + 6 s drift self-heal; `sentinel-llm` GPU serving; `sentinel-prod` manual sync inside Mon–Fri 08:00–18:00 Africa/Casablanca window, digest mandatory).

## 8. DevSecOps
- **Toolchain lock**: `tools/tools.py` enforces vendor SHA-256 digests (`tools/tools.lock.json`).
- **SBOM & Signing**: Syft SPDX 2.3 (114 packages: 92 deb, 17 PyPI, 4 generic, 1 OCI); Cosign keyless (Fulcio + Rekor) verified online (`2/2`).
- **Kyverno 1.19 CEL**: 6 cluster policies (`pod-hardening`, `require-resources`, `require-probes`, `image-references`, `verify-signed-images`, `no-plaintext-credentials`) + 9 Terraform plan JSON guardrails.

## 9. Observability
Prometheus scrapes `/metrics` every 5 s with route-template cardinality guards (`<unmatched>` for unknown paths); Grafana visualizes RED, Ops, and MLOps/FinOps dashboards (`sentinel-observability.json`, `sentinel-ops.json`, `sentinel-mlops-finops.json`); Alloy ships rotating JSON logs to Loki; Alertmanager routes verified alert rules (`alerts.yml`, `ops-alerts.yml`, `mlops-alerts.yml`).

## 10. Incident Management and SentinelOps
Opt-in Bearer-authenticated `/api/v1/*` API (`ENABLE_CONTROL_API=true`, token >= 32 chars) and `/ops/` console persist incidents and outbox events atomically in SQLite WAL. Redis Streams (`sentinel:events`, AOF, `noeviction`) delivers to the `sentinelops` consumer group with 5 s crash reclaim and dead-lettering after 3 failed attempts. End-to-end Alertmanager-to-verified-recovery completed in **37.035 s**; concurrent load passed **60/60 HTTP 200** at concurrency 12 (`p50 = 56.4 ms`, `p95 = 72.0 ms`).

## 11. MLOps, LLMOps/vLLM and FinOps
- **DVC + MLflow**: Deterministic SHA-256 dataset (`010952e1875afe9d`), accuracy `96.67%`, F1 `0.9333`, Brier `0.0329`, automatic Production promotion.
- **Drift -> Autonomous Rollback**: Severe drift injection (`PSI 0.0 -> 8.447`, `JSD 0.126`, `F1 drop 0.14`) triggers `sentinel-mlops-finops` consumer to roll back `orion-defect-detector` from `v2` to `v1` with UUID duplicate suppression.
- **LLMOps / vLLM / GPU**: Under KV-cache saturation, `Qwen/Qwen2.5-7B-Instruct` fails over to `Qwen/Qwen2.5-1.5B-Instruct-AWQ` (`TTFT 49.06 ms`, `76.1 tok/s`), redacts PII (3 verified in live E2E), and blocks prompt injection with HTTP `400`.
- **FinOps**: Idle `g5.xlarge` scale-to-zero remediation cuts projected monthly spend from `$1,122.30/mo` to `$295.94/mo` (`$826.36/mo` saved). See `docs/jalal_mlops_llmops_finops.md`.

## 12. Disaster Recovery & Rollback
- Online SQLite backup and isolated disaster restore verified `integrity: ok` across 27 incidents and 38 events in **0.341 s**; full service + Redis restart preserved ledger in **3.776 s**.
- Real Kubernetes rollout-guard rollback (`scripts/rollout_guard.py`) on `kind-sentinel-amine` detected an invalid candidate image and executed automatic rollback (`result: ROLLED_BACK`).
- Live FastAPI fault-recovery experiment (`scripts/rollback_experiment.py`) verified `/readyz 503` + `/work 500` -> bounded-backoff `/recover` -> `/readyz 200` in **123.7 ms** with `0` post-recovery errors.

## 13. Experimental Validation & Deployment Compatibility Matrix

| Validation Suite | Recorded Result | Environment | Evidence Location |
|---|---|---|---|
| Python test suite (`pytest` + `ruff`) | **49 passed, 9 docker-skipped (0 lint)** | Local | Merged `main` (`pytest -q`, `ruff check .`) |
| Amine validation campaign (`pytest`, Kyverno offline, Helm, actionlint) | **40/40 pytest · 21/56/5 Kyverno · PASS** | Local | `docs/evidence/amine/validation.json` |
| Jalal MLOps/LLMOps/FinOps integration & live E2E | **PASS (0.354 s) · 30/30 concurrent (`p95 52.4 ms`)** | Local | `docs/evidence/jalal/integration.json`, `live-e2e.json` |
| Terraform validate / mocked tests / plan guardrails | **8/8 · 26/26 · 9/9 PASS** | Offline | `docs/evidence/yassir/terraform-*.json` |
| Container image (Hadolint / Trivy / Syft) | **0 / 0 fixable / 114 pkgs** | Local Docker | `docs/evidence/yassir/image-security.json` |
| Kyverno live webhooks / kind 1.36 / GitOps | **13 · 16 · 9 PASS (6 s heal)** | kind 1.36 | `docs/evidence/yassir/gitops-recovery.json` |
| Kubernetes rollout-guard rollback | **ROLLED_BACK** | kind 1.36 | `docs/evidence/amine/rollout-guard.json` |
| SentinelOps auto-recovery & DR restore | **37.035 s / 0.341 s** | Docker Compose | `docs/evidence/amine/ops-integration.json` |
| Live FastAPI fault recovery | **123.7 ms (0 post-errors)** | Local FastAPI | `docs/evidence/yassir/fault-recovery.json` |

| Component | Local validation | Docker Compose | `kind` | AWS |
|---|---|---|---|---|
| Terraform (VPC / EKS / ECR / RDS / OIDC / FinOps Budgets) | Mocked tests (`26/26`, `9/9` plan) | N/A | N/A | Pending |
| FastAPI service (`/healthz`, `/readyz`, `/metrics`, `/console/`) | Unit-tested | Verified | Verified | Pending |
| SentinelOps (Incident API, Outbox, Redis, Worker, `/ops/`) | Integration-tested | Verified | Recorded deployment | Pending |
| MLOps / LLMOps / FinOps (`/ml/`, DVC, MLflow, vLLM gateway, consumer) | Integration-tested (`PASS`) | Configured (`compose.mlops.yml`) | Helm/Argo CD configured | Pending |
| Observability (Prometheus, Grafana, Loki, Alloy, Alertmanager) | Configuration-tested | Verified | Partial | Pending |
| Argo CD GitOps & Kyverno 1.19 Admission | Configuration-tested | N/A | Verified | Pending |

## 14. Interactive Demonstration

Choose one option below (separate ports avoid conflicts; keep fault injection restricted to local demonstrations).

### Option A — Standalone FastAPI Backend + All 3 Consoles (Port 8001)
```powershell
# Windows PowerShell
$env:ENABLE_FAULT_INJECTION="true"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
# Open http://127.0.0.1:8001/console/  (Platform / DevSecOps)
# Open http://127.0.0.1:8001/ops/      (Incident / SentinelOps)
# Open http://127.0.0.1:8001/ml/       (MLOps / vLLM / FinOps)
```
```bash
# Linux / macOS
ENABLE_FAULT_INJECTION=true python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

### Option B — Full Integrated Docker Compose Stack (Port 8000 + Grafana :3000)
```bash
python scripts/setup_ops.py
docker compose -f docker-compose.yml -f compose.ops.yml -f compose.mlops.yml up -d --build
# Open http://127.0.0.1:8000/ops/ , http://127.0.0.1:8000/ml/ , and http://127.0.0.1:3000
```

## 15. Limitations and Deployment Status
- **AWS live deployment pending**: `terraform apply` (`bootstrap`/`platform`), live ECR push, GitHub-OIDC Cosign signing, AWS Budgets creation, and EKS GPU scheduling require an active AWS account.
- **Unfixed OS CVEs**: 44 unfixed HIGH Debian base findings have no upstream patch; distroless Python migration is planned.
- **NetworkPolicy scope**: `sentinel-service` enforces DNS-only egress for the standalone stateless service; `sentinel-ops` and `sentinel-llm` define separate namespace-scoped network policies.
