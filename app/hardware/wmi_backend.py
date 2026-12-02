"""Read-only fallback: ACPI thermal zones through PowerShell/WMI.

Most laptops expose only package-level ACPI sensors here (coarse, often 1 K
resolution) and no fan control. Used when LibreHardwareMonitor is not running.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any, List

from ..config import Config
from ..core.state import HardwareSnapshot, SensorReading
from .base import HardwareBackend

POWERSHELL = "powershell.exe" if sys.platform == "win32" else "powershell"


class WmiBackend(HardwareBackend):
    name = "WMI (только чтение)"
    can_control_fans = False

    def __init__(self, config: Config) -> None:
        self.config = config
        self._ok = False

    def read(self) -> HardwareSnapshot:
        snap = HardwareSnapshot(backend_name=self.name)
        temps = self._acpi_temperatures()
        if not temps:
            snap.error = "WMI не вернул датчики температуры"
            return snap
        snap.ok = True
        self._ok = True
        # ACPI zones are not labelled; assume the first is the hottest (CPU).
        snap.cpu_temp_c = temps[0][1]
        if len(temps) > 1:
            snap.gpu_temp_c = temps[1][1]
        for name, value in temps:
            snap.readings.append(SensorReading(name=name, value=value, unit="°C"))
        return snap

    def _acpi_temperatures(self) -> List[Any]:
        script = (
            "Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature "
            "-ErrorAction SilentlyContinue | Select-Object InstanceName,CurrentTemperature | "
            "ConvertTo-Json -Compress"
        )
        try:
            proc = subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            raw = proc.stdout.strip()
            if not raw:
                return []
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            out = []
            for item in data:
                kelvin_tenths = item.get("CurrentTemperature")
                if kelvin_tenths is None:
                    continue
                value = float(kelvin_tenths) / 10.0 - 273.15
                name = str(item.get("InstanceName", "ACPI thermal zone"))
                out.append((name, round(value, 1)))
            return out
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            return []

    def set_fan_speed(self, fan_id: str, percent: float) -> bool:
        return False

    def reset_fan(self, fan_id: str) -> bool:
        return False
