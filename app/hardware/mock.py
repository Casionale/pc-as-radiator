"""Deterministic simulated backend — lets the whole app run without real hardware."""

from __future__ import annotations

import math
import time
from typing import List

from ..config import Config
from ..core.state import HardwareSnapshot, SensorReading
from .base import HardwareBackend


class MockBackend(HardwareBackend):
    """A small thermal model: temperature rises with applied load and falls with fan speed."""

    name = "Симулятор"
    can_control_fans = True

    def __init__(self, config: Config) -> None:
        self.config = config
        self.cpu_load = 0.0
        self.gpu_load = 0.0
        self.fan_percent = config.fan_min_percent
        self.cpu_temp = 38.0
        self.gpu_temp = 36.0
        self._last = time.monotonic()

    def set_load(self, cpu_intensity: float, gpu_intensity: float) -> None:
        self.cpu_load = max(0.0, min(100.0, cpu_intensity))
        self.gpu_load = max(0.0, min(100.0, gpu_intensity))

    def read(self) -> HardwareSnapshot:
        now = time.monotonic()
        dt = min(2.0, max(0.0, now - self._last))
        self._last = now

        cooling = 0.5 + 1.8 * (self.fan_percent / 100.0)
        cpu_target = 34.0 + 0.58 * self.cpu_load + 12.0 / cooling
        gpu_target = 32.0 + 0.62 * self.gpu_load + 10.0 / cooling
        k = min(1.0, dt / 9.0)
        self.cpu_temp += (cpu_target - self.cpu_temp) * k
        self.gpu_temp += (gpu_target - self.gpu_temp) * k

        snap = HardwareSnapshot(backend_name=self.name, ok=True)
        snap.cpu_temp_c = round(self.cpu_temp, 1)
        snap.gpu_temp_c = round(self.gpu_temp, 1)
        snap.cpu_power_w = round(8 + 0.42 * self.cpu_load, 1)
        snap.gpu_power_w = round(5 + 0.75 * self.gpu_load, 1) if self.gpu_load > 0 else 0.0
        snap.cpu_load_percent = round(self.cpu_load, 1)
        snap.gpu_load_percent = round(self.gpu_load, 1)
        snap.fan_percent = round(self.fan_percent, 1)
        snap.fan_rpm = round(800 + 2600 * (self.fan_percent / 100.0))
        snap.readings = [
            SensorReading("CPU Package", snap.cpu_temp_c, "°C", "/mock/cpu/temperature/0"),
            SensorReading("GPU Core", snap.gpu_temp_c, "°C", "/mock/gpu/temperature/0"),
            SensorReading("CPU Package Power", snap.cpu_power_w, "Вт", "/mock/cpu/power/0"),
            SensorReading("Fan", snap.fan_rpm, "RPM", "/mock/fan/0"),
        ]
        return snap

    def discover_fans(self) -> List[str]:
        return ["/mock/fan/control/0"]

    def set_fan_speed(self, fan_id: str, percent: float) -> bool:
        self.fan_percent = max(0.0, min(100.0, percent))
        return True

    def reset_fan(self, fan_id: str) -> bool:
        self.fan_percent = self.config.fan_min_percent
        return True
