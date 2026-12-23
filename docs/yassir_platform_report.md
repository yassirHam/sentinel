# SENTINEL — Consolidated Platform, Security and Operations Evidence

Generated dynamically from JSON evidence files under `docs/evidence/yassir/`, `docs/evidence/amine/`, and `app/console/evidence/`.

## Validation Campaigns & Provenance

| Campaign | Date | Provenance | Scope |
|---|---|---|---|
| Infrastructure validation | 2026-10-30 | Archived measurement (`docs/infrastructure.md`, `docs/kubernetes.md`, `docs/security.md`, `docs/cicd-gitops.md`) | Terraform, Kubernetes, GitOps, image & live Kyverno |
| Application fault recovery | 2026-12-22 | Recorded execution (`docs/evidence/yassir/fault-recovery.json`) | FastAPI `/readyz` 503 + `/work` 500 -> `/recover` |
| SentinelOps integration | 2026-12-23 | Recorded execution (`docs/evidence/amine/validation.json`, `ops-integration.json`, `rollout-guard.json`) | Incident management, Redis Streams, DR, rollout guard |
| GitHub Actions CI | 2026-12-23 | Recorded against commit `e795d57` (`docs/evidence/yassir/github-actions.json`) | Sentinel `#51381482197` / Infrastructure `#51381482121` |
| Final integrated submission | Pending | Pending | Complete repository including remaining contributor |

## Verified Suites (Parsed from Evidence JSON)
- **Terraform (archived 2026-10-30)**: 8/8 validate (PASS), 26/26 mocked tests (PASS), 0 tflint, 0 MEDIUM+ Trivy IaC, 9/9 Kyverno plan guardrails (PASS).
- **Container & Supply Chain (archived 2026-10-30)**: 225 MB image, 0 hadolint, 0 fixable HIGH/CRITICAL Trivy CVEs (reduced from 5), 114-package Syft SPDX 2.3 SBOM, 2/2 online Cosign verification (PASS).
- **Kubernetes & GitOps (archived 2026-10-30 / recorded 2026-12-23)**: 16/16 kind 1.36 checks (PASS), Kyverno admission (21 offline pods, 56 chart, 5 plaintext credentials, 13 live webhooks), 9/9 Argo CD GitOps checks (6 s drift self-heal), and `ROLLED_BACK` Kubernetes rollout-guard test (`kind-sentinel-amine`).
- **Service, Observability & Recovery (recorded 2026-12-23)**: 40/40 local pytest (PASS), 121.0 ms live FastAPI fault recovery, 37.035 s Alertmanager-to-SentinelOps auto-recovery, 0.341 s SQLite disaster restore, 60/60 concurrent HTTP 200 (`p50 = 56.4 ms`, `p95 = 72.0 ms`).
- **Pending AWS Boundary**: Live `terraform apply`, ECR push, GitHub-OIDC Cosign signing, and EKS deploy require an active AWS account.

![Verification Coverage](evidence/yassir/figures/yassir_sentinel_verification.png)
![Container Security and SBOM](evidence/yassir/figures/yassir_container_sbom.png)
![Recovery and Latency Timings](evidence/yassir/figures/yassir_gitops_recovery.png)
![AWS Dev FinOps Estimate](evidence/yassir/figures/yassir_finops_cost.png)
