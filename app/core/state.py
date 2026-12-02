"""Immutable-ish snapshots shared between the controller and the GUI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class SensorReading:
    name: str
    value: Optional[float]
    unit: str = ""
    sensor_id: str = ""


@dataclass
class HardwareSnapshot:
    cpu_temp_c: Optional[float] = None
    gpu_temp_c: Optional[float] = None
    cpu_power_w: Optional[float] = None
    gpu_power_w: Optional[float] = None
    fan_rpm: Optional[float] = None
    fan_percent: Optional[float] = None
    cpu_load_percent: Optional[float] = None
    gpu_load_percent: Optional[float] = None
    readings: List[SensorReading] = field(default_factory=list)
    backend_name: str = "none"
    ok: bool = False
    error: str = ""
    estimated: bool = False


@dataclass
class ActivitySnapshot:
    idle_s: float = 0.0
    foreground_name: str = ""
    foreground_pid: int = 0
    foreground_cpu_fraction: float = 0.0   # 0..1 of total machine capacity
    user_cpu_fraction: float = 0.0         # max over protected processes
    user_active: bool = False
    active_processes: List[str] = field(default_factory=list)


@dataclass
class HeaterState:
    running: bool = False
    cpu_active: bool = False
    gpu_active: bool = False
    cpu_workers: int = 0
    gpu_backend: str = "none"
    requested_intensity: float = 0.0
    effective_intensity: float = 0.0
    fan_percent: Optional[float] = None
    emergency: bool = False
    emergency_reason: str = ""


@dataclass
class AppSnapshot:
    hardware: HardwareSnapshot = field(default_factory=HardwareSnapshot)
    activity: ActivitySnapshot = field(default_factory=ActivitySnapshot)
    heater: HeaterState = field(default_factory=HeaterState)
    power_w: float = 0.0
    energy_wh: float = 0.0
    uptime_s: float = 0.0
    tick_count: int = 0
    cpu_history: List[float] = field(default_factory=list)
    gpu_history: List[float] = field(default_factory=list)
    messages: List[str] = field(default_factory=list)
