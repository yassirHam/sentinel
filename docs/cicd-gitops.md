# Sentinel — CI/CD and GitOps (Month 2)

## Standalone repository workflows

Pushes to main and pull requests run the Sentinel service and policy
checks, Docker build and scan, and the [ORION evaluation](../integration/README.md).
The ORION repository runs its own CPU tests. Dependabot checks weekly.
Actions are pinned by SHA. The tool installer checks vendor SHA-256 hashes.

* **Sentinel** checks Ruff, pytest, actionlint, Helm, kubeconform and Kyverno.
  The image job runs Hadolint, reports filesystem findings, rejects fixable
  HIGH/CRITICAL image findings and generates an SPDX SBOM.
* **Release** requires manual dispatch of Sentinel on main after AWS
  bootstrap. After checks, the publisher scans the release build, uses OIDC
  to push the immutable SHA tag to ECR, signs the digest, attests the SBOM
  with Cosign and records GitHub provenance. The final commit changes dev
  values only. Production requires a reviewed digest promotion and manual sync.
* **Infrastructure** runs Terraform formatting, validation, mocked tests,
  TFLint and Trivy. Manual dispatch on main selects dev or prod and defaults
  to plan only. The reusable workflow evaluates plan JSON with Kyverno.
  With apply selected, the environment-gated role applies that exact plan.
  Configure required reviewers and limit environment branches to main first.
  No AWS jobs run from pull requests.

## Promotion helper

`scripts/set_image.py` rewrites only `image.repository/tag/digest` of a values
file (validated digest/tag/repository formats, comments preserved). Tested in
`tests/test_set_image.py`. Pushes made with `GITHUB_TOKEN` do not trigger new
workflow runs, so promotion cannot loop.

## Argo CD (`deploy/argocd`, chart 10.11.6 / Argo CD v3.5.6)

| object | purpose |
|---|---|
| `projects/bootstrap.yaml` | project of the root app only: may create `Application` objects in `argocd`, nothing else |
| `projects/sentinel.yaml` | trusted sources (this repo, Kyverno chart repo), destinations (`sentinel-dev`, `sentinel-prod`, `kyverno`), whitelisted cluster kinds, `ResourceQuota`/`LimitRange` blacklisted, prod sync window Mon-Fri 08:00-18:00 Africa/Casablanca, read-only CI role |
| `root-app.yaml` | app-of-apps over `deploy/argocd/apps` |
| `apps/kyverno.yaml` | wave -2, upstream chart 3.9.2 + values from Git (multi-source), server-side apply, no auto-prune |
| `apps/kyverno-policies.yaml` | wave -1, policies with self-heal |
| `apps/sentinel-dev.yaml` | auto-sync, prune, self-heal, namespace labels (PSA restricted, `sentinel.io/env=dev`), HPA-owned replicas ignored |
| `apps/sentinel-prod.yaml` | **manual** sync, `sentinel.io/env=prod` (digest-only admission) |

Server settings (`deploy/platform/argocd-values.yaml`): default RBAC
`role:readonly`, web terminal off, Dex off (SSO on EKS), Argo CD
NetworkPolicies on, Kyverno report kinds excluded from tracking.

## GitOps verification on kind (no push to GitHub)

`scripts/gitops_local.py` snapshots the working tree into an in-cluster Gitea,
points the Applications at it and asserts the whole loop:

```
PASS app-of-apps created all child Applications (1s)
PASS kyverno-policies Synced + Healthy (1s)
PASS sentinel-dev Synced + Healthy (32s)
PASS kyverno (upstream chart) Synced (1s)
PASS sentinel-root (app-of-apps) Synced + Healthy, no flapping (1s)
PASS sentinel-prod not auto-synced (sync=OutOfSync): promotion to prod is manual
PASS self-heal reverted manual drift (LOG_LEVEL back to DEBUG) (6s)
PASS Git commit rolled out by Argo CD (LOG_LEVEL=INFO) (6s)
PASS sentinel-dev Synced + Healthy after the change (50s)
ALL GITOPS CHECKS PASSED
```

Issues found and fixed during this test:

1. The root app was in the `sentinel` project, whose destinations exclude
   `argocd` -> `InvalidSpecError`. Fix: dedicated `sentinel-bootstrap` project
   allowed to create `Application` objects only.
2. `sentinel-dev` Degraded: HPA had no metrics on kind. Fix: metrics-server in
   `k8s_local.py platform` (on EKS it is the EKS add-on).
3. Root app flapping OutOfSync: Argo CD adds `pre-delete-finalizer.*` to the
   Kyverno Application (its chart has PreDelete hooks). Fix: a jq
   `ignoreDifferences` limited to exactly those finalizers +
   `RespectIgnoreDifferences=true`.

## Not verified yet (needs the AWS account + pushing this branch)

* The publish half of `sentinel-ci.yml` (ECR push, Cosign signing with the
  GitHub identity, SLSA attestation) and `sentinel-terraform.yml` plan/apply
  only run on GitHub with the bootstrap roles. Everything they call was run
  locally (build, Trivy gate, Syft, Kyverno, Terraform tests), and the Cosign
  keyless verification path was tested online with a public keyless-signed
  image (security.md).
