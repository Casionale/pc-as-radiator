"""Thermal safety guard with hysteresis and latching emergency shutdown."""

from __future__ import annotations

from dataclasses import dataclass

from ..config import Config
from .state import HardwareSnapshot


@dataclass
class SafetyDecision:
    emergency: bool
    reason: str
    fan_override_percent: float | None


class SafetyGuard:
    """Latches on a hard limit breach and only clears when temps recover."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.latched = False
        self.reason = ""

    def evaluate(self, hw: HardwareSnapshot) -> SafetyDecision:
        cpu = hw.cpu_temp_c
        gpu = hw.gpu_temp_c

        if not self.latched:
            if cpu is not None and cpu >= self.config.hard_limit_cpu_c:
                self.latched = True
                self.reason = f"CPU {cpu:.1f}°C ≥ {self.config.hard_limit_cpu_c:.0f}°C"
            elif gpu is not None and gpu >= self.config.hard_limit_gpu_c:
                self.latched = True
                self.reason = f"GPU {gpu:.1f}°C ≥ {self.config.hard_limit_gpu_c:.0f}°C"
        else:
            clear_cpu = cpu is None or cpu <= self.config.hard_limit_cpu_c - 6.0
            clear_gpu = gpu is None or gpu <= self.config.hard_limit_gpu_c - 6.0
            if clear_cpu and clear_gpu:
                self.latched = False
                self.reason = ""

        return SafetyDecision(
            emergency=self.latched,
            reason=self.reason,
            fan_override_percent=100.0 if self.latched else None,
        )

    def manual_reset(self) -> None:
        self.latched = False
        self.reason = ""
