"""NVIDIA GPU & vLLM KV-cache telemetry tracker with Prometheus metrics and chaos modes.

Models the EKS GPU node group (`g5.xlarge` with NVIDIA A10G 24 GiB VRAM) defined
in `infra/terraform/envs/prod.tfvars`. Supports live telemetry updates, scale-to-zero
tracking, and controlled fault injection (KV-cache saturation, OOM pressure, idle
waste, thermal throttling) for chaos tests and live demonstrations.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

from prometheus_client import Gauge

GPU_UTIL = Gauge(
    "sentinel_gpu_utilization_ratio",
    "Current GPU SM utilization ratio (0..1).",
    ["gpu_id", "instance_type"],
)
GPU_MEM_USED = Gauge(
    "sentinel_gpu_memory_used_bytes",
    "GPU VRAM currently allocated in bytes.",
    ["gpu_id", "instance_type"],
)
GPU_MEM_TOTAL = Gauge(
    "sentinel_gpu_memory_total_bytes",
    "Total GPU VRAM capacity in bytes.",
    ["gpu_id", "instance_type"],
)
GPU_TEMP = Gauge(
    "sentinel_gpu_temperature_celsius",
    "GPU core temperature in Celsius.",
    ["gpu_id", "instance_type"],
)
GPU_POWER = Gauge(
    "sentinel_gpu_power_watts",
    "GPU instantaneous power draw in Watts.",
    ["gpu_id", "instance_type"],
)
KV_CACHE_USAGE = Gauge(
    "sentinel_llm_kv_cache_usage_ratio",
    "vLLM paged-attention KV-cache utilization ratio (0..1).",
    ["model"],
)
GPU_REPLICAS = Gauge(
    "sentinel_gpu_replicas",
    "Number of active GPU inference replicas (0 = scaled to zero).",
    ["pool"],
)

GIB = 1024 * 1024 * 1024


@dataclass
class GPUState:
    gpu_id: str = "gpu-0"
    device_name: str = "NVIDIA A10G"
    instance_type: str = "g5.xlarge"
    replicas: int = 1
    utilization_ratio: float = 0.42
    memory_used_gib: float = 15.2
    memory_total_gib: float = 24.0
    kv_cache_usage_ratio: float = 0.34
    temperature_c: float = 61.0
    power_watts: float = 148.0
    active_requests: int = 2
    queued_requests: int = 0
    fault_mode: str = "none"  # none | kv_cache_saturated | oom_pressure | idle | thermal_throttle
    updated_at: float = 0.0


class GPUTelemetry:
    """Tracks GPU & vLLM runtime telemetry and exports Prometheus gauges."""

    def __init__(self, primary_model: str = "Qwen/Qwen2.5-7B-Instruct") -> None:
        self.primary_model = primary_model
        self._lock = threading.RLock()
        self.state = GPUState(updated_at=time.time())
        self._publish()

    def _publish(self) -> None:
        s = self.state
        s.updated_at = time.time()
        GPU_UTIL.labels(gpu_id=s.gpu_id, instance_type=s.instance_type).set(s.utilization_ratio)
        GPU_MEM_USED.labels(gpu_id=s.gpu_id, instance_type=s.instance_type).set(s.memory_used_gib * GIB)
        GPU_MEM_TOTAL.labels(gpu_id=s.gpu_id, instance_type=s.instance_type).set(s.memory_total_gib * GIB)
        GPU_TEMP.labels(gpu_id=s.gpu_id, instance_type=s.instance_type).set(s.temperature_c)
        GPU_POWER.labels(gpu_id=s.gpu_id, instance_type=s.instance_type).set(s.power_watts)
        KV_CACHE_USAGE.labels(model=self.primary_model).set(s.kv_cache_usage_ratio)
        GPU_REPLICAS.labels(pool="gpu").set(s.replicas)

    def record_inference(self, prompt_tokens: int, completion_tokens: int) -> None:
        """Update GPU utilization & KV-cache usage after an inference request."""
        with self._lock:
            if self.state.fault_mode == "none" and self.state.replicas > 0:
                load_delta = min(0.25, (prompt_tokens + completion_tokens) / 4000.0)
                self.state.utilization_ratio = round(min(0.92, 0.38 + load_delta), 3)
                self.state.kv_cache_usage_ratio = round(min(0.82, 0.28 + load_delta * 1.2), 3)
                self.state.memory_used_gib = round(
                    min(22.5, 14.8 + self.state.kv_cache_usage_ratio * 5.0), 2
                )
                self.state.temperature_c = round(56.0 + self.state.utilization_ratio * 22.0, 1)
                self.state.power_watts = round(85.0 + self.state.utilization_ratio * 190.0, 1)
            self._publish()

    def inject_fault(self, mode: str) -> dict[str, Any]:
        """Inject a controlled GPU/vLLM condition for chaos testing."""
        valid = {"none", "kv_cache_saturated", "oom_pressure", "idle", "thermal_throttle"}
        if mode not in valid:
            raise ValueError(f"Unknown GPU fault mode '{mode}'; expected one of {sorted(valid)}")
        self.state.fault_mode = mode
        if mode == "kv_cache_saturated":
            self.state.replicas = max(1, self.state.replicas)
            self.state.utilization_ratio = 0.96
            self.state.kv_cache_usage_ratio = 0.94
            self.state.memory_used_gib = 22.8
            self.state.queued_requests = 14
            self.state.temperature_c = 79.0
            self.state.power_watts = 278.0
        elif mode == "oom_pressure":
            self.state.replicas = max(1, self.state.replicas)
            self.state.utilization_ratio = 0.98
            self.state.kv_cache_usage_ratio = 0.97
            self.state.memory_used_gib = 23.6
            self.state.queued_requests = 22
            self.state.temperature_c = 82.0
            self.state.power_watts = 290.0
        elif mode == "idle":
            self.state.replicas = max(1, self.state.replicas)
            self.state.utilization_ratio = 0.04
            self.state.kv_cache_usage_ratio = 0.02
            self.state.memory_used_gib = 14.5
            self.state.active_requests = 0
            self.state.queued_requests = 0
            self.state.temperature_c = 38.0
            self.state.power_watts = 52.0
        elif mode == "thermal_throttle":
            self.state.replicas = max(1, self.state.replicas)
            self.state.utilization_ratio = 0.72
            self.state.kv_cache_usage_ratio = 0.65
            self.state.temperature_c = 88.0
            self.state.power_watts = 295.0
        else:
            self.recover()
            return self.snapshot()
        self._publish()
        return self.snapshot()

    def scale(self, replicas: int) -> dict[str, Any]:
        """Scale GPU replicas (0 = FinOps scale-to-zero)."""
        self.state.replicas = max(0, min(replicas, 4))
        if self.state.replicas == 0:
            self.state.utilization_ratio = 0.0
            self.state.kv_cache_usage_ratio = 0.0
            self.state.memory_used_gib = 0.0
            self.state.active_requests = 0
            self.state.queued_requests = 0
            self.state.power_watts = 0.0
            self.state.temperature_c = 25.0
            self.state.fault_mode = "none"
        else:
            self.recover()
            self.state.replicas = max(1, min(replicas, 4))
        self._publish()
        return self.snapshot()

    def recover(self) -> dict[str, Any]:
        """Restore healthy GPU operating parameters."""
        self.state.fault_mode = "none"
        self.state.replicas = max(1, self.state.replicas)
        self.state.utilization_ratio = 0.42
        self.state.kv_cache_usage_ratio = 0.34
        self.state.memory_used_gib = 15.2
        self.state.active_requests = 2
        self.state.queued_requests = 0
        self.state.temperature_c = 61.0
        self.state.power_watts = 148.0
        self._publish()
        return self.snapshot()

    def is_saturated(self) -> bool:
        return (
            self.state.kv_cache_usage_ratio >= 0.85
            or self.state.memory_used_gib / self.state.memory_total_gib >= 0.92
            or self.state.fault_mode in {"kv_cache_saturated", "oom_pressure"}
        )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = asdict(self.state)
            data["memory_utilization_ratio"] = round(
                self.state.memory_used_gib / max(1.0, self.state.memory_total_gib), 4
            )
            data["saturated"] = self.is_saturated()
            return data
