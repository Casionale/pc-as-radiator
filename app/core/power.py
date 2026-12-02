"""Power and energy accounting.

Thermodynamic note: essentially every watt drawn by the machine ends up as heat
in the room. "Efficiency" therefore means *maximising sustained power draw*
while staying inside safe thermal limits, not recovering more heat per joule.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..config import Config
from .state import HardwareSnapshot


@dataclass
class PowerEstimate:
    cpu_w: float
    gpu_w: float
    system_w: float
    total_w: float
    measured: bool


class PowerEstimator:
    """Combine LHM power sensors with a TDP-based fallback estimate."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.energy_wh = 0.0
        self._last_time = time.monotonic()
        self._last_watts = 0.0

    def estimate(self, hw: HardwareSnapshot, cpu_intensity: float,
                 gpu_intensity: float) -> PowerEstimate:
        cpu_measured = hw.cpu_power_w and hw.cpu_power_w > 0
        gpu_measured = hw.gpu_power_w and hw.gpu_power_w > 0

        if cpu_measured:
            cpu_w = float(hw.cpu_power_w)
        else:
            # Idle floor plus load-scaled TDP.
            cpu_w = self.config.cpu_tdp_w * (0.18 + 0.82 * _unit(cpu_intensity))

        if gpu_measured:
            gpu_w = float(hw.gpu_power_w)
        else:
            gpu_w = self.config.gpu_tdp_w * (0.05 + 0.95 * _unit(gpu_intensity)) \
                if gpu_intensity > 0 else 0.0

        total = cpu_w + gpu_w
        # Fans, memory, VRM andboard losses, roughly proportional to load.
        system_w = 6.0 + 0.06 * total
        total += system_w
        self._accumulate(total)
        return PowerEstimate(cpu_w, gpu_w, system_w, total,
                             measured=bool(cpu_measured or gpu_measured))

    def _accumulate(self, watts: float) -> None:
        now = time.monotonic()
        dt_h = max(0.0, now - self._last_time) / 3600.0
        self._last_time = now
        self._last_watts = watts
        self.energy_wh += watts * dt_h

    def reset_energy(self) -> None:
        self.energy_wh = 0.0
        self._last_time = time.monotonic()


def _unit(value: float) -> float:
    try:
        return max(0.0, min(1.0, float(value) / 100.0))
    except (TypeError, ValueError):
        return 0.0
