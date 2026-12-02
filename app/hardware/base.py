"""Backend interface for temperature reading and fan control."""

from __future__ import annotations

from typing import Dict, List

from ..core.state import HardwareSnapshot


class HardwareBackend:
    name = "base"
    can_control_fans = False

    def read(self) -> HardwareSnapshot:
        raise NotImplementedError

    def discover_fans(self) -> List[str]:
        """Return identifiers of controllable fan controls."""
        return []

    def set_fan_speed(self, fan_id: str, percent: float) -> bool:
        raise NotImplementedError

    def reset_fan(self, fan_id: str) -> bool:
        """Restore the fan's default/automatic behaviour."""
        raise NotImplementedError

    def apply_fans(self, percents: Dict[str, float]) -> bool:
        """Set several fans at once (backends may batch this into one command)."""
        ok = True
        for fan_id, percent in percents.items():
            try:
                ok = bool(self.set_fan_speed(fan_id, percent)) and ok
            except Exception:  # noqa: BLE001
                ok = False
        return ok

    def reset_fans(self, fan_ids: List[str]) -> bool:
        """Return several fans to automatic control at once."""
        ok = True
        for fan_id in fan_ids:
            try:
                ok = bool(self.reset_fan(fan_id)) and ok
            except Exception:  # noqa: BLE001
                ok = False
        return ok

    def close(self) -> None:
        pass
