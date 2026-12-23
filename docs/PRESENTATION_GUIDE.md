# Sentinel — Final Presentation & Live Demo Guide

**Team (TDIA3):** Yassir Hamri (Cloud/IaC/K8s/DevSecOps) · Amine Essaouiqui (Backend/SentinelOps/Observability) · Jalal Grini (MLOps/LLMOps/GPU/FinOps)

## 1. One-Command Live Launch

```powershell
# Activate / use the project venv and start the unified Sentinel platform:
$env:WARMUP_SECONDS='0'
$env:ENABLE_FAULT_INJECTION='true'
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open the three live web consoles side by side:
1. **Yassir — 3D Service & Telemetry Console**: `http://127.0.0.1:8000/console/`
2. **Amine — SentinelOps Incident Control Plane**: `http://127.0.0.1:8000/ops/`
3. **Jalal — MLOps, LLMOps/vLLM/GPU & FinOps Console**: `http://127.0.0.1:8000/ml/`

## 2. Jalal's 3-Minute Live Demo Script (`/ml/`)

1. **One-Click End-to-End Demo**: Click **`▶ Run Live Demo`** in the top-right header to run the full 5-step closed loop (DVC pipeline → Severe Drift → GPU KV-Cache Saturation + AWQ-INT4 fallback → FinOps Scale-to-Zero → Baseline Recovery).
2. **MLOps (DVC + MLflow + Drift)**:
   - Click **`Run DVC`** to execute `prepare -> train -> evaluate -> drift` with SHA-256 dataset lineage and automatic MLflow quality-gate promotion.
   - Click **`Severe Drift`** to show PSI / KS / JSD crossing critical thresholds, then click **`Rollback`** to quarantine the degraded version and restore the previous verified Production model.
3. **LLMOps / vLLM / GPU**:
   - Click **`Test PII Redaction`** chip → show automatic redaction of email & AWS `AKIA...` key before inference.
   - Click **`Test Injection Block`** chip → show HTTP 400 prompt-injection guardrail block.
   - Click **`Saturate KV`** then click **`FinOps Advice`** → show automatic failover from `Qwen/Qwen2.5-7B-Instruct` to quantized `Qwen/Qwen2.5-1.5B-Instruct-AWQ`.
4. **FinOps & Rotations**:
   - Click **`Spike`** or lower the monthly budget input → show 80%/100% budget breach detection and AWS `eu-west-3` hourly breakdown.
   - Click **`Scale 0`** → show monthly forecast drop by `$826/mo` when scaling idle `g5.xlarge` GPUs to zero.
   - Highlight the two required rotations:
     - **Terraform rotation**: `infra/terraform/modules/finops-budgets/` (KMS-encrypted SNS + AWS Budgets + Cost Explorer Anomaly Detection).
     - **Event Bus Consumer rotation**: `app/mlops_consumer.py` (independent `sentinel-mlops-finops` Redis Streams consumer group with CloudEvents `event_id` deduplication).

## 3. Automated Proof Commands (if asked by the jury)

```powershell
# Full unit, integration, cross-axis & config suite (49 passed)
.\.venv\Scripts\python -m pytest -q

# Security & lint check (0 errors)
.\.venv\Scripts\ruff check .

# Jalal MLOps/LLMOps/FinOps chaos lab -> docs/evidence/jalal/integration.json
.\.venv\Scripts\python scripts/jalal_integration.py

# Real-world Node.js HTTP E2E & 30-request concurrency burst -> docs/evidence/jalal/live-e2e.json
node scripts/test_live_e2e.mjs http://127.0.0.1:8000
```
