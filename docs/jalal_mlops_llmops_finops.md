# Jalal's MLOps, LLMOps/vLLM/GPU, FinOps & Rotations

This document covers the architecture, operation, and verification of the third
Sentinel axis assigned to **Jalal Grini** in `Sentinel_Repartition.pdf`:

- **Pilote MLOps**: MLflow experiment tracking & model registry with quality
  gates and automated rollback, reproducible DVC pipeline (`dvc.yaml`,
  `params.yaml`), and statistical drift detection (PSI, KS-test, JSD, F1 concept
  drift).
- **Pilote LLMOps / vLLM / GPU**: OpenAI-compatible vLLM inference gateway with
  prompt-injection & PII redaction guardrails, NVIDIA A10G GPU & KV-cache
  telemetry, automatic fallback to quantized AWQ-INT4 models under GPU
  saturation, and hardened Kubernetes/Helm + Argo CD deployment targeting the
  EKS `g5.xlarge` GPU pool.
- **Pilote FinOps**: Real-time AWS `eu-west-3` infrastructure & LLM token cost
  attribution, monthly forecasting, budget guardrails (80% warning / 100%
  critical), idle GPU detection, and automated scale-to-zero / Spot /
  quantization recommendations.
- **Rotation 1 — Terraform**: `infra/terraform/modules/finops-budgets/`
  (KMS-encrypted SNS alert topic, AWS Budgets monthly guardrails, and Cost
  Explorer Anomaly Monitor), wired into `infra/terraform/stacks/platform/`.
- **Rotation 2 — Event Bus Consumer**: Independent Redis Streams consumer group
  (`sentinel-mlops-finops`) on Amine's `sentinel:events` stream, deduplicating
  strictly by CloudEvents `event_id` UUID and executing autonomous MLOps/FinOps
  reactions without sharing SQLite.

## Architecture

```mermaid
flowchart LR
    DVC[DVC Pipeline\nprepare -> train -> eval -> drift] --> MLflow[MLflow Registry\nStaging / Prod / Rollback]
    Drift[Drift Detector\nPSI / KS / JSD / F1] -->|metrics| Prom[Prometheus + Alerts]
    vLLM[vLLM Gateway + Guardrails\nPII + Injection + AWQ Fallback] --> GPU[GPU Telemetry\nA10G / KV-Cache]
    GPU --> FinOps[FinOps Engine\nAWS eu-west-3 + Token Cost]
    Drift -->|critical drift| Bus[(Redis Streams\nsentinel:events)]
    FinOps -->|idle GPU / budget| Bus
    Bus -->|group: sentinel-mlops-finops| Consumer[Jalal Bus Consumer\nUUID Dedupe]
    Consumer -->|rollback| MLflow
    Consumer -->|scale-to-zero| GPU
```

## Quick start (local or full integrated stack)

```bash
# 1. Start the service directly and open all 3 consoles
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
#   Yassir Console: http://127.0.0.1:8000/console/
#   Amine Ops UI:   http://127.0.0.1:8000/ops/
#   Jalal AI/FinOps: http://127.0.0.1:8000/ml/

# 2. Or start the full integrated Docker Compose stack (Yassir + Amine + Jalal)
python scripts/setup_ops.py
docker compose -f docker-compose.yml -f compose.ops.yml -f compose.mlops.yml up -d --build

# 3. Run the reproducible DVC MLOps pipeline directly
python -m mlops.dvc_pipeline run

# 4. Run Jalal's end-to-end integration & chaos verification (exports evidence JSON)
python scripts/jalal_integration.py
```

## API endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/ml/status` | Unified MLOps, GPU, FinOps, and bus consumer overview |
| `GET` | `/api/v1/ml/registry` | MLflow runs, registered versions, and promotion/rollback transitions |
| `POST` | `/api/v1/ml/registry/rollback` | Quarantine current Production model and restore previous Archived version |
| `POST` | `/api/v1/ml/dvc/run` | Execute reproducible DVC pipeline stages (`prepare -> train -> eval -> drift`) |
| `GET` / `POST` | `/api/v1/ml/drift`, `/drift/evaluate`, `/drift/simulate` | Inspect or evaluate statistical feature/prediction/concept drift |
| `GET` | `/api/v1/llm/models` | OpenAI-compatible model catalog (`Qwen2.5-7B`, `Qwen2.5-1.5B-AWQ`, `orion-qa-3b`) |
| `POST` | `/api/v1/llm/chat/completions` | OpenAI-compatible vLLM gateway with PII redaction, injection block & AWQ fallback |
| `GET` / `POST` | `/api/v1/llm/gpu`, `/gpu/fault`, `/gpu/scale`, `/gpu/recover` | NVIDIA A10G telemetry, chaos injection, and FinOps scale-to-zero |
| `GET` / `PUT` / `POST` | `/api/v1/finops/summary`, `/budget`, `/simulate` | AWS/token cost attribution, monthly forecast, and optimization recommendations |
| `GET` | `/api/v1/ml/consumer/status` | Independent `sentinel-mlops-finops` event bus consumer status & audit log |

## Verified evidence (`docs/evidence/jalal/integration.json`)

Executed end-to-end via `python scripts/jalal_integration.py` and `pytest`:

- **DVC + MLflow**: Deterministic SHA-256 dataset match across runs (`010952e1875afe9d`),
  F1 `0.9333`, Brier `0.0329`, automatic Production promotion.
- **Drift chaos -> Autonomous rollback**: Injected severe shift (`PSI 0.0 -> 8.447`,
  `JSD 0.126`, `F1 drop 0.14`); independent bus consumer rolled back Production
  from `v2` to `v1` and suppressed duplicate `event_id` delivery.
- **LLMOps / vLLM / GPU saturation**: Under KV-cache saturation, `Qwen/Qwen2.5-7B-Instruct`
  automatically failed over to `Qwen/Qwen2.5-1.5B-Instruct-AWQ` (`TTFT 49.06 ms`,
  `76.1 tok/s`), redacted PII emails/keys, and blocked prompt injection with HTTP `400`.
- **FinOps idle GPU remediation**: Consumer scaled idle `g5.xlarge` GPU replicas to `0`,
  reducing projected monthly spend from `$1,122.30/mo` to `$295.94/mo` (`$826.36/mo` saved).
- **Prometheus & Grafana**: All 7 metric families exposed on `/metrics`, alert rules
  configured in `prometheus/mlops-alerts.yml`, and dashboard provisioned in
  `grafana/dashboards/sentinel-mlops-finops.json`.
