"""Statistical data, prediction, and concept drift detection with Prometheus metrics.

Implements dependency-free (stdlib) statistical detectors so they can run inside
the hardened Sentinel runtime image without adding heavyweight ML wheels:
  * Population Stability Index (PSI) for continuous feature distributions
  * Two-sample Kolmogorov-Smirnov (KS) statistic + asymptotic p-value
  * Jensen-Shannon Divergence (JSD) for discrete/prediction class distributions
  * Concept / performance drift (F1 & Brier score degradation vs baseline)
"""

from __future__ import annotations

import math
import statistics
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from prometheus_client import Counter, Gauge

DRIFT_PSI = Gauge(
    "sentinel_ml_drift_psi",
    "Population Stability Index per monitored feature.",
    ["model", "feature"],
)
DRIFT_KS = Gauge(
    "sentinel_ml_drift_ks_stat",
    "Two-sample Kolmogorov-Smirnov statistic per monitored feature.",
    ["model", "feature"],
)
DRIFT_JSD = Gauge(
    "sentinel_ml_drift_jsd",
    "Jensen-Shannon divergence of prediction class distribution.",
    ["model"],
)
DRIFT_DETECTED = Gauge(
    "sentinel_ml_drift_detected",
    "1 when warning/critical drift is active for the model, 0 otherwise.",
    ["model"],
)
MODEL_F1 = Gauge(
    "sentinel_ml_model_f1",
    "Latest evaluated F1 score for the active model.",
    ["model"],
)
MODEL_BRIER = Gauge(
    "sentinel_ml_model_brier_score",
    "Latest evaluated Brier score (lower is better) for the active model.",
    ["model"],
)
RETRAIN_TRIGGERS = Counter(
    "sentinel_ml_retrain_triggers_total",
    "Total automated retrain or rollback triggers emitted on drift.",
    ["model", "action"],
)


def compute_psi(
    reference: list[float],
    current: list[float],
    bins: int = 10,
    eps: float = 1e-4,
) -> float:
    """Compute Population Stability Index using reference quantile bins."""
    if len(reference) < 2 or len(current) < 2:
        return 0.0
    ref_sorted = sorted(reference)
    if math.isclose(ref_sorted[0], ref_sorted[-1]):
        return 0.0

    # Build interior quantile cut-points from the reference distribution
    n_bins = min(bins, max(2, len(reference) // 5))
    edges: list[float] = []
    for k in range(1, n_bins):
        pos = int(k * len(ref_sorted) / n_bins)
        edges.append(ref_sorted[min(pos, len(ref_sorted) - 1)])

    def histogram(values: list[float]) -> list[float]:
        counts = [0] * (len(edges) + 1)
        for val in values:
            idx = 0
            while idx < len(edges) and val > edges[idx]:
                idx += 1
            counts[idx] += 1
        total = len(values)
        probs = [max(c / total, eps) for c in counts]
        norm = sum(probs)
        return [p / norm for p in probs]

    ref_p = histogram(reference)
    cur_p = histogram(current)
    psi = sum((c - r) * math.log(c / r) for r, c in zip(ref_p, cur_p, strict=True))
    return round(max(0.0, psi), 6)


def compute_ks(reference: list[float], current: list[float]) -> tuple[float, float]:
    """Compute two-sample KS statistic D and asymptotic two-sided p-value."""
    n1, n2 = len(reference), len(current)
    if n1 == 0 or n2 == 0:
        return 0.0, 1.0
    s1 = sorted(reference)
    s2 = sorted(current)
    i = j = 0
    max_d = 0.0
    while i < n1 or j < n2:
        if i < n1 and (j == n2 or s1[i] < s2[j]):
            val = s1[i]
        elif j < n2 and (i == n1 or s2[j] < s1[i]):
            val = s2[j]
        else:
            val = s1[i]
        while i < n1 and s1[i] == val:
            i += 1
        while j < n2 and s2[j] == val:
            j += 1
        d = abs(i / n1 - j / n2)
        if d > max_d:
            max_d = d
    # Asymptotic Kolmogorov distribution survival approximation
    en = math.sqrt((n1 * n2) / (n1 + n2))
    lam = (en + 0.12 + 0.11 / en) * max_d
    if lam <= 0.0:
        p_val = 1.0
    else:
        p_sum = 0.0
        for k in range(1, 101):
            term = ((-1) ** (k - 1)) * math.exp(-2.0 * (k * k) * (lam * lam))
            p_sum += term
            if abs(term) < 1e-10:
                break
        p_val = min(1.0, max(0.0, 2.0 * p_sum))
    return round(max_d, 6), round(p_val, 6)


def compute_jsd(
    ref_counts: dict[str, int],
    cur_counts: dict[str, int],
    eps: float = 1e-9,
) -> float:
    """Compute base-2 Jensen-Shannon divergence in [0, 1]."""
    keys = sorted(set(ref_counts) | set(cur_counts))
    if not keys:
        return 0.0
    ref_tot = sum(ref_counts.values()) or 1
    cur_tot = sum(cur_counts.values()) or 1
    p = [max(ref_counts.get(k, 0) / ref_tot, eps) for k in keys]
    q = [max(cur_counts.get(k, 0) / cur_tot, eps) for k in keys]
    # Renormalize after epsilon floor
    sp, sq = sum(p), sum(q)
    p = [x / sp for x in p]
    q = [x / sq for x in q]
    m = [0.5 * (a + b) for a, b in zip(p, q, strict=True)]

    def kl(a: list[float], b: list[float]) -> float:
        return sum(x * math.log2(x / y) for x, y in zip(a, b, strict=True) if x > 0)

    jsd = 0.5 * kl(p, m) + 0.5 * kl(q, m)
    return round(min(1.0, max(0.0, jsd)), 6)


@dataclass
class FeatureDriftResult:
    feature: str
    psi: float
    ks_stat: float
    ks_p_value: float
    ref_mean: float
    cur_mean: float
    status: str  # ok | warning | critical


@dataclass
class DriftReport:
    model: str
    evaluated_at: float
    status: str  # ok | warning | critical
    max_psi: float
    prediction_jsd: float
    baseline_f1: float
    current_f1: float
    f1_drop: float
    recommended_action: str
    features: list[FeatureDriftResult] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "evaluated_at": self.evaluated_at,
            "status": self.status,
            "max_psi": self.max_psi,
            "prediction_jsd": self.prediction_jsd,
            "baseline_f1": self.baseline_f1,
            "current_f1": self.current_f1,
            "f1_drop": self.f1_drop,
            "recommended_action": self.recommended_action,
            "features": [asdict(f) for f in self.features],
            "reasons": self.reasons,
        }


class DriftDetector:
    """Monitors feature, prediction, and performance drift against a reference baseline."""

    def __init__(
        self,
        model_name: str = "orion-defect-detector",
        psi_warn: float = 0.10,
        psi_critical: float = 0.25,
        jsd_warn: float = 0.10,
        jsd_critical: float = 0.20,
        f1_drop_critical: float = 0.08,
    ) -> None:
        self.model_name = model_name
        self.psi_warn = psi_warn
        self.psi_critical = psi_critical
        self.jsd_warn = jsd_warn
        self.jsd_critical = jsd_critical
        self.f1_drop_critical = f1_drop_critical
        self.reference_features: dict[str, list[float]] = self._default_reference()
        self.reference_predictions: dict[str, int] = {"ok": 80, "scratch": 10, "spot": 10}
        self.baseline_f1: float = 0.957
        self.baseline_brier: float = 0.194
        self.last_report: DriftReport | None = None
        self.history: list[dict[str, Any]] = []
        self._lock = threading.RLock()
        # Initialize gauges cleanly
        MODEL_F1.labels(model=self.model_name).set(self.baseline_f1)
        MODEL_BRIER.labels(model=self.model_name).set(self.baseline_brier)
        DRIFT_DETECTED.labels(model=self.model_name).set(0)

    @staticmethod
    def _default_reference() -> dict[str, list[float]]:
        """Deterministic reference distribution matching ORION synthetic widget features."""
        n = 120
        return {
            "brightness_mean": [round(0.50 + 0.04 * math.sin(i * 0.37), 5) for i in range(n)],
            "contrast_std": [round(0.18 + 0.02 * math.cos(i * 0.29), 5) for i in range(n)],
            "edge_density": [round(0.12 + 0.015 * math.sin(i * 0.53 + 0.4), 5) for i in range(n)],
            "embedding_norm": [round(1.00 + 0.05 * math.cos(i * 0.41 + 0.2), 5) for i in range(n)],
        }

    def set_reference(
        self,
        features: dict[str, list[float]],
        predictions: dict[str, int] | None = None,
        baseline_f1: float | None = None,
        baseline_brier: float | None = None,
    ) -> None:
        with self._lock:
            self.reference_features = {k: list(v) for k, v in features.items()}
            if predictions is not None:
                self.reference_predictions = dict(predictions)
            if baseline_f1 is not None:
                self.baseline_f1 = baseline_f1
                MODEL_F1.labels(model=self.model_name).set(baseline_f1)
            if baseline_brier is not None:
                self.baseline_brier = baseline_brier
                MODEL_BRIER.labels(model=self.model_name).set(baseline_brier)

    def evaluate(
        self,
        current_features: dict[str, list[float]],
        current_predictions: dict[str, int] | None = None,
        current_f1: float | None = None,
        current_brier: float | None = None,
    ) -> DriftReport:
        with self._lock:
            return self._evaluate_locked(
                current_features, current_predictions, current_f1, current_brier
            )

    def _evaluate_locked(
        self,
        current_features: dict[str, list[float]],
        current_predictions: dict[str, int] | None = None,
        current_f1: float | None = None,
        current_brier: float | None = None,
    ) -> DriftReport:
        feature_results: list[FeatureDriftResult] = []
        reasons: list[str] = []
        severity_rank = {"ok": 0, "warning": 1, "critical": 2}
        overall = "ok"
        max_psi = 0.0

        for name, ref_vals in self.reference_features.items():
            cur_vals = current_features.get(name)
            if not cur_vals:
                continue
            psi = compute_psi(ref_vals, cur_vals)
            ks_stat, ks_p = compute_ks(ref_vals, cur_vals)
            max_psi = max(max_psi, psi)

            if psi >= self.psi_critical or (ks_stat >= 0.30 and ks_p < 0.01):
                f_status = "critical"
                reasons.append(f"feature '{name}' critical drift (PSI={psi:.3f}, KS={ks_stat:.3f})")
            elif psi >= self.psi_warn or (ks_stat >= 0.18 and ks_p < 0.05):
                f_status = "warning"
                reasons.append(f"feature '{name}' moderate drift (PSI={psi:.3f}, KS={ks_stat:.3f})")
            else:
                f_status = "ok"

            if severity_rank[f_status] > severity_rank[overall]:
                overall = f_status

            DRIFT_PSI.labels(model=self.model_name, feature=name).set(psi)
            DRIFT_KS.labels(model=self.model_name, feature=name).set(ks_stat)
            feature_results.append(
                FeatureDriftResult(
                    feature=name,
                    psi=psi,
                    ks_stat=ks_stat,
                    ks_p_value=ks_p,
                    ref_mean=round(statistics.fmean(ref_vals), 5),
                    cur_mean=round(statistics.fmean(cur_vals), 5),
                    status=f_status,
                )
            )

        jsd = 0.0
        if current_predictions is not None:
            jsd = compute_jsd(self.reference_predictions, current_predictions)
            DRIFT_JSD.labels(model=self.model_name).set(jsd)
            if jsd >= self.jsd_critical:
                overall = "critical"
                reasons.append(f"prediction distribution critical shift (JSD={jsd:.3f})")
            elif jsd >= self.jsd_warn and severity_rank["warning"] > severity_rank[overall]:
                overall = "warning"
                reasons.append(f"prediction distribution shift (JSD={jsd:.3f})")

        eval_f1 = self.baseline_f1 if current_f1 is None else current_f1
        f1_drop = round(self.baseline_f1 - eval_f1, 4)
        MODEL_F1.labels(model=self.model_name).set(eval_f1)
        if current_brier is not None:
            MODEL_BRIER.labels(model=self.model_name).set(current_brier)
        if f1_drop >= self.f1_drop_critical:
            overall = "critical"
            reasons.append(
                f"concept drift: F1 dropped {f1_drop:.3f} ({self.baseline_f1:.3f} -> {eval_f1:.3f})"
            )

        if overall == "critical":
            action = "rollback_and_retrain"
            RETRAIN_TRIGGERS.labels(model=self.model_name, action=action).inc()
        elif overall == "warning":
            action = "schedule_retrain"
            RETRAIN_TRIGGERS.labels(model=self.model_name, action=action).inc()
        else:
            action = "none"

        DRIFT_DETECTED.labels(model=self.model_name).set(0 if overall == "ok" else 1)

        report = DriftReport(
            model=self.model_name,
            evaluated_at=time.time(),
            status=overall,
            max_psi=round(max_psi, 6),
            prediction_jsd=jsd,
            baseline_f1=self.baseline_f1,
            current_f1=round(eval_f1, 4),
            f1_drop=f1_drop,
            recommended_action=action,
            features=feature_results,
            reasons=reasons,
        )
        self.last_report = report
        self.history.append(report.to_dict())
        if len(self.history) > 50:
            self.history = self.history[-50:]
        return report

    def simulate_batch(self, severity: str = "none") -> DriftReport:
        """Generate a deterministic sample batch (none | moderate | severe) for demos & chaos tests."""
        shift = {"none": 0.0, "moderate": 0.055, "severe": 0.16}.get(severity, 0.0)
        scale = {"none": 1.0, "moderate": 1.15, "severe": 1.45}.get(severity, 1.0)
        cur_features = {
            name: [round(v * scale + shift, 5) for v in vals]
            for name, vals in self.reference_features.items()
        }
        if severity == "severe":
            cur_preds = {"ok": 40, "scratch": 35, "spot": 25}
            cur_f1 = round(max(0.50, self.baseline_f1 - 0.14), 4)
            cur_brier = round(self.baseline_brier + 0.12, 4)
        elif severity == "moderate":
            cur_preds = {"ok": 66, "scratch": 19, "spot": 15}
            cur_f1 = round(self.baseline_f1 - 0.04, 4)
            cur_brier = round(self.baseline_brier + 0.04, 4)
        else:
            cur_preds = dict(self.reference_predictions)
            cur_f1 = self.baseline_f1
            cur_brier = self.baseline_brier
        return self.evaluate(cur_features, cur_preds, current_f1=cur_f1, current_brier=cur_brier)
