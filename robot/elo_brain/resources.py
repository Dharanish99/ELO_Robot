from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ResourceDecision:
    level: str
    actions: tuple[str, ...]
    memory_bytes: int | None
    cpu_percent: float | None


class ResourceGovernor:
    """Produces ordered degradation requests; never sheds brain, voice, face or safety."""

    def __init__(self, warning_bytes: int = 560 * 1024 * 1024,
                 high_bytes: int = 620 * 1024 * 1024,
                 critical_bytes: int = 690 * 1024 * 1024,
                 emergency_bytes: int = 740 * 1024 * 1024,
                 cpu_warning_percent: float = 90.0) -> None:
        if not 0 < warning_bytes < high_bytes < critical_bytes < emergency_bytes:
            raise ValueError("memory thresholds must be strictly increasing and positive")
        self.warning_bytes = warning_bytes
        self.high_bytes = high_bytes
        self.critical_bytes = critical_bytes
        self.emergency_bytes = emergency_bytes
        self.cpu_warning_percent = cpu_warning_percent
        self.last_decision = ResourceDecision("normal", (), None, None)

    def evaluate(self, memory_bytes: int | None, cpu_percent: float | None = None) -> ResourceDecision:
        if memory_bytes is not None and memory_bytes < 0:
            raise ValueError("memory_bytes must not be negative")
        if cpu_percent is not None and not 0.0 <= cpu_percent <= 1000.0:
            raise ValueError("cpu_percent is outside the accepted range")
        level = "normal"
        actions: list[str] = []
        if memory_bytes is not None:
            if memory_bytes >= self.warning_bytes:
                level = "warning"
                actions.append("drop_app_preview")
            if memory_bytes >= self.high_bytes:
                level = "high"
                actions.append("reduce_vision_workload")
            if memory_bytes >= self.critical_bytes:
                level = "critical"
                actions.append("fovea_only")
            if memory_bytes >= self.emergency_bytes:
                level = "emergency"
                actions.append("suspend_vision")
        if cpu_percent is not None and cpu_percent >= self.cpu_warning_percent:
            if level == "normal":
                level = "cpu_pressure"
            actions.append("reduce_vision_workload")
        decision = ResourceDecision(level, tuple(dict.fromkeys(actions)), memory_bytes, cpu_percent)
        self.last_decision = decision
        return decision
