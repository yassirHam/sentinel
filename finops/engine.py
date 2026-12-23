"""FinOps cost attribution, forecasting, budget guardrails, and optimization engine.

Prices are aligned with AWS `eu-west-3` (Paris) resources provisioned in
`infra/terraform/envs/dev.tfvars` and `infra/terraform/envs/prod.tfvars`.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

from prometheus_client import Counter, Gauge

HOURLY_COST = Gauge(
    "sentinel_finops_hourly_cost_usd",
    "Current estimated hourly infrastructure + GPU burn rate in USD.",
    ["environment"],
)
MONTHLY_FORECAST = Gauge(
    "sentinel_finops_monthly_forecast_usd",
    "Projected 30-day monthly spend in USD.",
    ["environment"],
)
BUDGET_UTIL = Gauge(
    "sentinel_finops_budget_utilization_ratio",
    "Projected monthly spend divided by configured monthly budget.",
    ["environment"],
)
GPU_IDLE_RATIO = Gauge(
    "sentinel_finops_gpu_idle_ratio",
    "Fraction of allocated GPU capacity currently idle (0..1).",
    ["environment"],
)
POTENTIAL_SAVINGS = Gauge(
    "sentinel_finops_potential_savings_usd",
    "Estimated monthly USD savings from active FinOps recommendations.",
    ["environment"],
)
TOKEN_COST_TOTAL = Counter(
    "sentinel_finops_token_cost_usd_total",
    "Cumulative LLM token inference cost in USD.",
    ["team", "model"],
)

HOURS_PER_MONTH = 730.0

# AWS eu-west-3 (Paris) hourly unit rates (USD/hour)
AWS_PRICING_USD_HR: dict[str, float] = {
    "eks_control_plane": 0.10,
    "t3.large": 0.0912,
    "m6i.large": 0.107,
    "m6i.large_spot": 0.037,
    "m6i.xlarge": 0.214,
    "g5.xlarge": 1.132,
    "g5.xlarge_spot": 0.453,
    "db.t4g.micro": 0.018,
    "db.t4g.medium": 0.073,
    "nat_gateway": 0.048,
}


@dataclass
class Recommendation:
    id: str
    category: str  # gpu_rightsizing | spot_adoption | quantization | budget_guardrail
    severity: str  # info | warning | critical
    title: str
    detail: str
    estimated_monthly_savings_usd: float


class FinOpsEngine:
    """Tracks cloud/GPU/token spend, evaluates budgets, and recommends optimizations."""

    def __init__(
        self,
        environment: str = "dev",
        monthly_budget_usd: float = 500.0,
    ) -> None:
        self.environment = environment
        self.monthly_budget_usd = monthly_budget_usd
        self.team_token_spend: dict[str, float] = {"mlops": 0.0, "llmops": 0.0, "platform": 0.0}
        self.model_token_spend: dict[str, float] = {}
        self.total_requests: int = 0
        self.total_tokens: int = 0
        self._budget_override_multiplier: float = 1.0
        self.last_snapshot: dict[str, Any] = {}
        self._lock = threading.RLock()

    def record_llm_usage(self, team: str, model: str, tokens: int, cost_usd: float) -> None:
        with self._lock:
            self.team_token_spend[team] = round(self.team_token_spend.get(team, 0.0) + cost_usd, 8)
            self.model_token_spend[model] = round(self.model_token_spend.get(model, 0.0) + cost_usd, 8)
            self.total_requests += 1
            self.total_tokens += tokens
        TOKEN_COST_TOTAL.labels(team=team, model=model).inc(cost_usd)

    def set_budget(self, monthly_budget_usd: float) -> None:
        if monthly_budget_usd <= 0:
            raise ValueError("monthly_budget_usd must be positive")
        with self._lock:
            self.monthly_budget_usd = float(monthly_budget_usd)

    def simulate_spike(self, multiplier: float = 1.0) -> None:
        """Chaos helper to simulate runaway spend (e.g. multiplier=3.5 triggers budget breach)."""
        with self._lock:
            self._budget_override_multiplier = max(0.5, min(multiplier, 10.0))

    def _infra_breakdown(self, gpu_replicas: int, gpu_spot: bool = False) -> dict[str, float]:
        """Hourly cost breakdown matching dev.tfvars and prod.tfvars."""
        gpu_rate = AWS_PRICING_USD_HR["g5.xlarge_spot" if gpu_spot else "g5.xlarge"]
        if self.environment == "prod":
            return {
                "eks_control_plane": AWS_PRICING_USD_HR["eks_control_plane"],
                "system_nodes": 3 * AWS_PRICING_USD_HR["m6i.large"],
                "workload_nodes": 2 * AWS_PRICING_USD_HR["m6i.xlarge"],
                "gpu_nodes": gpu_replicas * gpu_rate,
                "rds_mlflow": 2 * AWS_PRICING_USD_HR["db.t4g.medium"],  # multi-AZ
                "nat_gateways": 3 * AWS_PRICING_USD_HR["nat_gateway"],
                "storage_s3_ebs": 0.045,
            }
        return {
            "eks_control_plane": AWS_PRICING_USD_HR["eks_control_plane"],
            "system_nodes": 2 * AWS_PRICING_USD_HR["t3.large"],
            "workload_nodes": 1 * AWS_PRICING_USD_HR["m6i.large_spot"],
            "gpu_nodes": gpu_replicas * gpu_rate,
            "rds_mlflow": AWS_PRICING_USD_HR["db.t4g.micro"],
            "nat_gateways": 1 * AWS_PRICING_USD_HR["nat_gateway"],
            "storage_s3_ebs": 0.020,
        }

    def evaluate(
        self,
        gpu_replicas: int = 1,
        gpu_utilization: float = 0.42,
        gpu_spot: bool = False,
    ) -> dict[str, Any]:
        breakdown = self._infra_breakdown(gpu_replicas=gpu_replicas, gpu_spot=gpu_spot)
        raw_hourly = sum(breakdown.values())
        hourly = round(raw_hourly * self._budget_override_multiplier, 4)
        monthly_forecast = round(hourly * HOURS_PER_MONTH, 2)
        budget_util = round(monthly_forecast / max(1.0, self.monthly_budget_usd), 4)
        gpu_idle = round(max(0.0, 1.0 - gpu_utilization), 4) if gpu_replicas > 0 else 0.0

        recommendations: list[Recommendation] = []

        # 1. Idle GPU waste detection
        if gpu_replicas > 0 and gpu_utilization < 0.15:
            gpu_monthly = round(breakdown["gpu_nodes"] * HOURS_PER_MONTH, 2)
            recommendations.append(
                Recommendation(
                    id="finops-gpu-scale-to-zero",
                    category="gpu_rightsizing",
                    severity="warning",
                    title="Scale idle GPU node group to zero",
                    detail=(
                        f"g5.xlarge pool has {gpu_replicas} active replica(s) at "
                        f"{gpu_utilization * 100:.1f}% utilization. Enable KEDA/Karpenter scale-to-zero."
                    ),
                    estimated_monthly_savings_usd=gpu_monthly,
                )
            )

        # 2. Spot GPU savings
        if gpu_replicas > 0 and not gpu_spot:
            diff_hr = AWS_PRICING_USD_HR["g5.xlarge"] - AWS_PRICING_USD_HR["g5.xlarge_spot"]
            spot_savings = round(gpu_replicas * diff_hr * HOURS_PER_MONTH, 2)
            recommendations.append(
                Recommendation(
                    id="finops-gpu-spot-instances",
                    category="spot_adoption",
                    severity="info",
                    title="Adopt Spot capacity for non-critical GPU inference",
                    detail=(
                        "Switching g5.xlarge inference replicas to Spot with AWQ fallback "
                        "cuts GPU hourly cost by ~60%."
                    ),
                    estimated_monthly_savings_usd=spot_savings,
                )
            )

        # 3. Quantization / model tiering
        if gpu_replicas > 0 and gpu_utilization > 0.70:
            recommendations.append(
                Recommendation(
                    id="finops-awq-quantization",
                    category="quantization",
                    severity="info",
                    title="Enable AWQ-INT4 quantization & prompt caching",
                    detail=(
                        "High GPU load detected; INT4 quantization reduces VRAM footprint by ~70% "
                        "and doubles concurrent KV-cache throughput per g5.xlarge."
                    ),
                    estimated_monthly_savings_usd=round(breakdown["gpu_nodes"] * HOURS_PER_MONTH * 0.35, 2),
                )
            )

        # 4. Budget guardrail breach
        budget_status = "ok"
        if budget_util >= 1.0:
            budget_status = "critical"
            recommendations.append(
                Recommendation(
                    id="finops-budget-exceeded",
                    category="budget_guardrail",
                    severity="critical",
                    title="Monthly budget exceeded",
                    detail=(
                        f"Projected spend (${monthly_forecast:.2f}/mo) exceeds budget "
                        f"(${self.monthly_budget_usd:.2f}/mo, {budget_util * 100:.1f}%). "
                        "Triggering AWS Budget alert and recommending immediate GPU scale-down."
                    ),
                    estimated_monthly_savings_usd=round(
                        max(0.0, monthly_forecast - self.monthly_budget_usd), 2
                    ),
                )
            )
        elif budget_util >= 0.80:
            budget_status = "warning"
            recommendations.append(
                Recommendation(
                    id="finops-budget-warning",
                    category="budget_guardrail",
                    severity="warning",
                    title="Approaching monthly budget threshold (80%+)",
                    detail=(
                        f"Projected spend (${monthly_forecast:.2f}/mo) reached "
                        f"{budget_util * 100:.1f}% of ${self.monthly_budget_usd:.2f}/mo budget."
                    ),
                    estimated_monthly_savings_usd=round(breakdown["gpu_nodes"] * HOURS_PER_MONTH * 0.5, 2),
                )
            )

        total_savings = round(
            sum(r.estimated_monthly_savings_usd for r in recommendations if r.category != "budget_guardrail"),
            2,
        )

        # Update Prometheus metrics
        HOURLY_COST.labels(environment=self.environment).set(hourly)
        MONTHLY_FORECAST.labels(environment=self.environment).set(monthly_forecast)
        BUDGET_UTIL.labels(environment=self.environment).set(budget_util)
        GPU_IDLE_RATIO.labels(environment=self.environment).set(gpu_idle)
        POTENTIAL_SAVINGS.labels(environment=self.environment).set(total_savings)

        snapshot = {
            "environment": self.environment,
            "evaluated_at": time.time(),
            "hourly_cost_usd": hourly,
            "monthly_forecast_usd": monthly_forecast,
            "monthly_budget_usd": self.monthly_budget_usd,
            "budget_utilization_ratio": budget_util,
            "budget_status": budget_status,
            "gpu_replicas": gpu_replicas,
            "gpu_utilization_ratio": gpu_utilization,
            "gpu_idle_ratio": gpu_idle,
            "potential_monthly_savings_usd": total_savings,
            "hourly_breakdown_usd": {k: round(v, 4) for k, v in breakdown.items()},
            "token_spend_usd": {
                "total": round(sum(self.team_token_spend.values()), 8),
                "by_team": dict(self.team_token_spend),
                "by_model": dict(self.model_token_spend),
                "total_requests": self.total_requests,
                "total_tokens": self.total_tokens,
            },
            "recommendations": [asdict(r) for r in recommendations],
        }
        self.last_snapshot = snapshot
        return snapshot
