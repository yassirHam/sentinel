"""Tests for Jalal's FinOps axis: AWS pricing, token attribution, and optimization engine."""

from __future__ import annotations

import pytest

from finops.engine import FinOpsEngine


def test_finops_cost_attribution_and_idle_gpu_recommendation():
    eng = FinOpsEngine(environment="dev", monthly_budget_usd=1200.0)
    eng.record_llm_usage("mlops", "Qwen/Qwen2.5-7B-Instruct", 1500, 0.0012)
    eng.record_llm_usage("llmops", "Qwen/Qwen2.5-1.5B-Instruct-AWQ", 2000, 0.0004)

    snap = eng.evaluate(gpu_replicas=1, gpu_utilization=0.05)
    assert snap["token_spend_usd"]["total_requests"] == 2
    assert snap["token_spend_usd"]["by_team"]["mlops"] == 0.0012
    rec_ids = {r["id"] for r in snap["recommendations"]}
    assert "finops-gpu-scale-to-zero" in rec_ids
    assert "finops-gpu-spot-instances" in rec_ids
    assert snap["potential_monthly_savings_usd"] > 500.0


def test_finops_budget_thresholds_and_prod_sizing():
    eng = FinOpsEngine(environment="prod", monthly_budget_usd=2500.0)
    normal = eng.evaluate(gpu_replicas=0, gpu_utilization=0.0)
    assert normal["budget_status"] == "ok"

    eng.simulate_spike(3.5)
    breach = eng.evaluate(gpu_replicas=1, gpu_utilization=0.80)
    assert breach["budget_status"] == "critical"
    assert any(r["id"] == "finops-budget-exceeded" for r in breach["recommendations"])

    with pytest.raises(ValueError, match="positive"):
        eng.set_budget(0)
