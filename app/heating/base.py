"""Common interface for heat sources."""

from __future__ import annotations


class HeatSource:
    name = "base"
    active = False

    def start(self, intensity: float) -> bool:
        raise NotImplementedError

    def set_intensity(self, intensity: float) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError
