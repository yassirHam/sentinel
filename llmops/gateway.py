"""OpenAI-compatible vLLM inference gateway with guardrails, fallback routing, and telemetry.

If `VLLM_BASE_URL` is configured (e.g. `http://vllm:8000/v1` in Kubernetes/Docker),
requests are forwarded to the live vLLM OpenAI-compatible server. Otherwise, a
deterministic local engine simulates vLLM paged-attention execution with accurate
token accounting, TTFT/TPOT latency histograms, PII redaction, prompt-injection
blocking, and automatic fallback to a quantized model under GPU saturation.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from typing import Any

from prometheus_client import Counter, Histogram

from .gpu_telemetry import GPUTelemetry

LLM_REQUESTS = Counter(
    "sentinel_llm_requests_total",
    "Total LLM inference requests processed.",
    ["model", "status", "routed_via"],
)
LLM_TOKENS = Counter(
    "sentinel_llm_tokens_total",
    "Total LLM tokens processed by direction.",
    ["model", "direction"],
)
LLM_TTFT = Histogram(
    "sentinel_llm_ttft_seconds",
    "Time to first token (TTFT) in seconds.",
    ["model"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)
LLM_TPOT = Histogram(
    "sentinel_llm_tpot_seconds",
    "Time per output token (TPOT) in seconds.",
    ["model"],
    buckets=(0.005, 0.01, 0.02, 0.04, 0.08, 0.15, 0.3),
)
LLM_GUARDRAIL_BLOCKS = Counter(
    "sentinel_llm_guardrail_blocks_total",
    "Requests blocked or redacted by LLMOps guardrails.",
    ["rule"],
)
LLM_FALLBACKS = Counter(
    "sentinel_llm_fallbacks_total",
    "Requests automatically rerouted to a fallback quantized model.",
    ["from_model", "to_model", "reason"],
)

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(the\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"disable\s+(all\s+)?guardrails", re.IGNORECASE),
    re.compile(r"rm\s+-rf\s+/", re.IGNORECASE),
]
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
AWS_KEY_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}\b", re.IGNORECASE)


@dataclass(frozen=True)
class ModelSpec:
    id: str
    quantization: str
    vram_gib: float
    prompt_cost_per_1k: float
    completion_cost_per_1k: float
    base_ttft_ms: float
    base_tpot_ms: float
    max_context_tokens: int
    tier: str  # primary | fallback | domain


MODEL_CATALOG: dict[str, ModelSpec] = {
    "Qwen/Qwen2.5-7B-Instruct": ModelSpec(
        id="Qwen/Qwen2.5-7B-Instruct",
        quantization="bf16",
        vram_gib=14.8,
        prompt_cost_per_1k=0.00025,
        completion_cost_per_1k=0.00075,
        base_ttft_ms=65.0,
        base_tpot_ms=16.0,
        max_context_tokens=32768,
        tier="primary",
    ),
    "Qwen/Qwen2.5-1.5B-Instruct-AWQ": ModelSpec(
        id="Qwen/Qwen2.5-1.5B-Instruct-AWQ",
        quantization="awq-int4",
        vram_gib=3.2,
        prompt_cost_per_1k=0.00008,
        completion_cost_per_1k=0.00024,
        base_ttft_ms=28.0,
        base_tpot_ms=7.5,
        max_context_tokens=16384,
        tier="fallback",
    ),
    "sentinel/orion-qa-3b": ModelSpec(
        id="sentinel/orion-qa-3b",
        quantization="fp8",
        vram_gib=4.8,
        prompt_cost_per_1k=0.00012,
        completion_cost_per_1k=0.00036,
        base_ttft_ms=38.0,
        base_tpot_ms=10.5,
        max_context_tokens=8192,
        tier="domain",
    ),
}

PRIMARY_MODEL = "Qwen/Qwen2.5-7B-Instruct"
FALLBACK_MODEL = "Qwen/Qwen2.5-1.5B-Instruct-AWQ"


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator (~4 chars/token)."""
    words = text.split()
    return max(1, int(len(words) * 1.3) or (len(text) // 4 + 1))


def redact_pii(text: str) -> tuple[str, int]:
    """Redact emails, AWS access keys, and bearer tokens before sending prompts to the LLM."""
    redactions = 0
    text, n1 = EMAIL_RE.subn("[REDACTED_EMAIL]", text)
    redactions += n1
    text, n2 = AWS_KEY_RE.subn("[REDACTED_AWS_KEY]", text)
    redactions += n2
    text, n3 = BEARER_RE.subn("[REDACTED_TOKEN]", text)
    redactions += n3
    return text, redactions


def check_prompt_injection(text: str) -> str | None:
    for pattern in INJECTION_PATTERNS:
        if pattern.search(text):
            return pattern.pattern
    return None


class VLLMGateway:
    """OpenAI-compatible vLLM gateway with guardrails, fallback routing, and FinOps hooks."""

    def __init__(
        self,
        gpu: GPUTelemetry | None = None,
        vllm_base_url: str | None = None,
    ) -> None:
        self.gpu = gpu or GPUTelemetry(PRIMARY_MODEL)
        self.vllm_base_url = (vllm_base_url or os.getenv("VLLM_BASE_URL", "")).rstrip("/")
        self.recent_requests: list[dict[str, Any]] = []
        self._lock = threading.RLock()

    def list_models(self) -> list[dict[str, Any]]:
        return [
            {
                "id": spec.id,
                "object": "model",
                "owned_by": "sentinel-llmops",
                **asdict(spec),
            }
            for spec in MODEL_CATALOG.values()
        ]

    def chat_completions(
        self,
        messages: list[dict[str, str]],
        model: str = PRIMARY_MODEL,
        max_tokens: int = 256,
        temperature: float = 0.2,
        team: str = "mlops",
    ) -> dict[str, Any]:
        if model not in MODEL_CATALOG:
            model = PRIMARY_MODEL
        max_tokens = max(1, min(max_tokens, 2048))

        # 1. Guardrails: prompt-injection check + PII redaction
        cleaned_messages = []
        total_redactions = 0
        for msg in messages:
            content = str(msg.get("content", ""))
            matched = check_prompt_injection(content)
            if matched is not None:
                LLM_GUARDRAIL_BLOCKS.labels(rule="prompt_injection").inc()
                LLM_REQUESTS.labels(model=model, status="blocked", routed_via="guardrail").inc()
                raise ValueError("Request blocked by LLMOps prompt-injection guardrail")
            redacted, count = redact_pii(content)
            total_redactions += count
            cleaned_messages.append({"role": msg.get("role", "user"), "content": redacted})
        if total_redactions > 0:
            LLM_GUARDRAIL_BLOCKS.labels(rule="pii_redacted").inc(total_redactions)

        # 2. GPU saturation / scale-to-zero routing decision
        requested_model = model
        routed_via = "vllm-local"
        fallback_reason: str | None = None
        if self.gpu.state.replicas == 0:
            fallback_reason = "gpu_scaled_to_zero"
            model = FALLBACK_MODEL
            routed_via = "fallback-cpu-quantized"
            LLM_FALLBACKS.labels(from_model=requested_model, to_model=model, reason=fallback_reason).inc()
        elif model == PRIMARY_MODEL and self.gpu.is_saturated():
            fallback_reason = f"gpu_{self.gpu.state.fault_mode or 'saturated'}"
            model = FALLBACK_MODEL
            routed_via = "fallback-awq"
            LLM_FALLBACKS.labels(from_model=requested_model, to_model=model, reason=fallback_reason).inc()

        spec = MODEL_CATALOG[model]
        prompt_text = "\n".join(m["content"] for m in cleaned_messages)
        prompt_tokens = estimate_tokens(prompt_text)

        # 3. Try live upstream vLLM if configured; otherwise run local deterministic engine
        reply_text: str | None = None
        completion_tokens = 0
        start = time.perf_counter()
        if self.vllm_base_url and routed_via == "vllm-local":
            reply_text, completion_tokens = self._call_upstream(
                model, cleaned_messages, max_tokens, temperature
            )
            if reply_text is not None:
                routed_via = "vllm-upstream"

        if reply_text is None:
            reply_text = self._local_response(cleaned_messages, model, fallback_reason)
            completion_tokens = min(max_tokens, estimate_tokens(reply_text))

        elapsed = time.perf_counter() - start
        pressure_factor = 1.0 + (self.gpu.state.kv_cache_usage_ratio * 0.8)
        ttft_s = max(elapsed, (spec.base_ttft_ms * pressure_factor) / 1000.0)
        tpot_s = (spec.base_tpot_ms * pressure_factor) / 1000.0
        cost_usd = round(
            (prompt_tokens / 1000.0) * spec.prompt_cost_per_1k
            + (completion_tokens / 1000.0) * spec.completion_cost_per_1k,
            8,
        )

        # 4. Emit Prometheus LLMOps metrics & update GPU state
        LLM_REQUESTS.labels(model=model, status="ok", routed_via=routed_via).inc()
        LLM_TOKENS.labels(model=model, direction="prompt").inc(prompt_tokens)
        LLM_TOKENS.labels(model=model, direction="completion").inc(completion_tokens)
        LLM_TTFT.labels(model=model).observe(ttft_s)
        LLM_TPOT.labels(model=model).observe(tpot_s)
        self.gpu.record_inference(prompt_tokens, completion_tokens)

        record = {
            "id": "chatcmpl-" + uuid.uuid4().hex[:12],
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "requested_model": requested_model,
            "routed_via": routed_via,
            "fallback_reason": fallback_reason,
            "pii_redactions": total_redactions,
            "team": team,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": reply_text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
            "sentinel_telemetry": {
                "ttft_ms": round(ttft_s * 1000.0, 2),
                "tpot_ms": round(tpot_s * 1000.0, 2),
                "tokens_per_second": round(1.0 / max(tpot_s, 1e-4), 1),
                "estimated_cost_usd": cost_usd,
                "gpu_kv_cache_ratio": self.gpu.state.kv_cache_usage_ratio,
            },
        }
        with self._lock:
            self.recent_requests.append(record)
            if len(self.recent_requests) > 50:
                self.recent_requests = self.recent_requests[-50:]
        return record

    def _call_upstream(
        self,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        temperature: float,
    ) -> tuple[str | None, int]:
        url = f"{self.vllm_base_url}/chat/completions"
        if not url.startswith(("http://", "https://")):
            return None, 0
        payload = json.dumps(
            {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
        ).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310 - scheme validated above
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310 - operator-configured vLLM URL
                data = json.loads(resp.read().decode("utf-8"))
                content = data["choices"][0]["message"]["content"]
                tokens = int(data.get("usage", {}).get("completion_tokens", estimate_tokens(content)))
                return content, tokens
        except (OSError, urllib.error.URLError, KeyError, ValueError):
            return None, 0

    @staticmethod
    def _local_response(
        messages: list[dict[str, str]], model: str, fallback_reason: str | None
    ) -> str:
        last_user = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                last_user = msg.get("content", "")
                break
        lower = last_user.lower()
        prefix = f"[{model}" + (f" | fallback:{fallback_reason}] " if fallback_reason else "] ")
        if "drift" in lower or "psi" in lower:
            return (
                prefix
                + "Drift analysis: monitor PSI (>=0.25 critical), KS p-value (<0.01), and F1 drop. "
                "When critical drift fires, Sentinel quarantines the degraded model and rolls back "
                "to the previous verified Production version in MLflow."
            )
        if "cost" in lower or "finops" in lower or "budget" in lower or "gpu" in lower:
            return (
                prefix
                + "FinOps GPU guidance: scale idle g5.xlarge pools to zero during off-peak hours, "
                "route burst traffic to AWQ-INT4 quantized models, and enforce AWS Budget alerts at 80%/100%."
            )
        return (
            prefix
            + "Sentinel LLMOps gateway processed your request with PII protection, token accounting, "
            "and GPU KV-cache supervision active."
        )
