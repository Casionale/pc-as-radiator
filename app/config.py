"""Configuration model with JSON persistence under %APPDATA%."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any, Dict


APP_DIR_NAME = "PC as Radiator"
CONFIG_FILE_NAME = "config.json"


def app_data_dir() -> str:
    """Return a writable per-user directory for settings and logs."""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


DEFAULT_PROTECTED_PROCESSES = [
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe",
    "vlc.exe", "mpv.exe", "wmplayer.exe", "spotify.exe", "obs64.exe",
    "explorer.exe", "code.exe", "devenv.exe", "discord.exe", "telegram.exe",
]


@dataclass
class Config:
    # --- Heat sources ---
    heat_cpu: bool = True
    heat_gpu: bool = False
    base_intensity: float = 100.0          # user-requested heat intensity, 0..100
    max_heater_cores: int = 0              # 0 = auto (all logical cores minus reserve)
    reserve_cores: int = 1                 # cores never touched by the heater

    # --- Thermal targets / safety ---
    target_cpu_c: float = 82.0
    target_gpu_c: float = 80.0
    hard_limit_cpu_c: float = 95.0
    hard_limit_gpu_c: float = 92.0
    temp_hysteresis_c: float = 3.0         # dead band around the target

    # --- Fan control ---
    fan_mode: str = "auto"                 # "auto" | "manual" | "off"
    fan_min_percent: float = 35.0
    fan_max_percent: float = 100.0
    fan_manual_percent: float = 60.0
    fan_boost_on_user: bool = True         # spin faster when the user is active
    fan_boost_percent: float = 20.0
    restore_fans_on_stop: bool = True

    # --- Power plan ---
    boost_power_plan: bool = True          # lift Windows "max processor state" to 100% while heating

    # --- User priority ---
    yield_to_user: bool = True             # throttle/pause heater while user is busy
    user_priority_aggressiveness: float = 0.8   # 0..1, how much to yield
    user_idle_threshold_s: float = 3.0
    user_load_threshold: float = 0.12      # fraction of total CPU capacity
    protected_processes: list = field(default_factory=lambda: list(DEFAULT_PROTECTED_PROCESSES))
    boost_foreground_process: bool = True

    # --- Hardware backends ---
    lhm_url: str = "http://127.0.0.1:8085"
    lhm_timeout_s: float = 1.5
    hardware_backend: str = "auto"         # "auto" | "lhm" | "lhm_bridge" | "wmi" | "mock"
    gpu_backend: str = "auto"              # "auto" | "opencl" | "torch" | "external" | "none"
    gpu_external_cmd: str = ""

    # --- Embedded LibreHardwareMonitor bridge (C# exe + lib) ---
    lhm_bridge_exe: str = ""               # explicit bridge exe path (optional)
    lhm_bridge_status: str = ""            # status file path (default: %APPDATA%/PC as Radiator/bridge_status.json)
    lhm_bridge_cmd: str = ""               # command file path (default: %APPDATA%/PC as Radiator/bridge_cmd.json)

    # --- Power estimation ---
    cpu_tdp_w: float = 45.0
    gpu_tdp_w: float = 80.0

    # --- Runtime ---
    tick_interval_s: float = 1.0
    log_to_file: bool = True
    log_level: str = "INFO"

    @classmethod
    def load(cls) -> "Config":
        path = os.path.join(app_data_dir(), CONFIG_FILE_NAME)
        cfg = cls()
        if not os.path.isfile(path):
            return cfg
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                for key, value in data.items():
                    if hasattr(cfg, key):
                        setattr(cfg, key, value)
        except (OSError, ValueError, TypeError):
            pass
        return cfg.validate()

    def save(self) -> None:
        path = os.path.join(app_data_dir(), CONFIG_FILE_NAME)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(asdict(self), fh, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def validate(self) -> "Config":
        """Clamp values into safe ranges."""
        self.base_intensity = _clamp(self.base_intensity, 0.0, 100.0)
        self.target_cpu_c = _clamp(self.target_cpu_c, 40.0, 95.0)
        self.target_gpu_c = _clamp(self.target_gpu_c, 40.0, 95.0)
        self.hard_limit_cpu_c = _clamp(self.hard_limit_cpu_c, 60.0, 105.0)
        self.hard_limit_gpu_c = _clamp(self.hard_limit_gpu_c, 60.0, 105.0)
        self.fan_min_percent = _clamp(self.fan_min_percent, 0.0, 100.0)
        self.fan_max_percent = _clamp(self.fan_max_percent, self.fan_min_percent, 100.0)
        self.fan_manual_percent = _clamp(self.fan_manual_percent, 0.0, 100.0)
        self.user_priority_aggressiveness = _clamp(self.user_priority_aggressiveness, 0.0, 1.0)
        self.fan_boost_percent = _clamp(self.fan_boost_percent, 0.0, 100.0)
        self.reserve_cores = int(_clamp(self.reserve_cores, 0, 64))
        self.max_heater_cores = int(_clamp(self.max_heater_cores, 0, 256))
        self.tick_interval_s = _clamp(self.tick_interval_s, 0.25, 10.0)
        self.lhm_timeout_s = _clamp(self.lhm_timeout_s, 0.2, 2.0)
        if self.fan_mode not in ("auto", "manual", "off"):
            self.fan_mode = "auto"
        if self.hardware_backend not in ("auto", "lhm", "lhm_bridge", "wmi", "mock"):
            self.hardware_backend = "auto"
        if not self.lhm_bridge_status:
            self.lhm_bridge_status = os.path.join(app_data_dir(), "bridge_status.json")
        if not self.lhm_bridge_cmd:
            self.lhm_bridge_cmd = os.path.join(app_data_dir(), "bridge_cmd.json")
        if self.gpu_backend not in ("auto", "opencl", "torch", "external", "none"):
            self.gpu_backend = "auto"
        return self

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _clamp(value: float, low: float, high: float) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = low
    return max(low, min(high, value))
