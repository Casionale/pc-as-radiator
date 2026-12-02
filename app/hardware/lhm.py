"""LibreHardwareMonitor backends.

Two interchangeable implementations:

1. HTTP backend (LibreHardwareMonitor running with Remote Web Server enabled).
2. Embedded bridge backend (bundled C# helper exe + LibreHardwareMonitorLib.dll,
   talks over local status/command files). No external process or manual steps needed.

Setup for HTTP backend: LibreHardwareMonitor -> Options -> Remote Web Server -> Start (port 8085).
Run LibreHardwareMonitor as administrator for full sensor/fan access.

API used (HTTP backend):
  GET  /data.json
  POST /Sensor?action=Get&id=<SensorId>
  POST /Sensor?action=Set&id=<SensorId>&value=<0..100|null>

Bridge protocol (embedded C# bridge):
  <status>   : JSON file rewritten every second, sensor tree snapshot
  <command> : file with "<sensor-id>|<value>;" pairs (value "default" resets)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from ..config import Config, app_data_dir
from ..core.state import HardwareSnapshot, SensorReading
from .base import HardwareBackend

_NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def _default_bridge_paths() -> Tuple[str, str]:
    status = os.path.join(app_data_dir(), "bridge_status.json")
    command = os.path.join(app_data_dir(), "bridge_cmd.json")
    return status, command


def _default_bridge_exe() -> str:
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidates = [
        os.path.join(here, "vendor", "LibreHardwareMonitor", "lhm_bridge.exe"),
        os.path.join(app_data_dir(), "lhm_bridge.exe"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return candidates[0]


class LibreHardwareMonitorBackend(HardwareBackend):
    name = "LibreHardwareMonitor"
    can_control_fans = True

    def __init__(self, config: Config) -> None:
        self.config = config
        self.base_url = config.lhm_url.rstrip("/")
        self.timeout = config.lhm_timeout_s
        self._sensors: Dict[str, Dict[str, Any]] = {}
        self._last_good: Dict[str, Dict[str, Any]] = {}
        self._original_fans: Dict[str, Optional[float]] = {}
        self._connected = False

    # ------------------------------------------------------------------ read
    def read(self) -> HardwareSnapshot:
        snap = HardwareSnapshot(backend_name=self.name)
        try:
            payload = self._get_json("/data.json")
            self._sensors = {}
            self._walk(payload, "")
            if self._sensors:
                self._last_good = dict(self._sensors)
            self._connected = True
        except Exception as exc:  # noqa: BLE001 - backend must never crash the app
            snap.error = f"LHM недоступен: {exc}"
            snap.ok = False
            if self._last_good:
                self._sensors = dict(self._last_good)
                snap.error += " (показаны последние данные)"
            return snap

        snap.ok = True
        temp_cpu = self._pick_temperature(cpu=True)
        temp_gpu = self._pick_temperature(cpu=False)
        snap.cpu_temp_c = temp_cpu[1] if temp_cpu else None
        snap.gpu_temp_c = temp_gpu[1] if temp_gpu else None

        snap.cpu_power_w = self._pick_power(cpu=True)
        snap.gpu_power_w = self._pick_power(cpu=False)
        snap.cpu_load_percent = self._pick_load(cpu=True)
        snap.gpu_load_percent = self._pick_load(cpu=False)

        fans = self._fan_rpm()
        snap.fan_rpm = fans[0] if fans else None
        controls = self._fan_control_percent()
        snap.fan_percent = controls[0] if controls else None

        # Expose a compact, useful subset to the GUI.
        for key in ("temperature", "power", "fan", "control", "load"):
            for sensor_id, info in self._sensors.items():
                if info.get("Type", "").lower() != key:
                    continue
                unit = {"temperature": "°C", "power": "Вт", "fan": "RPM",
                        "control": "%", "load": "%"}[key]
                snap.readings.append(SensorReading(
                    name=info.get("Text", sensor_id),
                    value=_first_number(info.get("RawValue")),
                    unit=unit,
                    sensor_id=sensor_id,
                ))
        return snap

    # -------------------------------------------------------------- fans API
    def discover_fans(self) -> List[str]:
        if not self._sensors:
            try:
                self.read()
            except Exception:
                return []
        controls = [sid for sid, info in self._sensors.items()
                    if info.get("Type", "").lower() == "control"]
        # Prefer controls whose id looks like a fan (lpc/control, gpu/control).
        controls.sort(key=lambda s: ("/fan" not in s.lower(), s))
        return controls

    def set_fan_speed(self, fan_id: str, percent: float) -> bool:
        if fan_id not in self._original_fans:
            current = self._sensor_value(fan_id)
            self._original_fans[fan_id] = current
        return self._set_sensor(fan_id, round(max(0.0, min(100.0, percent)), 1))

    def reset_fan(self, fan_id: str) -> bool:
        return self._set_sensor(fan_id, None)

    # --------------------------------------------------------------- private
    def _get_json(self, path: str) -> Any:
        request = urllib.request.Request(self.base_url + path)
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            raw = response.read()
        return json.loads(raw.decode("utf-8", errors="replace"))

    def _set_sensor(self, sensor_id: str, value: Optional[float]) -> bool:
        params = {"action": "Set", "id": sensor_id,
                  "value": "null" if value is None else f"{float(value):.1f}"}
        url = self.base_url + "/Sensor?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, data=b"", method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8", errors="replace"))
            return result.get("result") == "ok"
        except (urllib.error.URLError, ValueError, OSError):
            return False

    def _walk(self, node: Dict[str, Any], path: str) -> None:
        if not isinstance(node, dict):
            return
        sensor_id = node.get("SensorId")
        if sensor_id:
            self._sensors[str(sensor_id)] = node
            return
        for child in node.get("Children", []) or []:
            self._walk(child, path)

    def _sensor_value(self, sensor_id: str) -> Optional[float]:
        info = self._sensors.get(sensor_id)
        if not info:
            return None
        return _first_number(info.get("RawValue") if info.get("RawValue") is not None
                             else info.get("Value"))

    def _pick_temperature(self, cpu: bool) -> Optional[Tuple[str, float]]:
        candidates: List[Tuple[int, str, float]] = []
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() != "temperature":
                continue
            value = _first_number(info.get("RawValue") if info.get("RawValue") is not None
                                  else info.get("Value"))
            if value is None:
                continue
            sid_l = sid.lower()
            text_l = str(info.get("Text", "")).lower()
            if cpu:
                if "/cpu/" not in sid_l and "cpu" not in text_l:
                    continue
                score = sum(w for word, w in (("package", 8), ("tctl", 7), ("tdie", 7),
                                              ("max", 5), ("core", 3), ("cpu", 2))
                            if word in text_l)
            else:
                if "/gpu/" not in sid_l and "gpu" not in text_l:
                    continue
                score = sum(w for word, w in (("hot spot", 7), ("gpu", 4),
                                              ("core", 3), ("temperature", 2))
                            if word in text_l)
            candidates.append((score, sid, value))
        if not candidates:
            return None
        candidates.sort(reverse=True)
        _, sid, value = candidates[0]
        return sid, value

    def _pick_power(self, cpu: bool) -> Optional[float]:
        best: Optional[Tuple[int, float]] = None
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() != "power":
                continue
            value = _first_number(info.get("RawValue") if info.get("RawValue") is not None
                                  else info.get("Value"))
            if value is None:
                continue
            sid_l, text_l = sid.lower(), str(info.get("Text", "")).lower()
            if cpu and ("/cpu/" in sid_l or "cpu" in text_l or "package" in text_l):
                score = 8 if "package" in text_l else 4
            elif not cpu and ("/gpu/" in sid_l or "gpu" in text_l):
                score = 8 if "power" in text_l else 4
            else:
                continue
            if best is None or score > best[0]:
                best = (score, value)
        return best[1] if best else None

    def _pick_load(self, cpu: bool) -> Optional[float]:
        best: Optional[Tuple[int, float]] = None
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() != "load":
                continue
            value = _first_number(info.get("RawValue") if info.get("RawValue") is not None
                                  else info.get("Value"))
            if value is None:
                continue
            sid_l, text_l = sid.lower(), str(info.get("Text", "")).lower()
            if cpu and ("/cpu/" in sid_l or "cpu" in text_l):
                score = 6 if "total" in text_l else 3
            elif not cpu and ("/gpu/" in sid_l or "gpu" in text_l):
                score = 6 if "core" in text_l else 3
            else:
                continue
            if best is None or score > best[0]:
                best = (score, value)
        return best[1] if best else None

    def _fan_rpm(self) -> List[float]:
        values = []
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() == "fan":
                value = _first_number(info.get("RawValue") if info.get("RawValue") is not None
                                      else info.get("Value"))
                if value is not None:
                    values.append(value)
        return values

    def _fan_control_percent(self) -> List[float]:
        values = []
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() == "control":
                value = _first_number(info.get("RawValue") if info.get("RawValue") is not None
                                      else info.get("Value"))
                if value is not None:
                    values.append(value)
        return values


class LibreHardwareMonitorBridgeBackend(HardwareBackend):
    """Reads sensors and drives fan controls through the bundled C# bridge exe.

    The bridge (LibreHardwareMonitorLib.dll wrapper) rewrites <status> every second
    with a JSON sensor tree and reacts to <command> files containing
    "<sensor-id>|<percent>;" pairs (value "default" resets to automatic control).
    """

    name = "LibreHardwareMonitor Bridge"

    def __init__(self, config: Config) -> None:
        self.config = config
        status_path, command_path = _default_bridge_paths()
        self.status_path = config.lhm_bridge_status or status_path
        self.command_path = config.lhm_bridge_cmd or command_path
        self.executable = config.lhm_bridge_exe or _default_bridge_exe()
        self.proc = None
        self._sensors: Dict[str, Dict[str, Any]] = {}
        self._last_good: Dict[str, Dict[str, Any]] = {}
        self._original_fans: Dict[str, Optional[float]] = {}
        self._connected = False
        self._spawn()

    # ------------------------------------------------------------------ lifecycle
    def _spawn(self) -> None:
        try:
            if not os.path.isfile(self.executable):
                return
            # Drop a stale snapshot so readers wait for fresh data from this process.
            try:
                if os.path.exists(self.status_path):
                    os.remove(self.status_path)
            except OSError:
                pass
            self.proc = subprocess.Popen(
                [self.executable, self.status_path, self.command_path, str(os.getpid())],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0)
                               if os.name == "nt" else 0),
            )
            self._connected = False
            self._waited_ready = False
        except Exception:  # noqa: BLE001
            self.proc = None
            self._connected = False

    def close(self) -> None:
        # Restore firmware fan control before shutting the bridge down.
        try:
            fans = self.discover_fans()
            if fans and self.proc is not None and self.proc.poll() is None:
                self._write_commands({fan: None for fan in fans})
                time.sleep(1.6)
        except Exception:  # noqa: BLE001
            pass
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    self.proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        self.proc = None
        self._connected = False
        self._sensors = {}

    # ------------------------------------------------------------------ read
    def read(self) -> HardwareSnapshot:
        snap = HardwareSnapshot(backend_name=self.name)
        ok = self._refresh_sensors()
        if not ok:
            snap.error = ("Embedded LibreHardwareMonitor bridge недоступен — "
                          "не удалось прочитать статус-файл")
            snap.ok = False
            if self._last_good:
                self._sensors = dict(self._last_good)
                snap.error += " (показаны последние данные)"
            return snap

        snap.ok = True
        temp_cpu = self._pick_temperature(cpu=True)
        temp_gpu = self._pick_temperature(cpu=False)
        snap.cpu_temp_c = temp_cpu[1] if temp_cpu else None
        snap.gpu_temp_c = temp_gpu[1] if temp_gpu else None

        snap.cpu_power_w = self._pick_power(cpu=True)
        snap.gpu_power_w = self._pick_power(cpu=False)
        snap.cpu_load_percent = self._pick_load(cpu=True)
        snap.gpu_load_percent = self._pick_load(cpu=False)

        fans = self._fan_rpm()
        snap.fan_rpm = fans[0] if fans else None
        controls = self._fan_control_percent()
        snap.fan_percent = controls[0] if controls else None

        for key in ("temperature", "power", "fan", "control", "load"):
            for sensor_id, info in self._sensors.items():
                if str(info.get("Type", "")).lower() != key:
                    continue
                unit = {"temperature": "\u00b0C", "power": "Вт", "fan": "RPM",
                        "control": "%", "load": "%"}[key]
                value = _first_number(info.get("Value") if info.get("Value") is not None
                                     else info.get("RawValue"))
                snap.readings.append(SensorReading(
                    name=str(info.get("Text") or sensor_id),
                    value=value,
                    unit=unit,
                    sensor_id=sensor_id,
                ))
        return snap

    # ------------------------------------------------------------------ fans API
    def discover_fans(self) -> List[str]:
        controls = [sid for sid, info in self._sensors.items()
                    if str(info.get("Type", "")).lower() == "control"]
        controls.sort(key=lambda s: ("/fan" not in s.lower(), s))
        return controls

    def set_fan_speed(self, fan_id: str, percent: float) -> bool:
        self._original_fans[fan_id] = self._sensor_value(fan_id)
        try:
            if self.proc is None or self.proc.poll() is not None:
                self._spawn()
        except Exception:  # noqa: BLE001
            pass
        self._write_commands({fan_id: round(max(0.0, min(100.0, percent)), 1)})
        return True

    def reset_fan(self, fan_id: str) -> bool:
        self._original_fans[fan_id] = self._sensor_value(fan_id)
        self._write_commands({fan_id: None})
        return True

    def apply_fans(self, percents: Dict[str, float]) -> bool:
        """Batch all fan commands into a single file so none overwrite each other."""
        try:
            if self.proc is None or self.proc.poll() is not None:
                self._spawn()
        except Exception:  # noqa: BLE001
            pass
        self._write_commands({
            fan_id: round(max(0.0, min(100.0, float(percent))), 1)
            for fan_id, percent in percents.items()
        })
        return True

    def reset_fans(self, fan_ids: List[str]) -> bool:
        for fan_id in fan_ids:
            self._original_fans[fan_id] = self._sensor_value(fan_id)
        self._write_commands({fan_id: None for fan_id in fan_ids})
        return True

    # ------------------------------------------------------------------ internals
    def _write_commands(self, values: Dict[str, Optional[float]]) -> None:
        payload = ";".join(
            (f"{sid}|{float(val):.1f};" if val is not None else f"{sid}|default;")
            for sid, val in values.items()
        )
        try:
            with open(self.command_path, "w", encoding="utf-8") as fh:
                fh.write(payload)
        except OSError:
            pass

    def _refresh_sensors(self) -> bool:
        if self.proc is None or self.proc.poll() is not None:
            self._spawn()
        if not getattr(self, "_waited_ready", False):
            # LHM needs a couple of seconds to enumerate hardware on first start.
            deadline = time.monotonic() + 8.0
            while not os.path.exists(self.status_path) and time.monotonic() < deadline:
                if self.proc is None or self.proc.poll() is not None:
                    break
                time.sleep(0.25)
            self._waited_ready = True
        payload = None
        for _attempt in range(3):
            try:
                with open(self.status_path, "rb") as fh:
                    raw = fh.read().decode("utf-8-sig")
                payload = json.loads(raw)
                break
            except (OSError, ValueError):
                payload = None
                time.sleep(0.12)
        if payload is None:
            return False
        self._sensors = {}
        self._walk(payload, "")
        if self._sensors:
            self._last_good = dict(self._sensors)
            self._connected = True
        return True

    def _walk(self, node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        if "SensorId" in node and "Type" in node:
            self._sensors[str(node["SensorId"])] = node
            return
        for child in node.get("Children") or []:
            self._walk(child, path)

    def _sensor_value(self, sensor_id: str) -> Optional[float]:
        info = self._sensors.get(sensor_id)
        if not info:
            return None
        return _first_number(info.get("Value") if info.get("Value") is not None else info.get("RawValue"))

    def _pick_temperature(self, cpu: bool) -> Optional[Tuple[str, float]]:
        best: Optional[Tuple[int, str, float]] = None
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() != "temperature":
                continue
            value = _first_number(info.get("Value") if info.get("Value") is not None else info.get("RawValue"))
            if value is None:
                continue
            sid_l = sid.lower()
            text_l = str(info.get("Text", "")).lower()
            is_gpu = "/gpu" in sid_l or "gpu" in text_l
            if is_gpu == cpu:
                continue
            score = 0
            for word, weight in (("package", 8), ("tctl", 7), ("tdie", 7), ("max", 5),
                                 ("core", 3), ("cpu", 2), ("temp", 1)):
                if word in text_l:
                    score += weight
            cand = (score, sid, value)
            if best is None or cand[0] > best[0]:
                best = cand
        if not best:
            return None
        return best[1], best[2]

    def _pick_power(self, cpu: bool) -> Optional[float]:
        best: Optional[Tuple[int, float]] = None
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() != "power":
                continue
            value = _first_number(info.get("Value") if info.get("Value") is not None else info.get("RawValue"))
            if value is None:
                continue
            sid_l = sid.lower()
            text_l = str(info.get("Text", "")).lower()
            is_gpu = "/gpu" in sid_l or "gpu" in text_l
            if is_gpu == cpu:
                continue
            score = 8 if ("package" in text_l or "total" in text_l) else 4
            if best is None or score > best[0]:
                best = (score, value)
        return best[1] if best else None

    def _pick_load(self, cpu: bool) -> Optional[float]:
        best: Optional[Tuple[int, float]] = None
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() != "load":
                continue
            value = _first_number(info.get("Value") if info.get("Value") is not None else info.get("RawValue"))
            if value is None:
                continue
            sid_l = sid.lower()
            text_l = str(info.get("Text", "")).lower()
            is_gpu = "/gpu" in sid_l or "gpu" in text_l
            if is_gpu == cpu:
                continue
            score = 6 if ("total" in text_l or "core" in text_l) else 3
            if best is None or score > best[0]:
                best = (score, value)
        return best[1] if best else None

    def _fan_rpm(self) -> List[float]:
        values = []
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() == "fan":
                value = _first_number(info.get("Value") if info.get("Value") is not None else info.get("RawValue"))
                if value is not None:
                    values.append(value)
        return values

    def _fan_control_percent(self) -> List[float]:
        values = []
        for sid, info in self._sensors.items():
            if str(info.get("Type", "")).lower() == "control":
                value = _first_number(info.get("Value") if info.get("Value") is not None else info.get("RawValue"))
                if value is not None:
                    values.append(value)
        return values


def _first_number(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _NUMBER_RE.search(str(value))
    if not match:
        return None
    try:
        return float(match.group())
    except ValueError:
        return None
