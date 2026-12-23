# Sentinel

## Sentinel operations workspace

After installing the service dependencies, start `python -m uvicorn app.main:app`
or use Docker Compose. Open [the console](http://127.0.0.1:8000/console/).
The shield shows readiness in mint, unready in orange and unknown in gray.
Every five seconds the visible tab checks health, readiness and Prometheus
counters. Browser probe times include network overhead. Request counts
include the probes themselves. Routing recommendations do not change traffic.
Keep the console and metrics behind the same access controls.

Drag the glass sculpture or focus it and use the arrow keys. Scroll through
the three chapters or choose Open workspace. Sound is opt-in. The local
Three.js r180 modules and fonts include their licenses. No frontend build
step or external asset server is required.

Cloud-native platform that runs and supervises AI workloads (ORION) on AWS.

| sprint / month | scope | docs |
|---|---|---|
| Sprint 1 | local service + Prometheus + Grafana, fault experiment | [docs/sprint1_report.md](docs/sprint1_report.md) |
| Month 1 (Yassir, Cloud/K8s) | Terraform AWS foundations (VPC, EKS, ECR, S3, RDS, GitHub OIDC), Helm chart, local Kubernetes 1.36 | [docs/infrastructure.md](docs/infrastructure.md), [docs/kubernetes.md](docs/kubernetes.md) |
| Month 2 (Yassir, CI/CD + DevSecOps) | GitHub Actions, GitOps with Argo CD, image hardening, SBOM, Cosign keyless, Kyverno, policy-as-code on Terraform plans | [docs/cicd-gitops.md](docs/cicd-gitops.md), [docs/security.md](docs/security.md) |
| Months 2–4 (Amine, Backend / SentinelOps / Observability) | Prometheus + Alertmanager + Loki + Alloy + Grafana, SQLite incident ledger + Redis Streams event bus, guarded auto-recovery, DR & Kyverno/Argo CD rotations | [docs/observability.md](docs/observability.md), [docs/amine_backend_sentinelops.md](docs/amine_backend_sentinelops.md) |
| Months 1–4 (Jalal, MLOps / LLMOps / GPU / FinOps) | MLflow registry + DVC pipeline + PSI/KS/JSD drift detection, vLLM GPU gateway + guardrails + Helm/Argo CD, AWS/token FinOps engine, Terraform `finops-budgets` module & independent event bus consumer rotations | [docs/jalal_mlops_llmops_finops.md](docs/jalal_mlops_llmops_finops.md) |
| Months 3–4 (Integration) | Standalone CI/CD, supervised ORION evaluation on Sentinel, cross-axis chaos & DR | [Run the job](integration/README.md) |

## Layout

```
sentinel/
├── app/                    FastAPI service, 3D console (/console/), SentinelOps (/ops/), AI/FinOps console (/ml/), event bus consumers
├── mlops/                  MLflow model registry, DVC reproducible pipeline, PSI/KS/JSD drift detection (Jalal)
├── llmops/                 OpenAI-compatible vLLM gateway, PII/injection guardrails, NVIDIA GPU telemetry (Jalal)
├── finops/                 AWS eu-west-3 & token cost attribution, budget guardrails, optimization engine (Jalal)
├── tests/                  pytest: service, incident backend, observability, MLOps, LLMOps, FinOps, bus consumer, config checks
├── scripts/                smoke/fault tests, k8s_local.py, gitops_local.py, ops_integration.py, jalal_integration.py
├── tools/                  tools.py + tools.lock.json (pinned, SHA-256 verified toolchain)
├── infra/terraform/        modules/ (incl. finops-budgets rotation), stacks/{bootstrap,platform}, envs/
├── infra/policies/         Kyverno JSON guardrails on Terraform plans (+ tests)
├── deploy/helm/            sentinel-service, sentinel-ops, and sentinel-llm (vLLM GPU) charts
├── deploy/policies/        Kyverno admission policies + offline/online/chart test suites
├── deploy/argocd/          AppProjects, app-of-apps, Applications (dev, prod, ops, llm)
├── deploy/platform/        Kyverno and Argo CD Helm values
├── deploy/kind/            local cluster definition, Gitea fixture
├── prometheus/, grafana/, loki/, alloy/, alertmanager/   Full observability & alerting stack
└── Dockerfile, docker-compose.yml, compose.ops.yml, compose.mlops.yml, dvc.yaml, params.yaml
```

CI lives at the repository root: `.github/workflows/sentinel-ci.yml`,
`sentinel-terraform.yml`, `terraform-apply.yml`, and `.github/dependabot.yml`.

## Quick start

Amine's complete backend, Redis event bus, SentinelOps, rotation and recovery
delivery: [runbook](docs/amine_backend_sentinelops.md),
[full report](docs/amine_full_report.md), [PDF](docs/amine_full_report.pdf).
Start with `python scripts/setup_ops.py`, then
`docker compose -f docker-compose.yml -f compose.ops.yml up -d --build`.
Open `/ops/` on the service for the authenticated incident console.

Amine's observability delivery (Prometheus, Grafana, Loki, Alloy and
Alertmanager): [runbook](docs/observability.md),
[report with screenshots](docs/amine_observability_report.md),
[PDF report](docs/amine_observability_report.pdf). Start with
`docker compose up -d --build`, then open
[the observability dashboard](http://127.0.0.1:3000/d/sentinel-observability).
Run `python scripts/observability_test.py` for the full fault/recovery test.
If port 8000 is occupied, set `SERVICE_PORT=18000` in `.env` and pass
`--service http://127.0.0.1:18000` to that test.

```bash
# 0. tools (terraform, helm, kind, trivy, cosign, kyverno, ...) into .tools/bin
python tools/tools.py install

# 1. service tests (hash-locked deps)
python -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.txt -r requirements-dev.txt
source .venv/bin/activate && python -m pytest -q && ruff check .

# 2. local stack (Sprint 1 path still works)
docker compose up -d --build && python scripts/smoke_test.py && python scripts/fault_test.py

# 3. Kubernetes 1.36 on kind, hardened deploy, policies, GitOps
python scripts/k8s_local.py up
python scripts/k8s_local.py deploy && python scripts/k8s_local.py verify
python scripts/k8s_local.py platform && python scripts/k8s_local.py policies
python scripts/gitops_local.py

# 4. infrastructure checks (no AWS account needed)
cd infra/terraform && terraform fmt -recursive -check
for d in modules/* stacks/*; do terraform -chdir=$d init -backend=false && terraform -chdir=$d test; done
cd ../.. && python scripts/policy_tests.py --signatures
```

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | liveness |
| GET | `/readyz` | readiness (503 during warm-up or forced fault) |
| GET | `/metrics` | Prometheus; labels use route templates, unknown paths -> `<unmatched>` |
| GET | `/`, `/work?ms=N` | work (N capped to 0-5000 ms, non-blocking) |
| POST | `/fault?rate=R`, `/fault?unready=true`, `/recover` | **only when `ENABLE_FAULT_INJECTION=true`** (compose, dev); 404 otherwise |

## Verified status (2026-10-30)

| area | result |
|---|---|
| service tests | 13 passed; ruff clean |
| Terraform | 8/8 validate, 26/26 `terraform test`, tflint 0, Trivy IaC 0 MEDIUM+ |
| plan guardrails | 9/9 |
| image | hadolint 0, Trivy fixable HIGH/CRITICAL 0, SBOM 114 packages |
| Kyverno | offline 21/21, chart 56/56, keyless online 2/2, live admission 13/13 |
| kind | `verify` 16/16 checks, smoke + fault experiment through Kubernetes |
| GitOps | 9/9 checks (sync, self-heal, Git-driven rollout, manual prod) |
| workflows | actionlint 0 |
| **not yet run** | anything needing the AWS account: `terraform apply`, ECR push, Cosign signing with the GitHub identity, EKS deployment |
