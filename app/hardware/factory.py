"""Select the best available hardware backend."""

from __future__ import annotations

from ..config import Config
from .base import HardwareBackend
from .lhm import LibreHardwareMonitorBackend, LibreHardwareMonitorBridgeBackend
from .mock import MockBackend
from .wmi_backend import WmiBackend


def create_backend(config: Config) -> HardwareBackend:
    choice = config.hardware_backend
    if choice == "mock":
        return MockBackend(config)
    if choice == "wmi":
        return WmiBackend(config)

    lhm = LibreHardwareMonitorBackend(config)
    if choice in ("auto", "lhm"):
        snapshot = lhm.read()
        if snapshot.ok:
            return lhm
        if choice == "lhm":
            return lhm  # keep it so the GUI can show the connection error

    bridge = LibreHardwareMonitorBridgeBackend(config)
    snapshot = bridge.read()
    if snapshot.ok:
        return bridge
    if choice in ("auto", "lhm_bridge"):
        # keep the bridge instance so the GUI can show the connection error
        return bridge

    lhm.close()
    wmi = WmiBackend(config)
    if wmi.read().ok:
        return wmi
    return lhm  # surfaces a helpful "LHM not available" message in the UI
