"""Hardware-independent unit tests (python -m unittest discover -s tests)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import Config
from app.core.activity import ActivitySnapshot
from app.core.controller import HeaterController
from app.core.power import PowerEstimator
from app.core.safety import SafetyGuard
from app.core.state import HardwareSnapshot
from app.hardware.lhm import LibreHardwareMonitorBridgeBackend
from app.hardware.mock import MockBackend


def quiet_config(**overrides) -> Config:
    cfg = Config(hardware_backend="mock", heat_cpu=False, heat_gpu=False,
                 log_to_file=False, tick_interval_s=0.25)
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


class ConfigTests(unittest.TestCase):
    def test_clamps(self):
        cfg = Config(base_intensity=500, fan_min_percent=90, fan_max_percent=10,
                     fan_mode="wrong", hardware_backend="???")
        cfg.validate()
        self.assertEqual(cfg.base_intensity, 100.0)
        self.assertEqual(cfg.fan_mode, "auto")
        self.assertEqual(cfg.hardware_backend, "auto")
        self.assertGreaterEqual(cfg.fan_max_percent, cfg.fan_min_percent)


class SafetyTests(unittest.TestCase):
    def test_latches_until_cooldown(self):
        guard = SafetyGuard(quiet_config(hard_limit_cpu_c=90))
        hot = HardwareSnapshot(cpu_temp_c=96)
        self.assertTrue(guard.evaluate(hot).emergency)
        self.assertTrue(guard.evaluate(HardwareSnapshot(cpu_temp_c=93)).emergency)
        self.assertFalse(guard.evaluate(HardwareSnapshot(cpu_temp_c=82)).emergency)


class PowerTests(unittest.TestCase):
    def test_energy_accumulates(self):
        estimator = PowerEstimator(quiet_config())
        hw = HardwareSnapshot(cpu_power_w=40, gpu_power_w=0)
        first = estimator.estimate(hw, 100, 0)
        time.sleep(0.05)
        second = estimator.estimate(hw, 100, 0)
        self.assertGreater(first.total_w, 40)
        self.assertGreater(estimator.energy_wh, 0)
        self.assertTrue(second.total_w > 0)


class MockBackendTests(unittest.TestCase):
    def test_temperature_rises_under_load(self):
        backend = MockBackend(quiet_config())
        cold = backend.read().cpu_temp_c
        backend.set_load(100, 0)
        for _ in range(20):
            time.sleep(0.01)
            warm = backend.read().cpu_temp_c
        self.assertGreater(warm, cold)


SAMPLE_STATUS = {
    "id": 0,
    "Text": "Computer",
    "Children": [
        {
            "HardwareId": "/amdcpu/0",
            "Text": "AMD Ryzen",
            "Children": [
                {"SensorId": "/amdcpu/0/temperature/2", "Type": "Temperature",
                 "Text": "Core (Tctl/Tdie)", "Value": 62.5, "Children": []},
                {"SensorId": "/amdcpu/0/power/0", "Type": "Power",
                 "Text": "Package", "Value": 41.2, "Children": []},
                {"SensorId": "/amdcpu/0/load/0", "Type": "Load",
                 "Text": "CPU Total", "Value": 83.0, "Children": []},
            ],
        },
        {
            "HardwareId": "/gpu-nvidia/0",
            "Text": "NVIDIA",
            "Children": [
                {"SensorId": "/gpu-nvidia/0/temperature/0", "Type": "Temperature",
                 "Text": "GPU Core", "Value": 57.0, "Children": []},
            ],
        },
        {
            "HardwareId": "/acer/ec",
            "Text": "Acer EC (WMI)",
            "Children": [
                {"SensorId": "/acer/fan/1", "Type": "Fan", "Text": "CPU Fan",
                 "Value": 2050, "Children": []},
                {"SensorId": "/acer/control/1", "Type": "Control", "Text": "CPU Fan Control",
                 "Value": 20, "Children": []},
                {"SensorId": "/acer/control/4", "Type": "Control", "Text": "GPU Fan Control",
                 "Value": 20, "Children": []},
            ],
        },
    ],
}


class BridgeBackendTests(unittest.TestCase):
    def setUp(self):
        fd, self.status_path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        self.command_path = self.status_path + ".cmd"
        with open(self.status_path, "w", encoding="utf-8") as fh:
            json.dump(SAMPLE_STATUS, fh)
        cfg = quiet_config()
        cfg.lhm_bridge_status = self.status_path
        cfg.lhm_bridge_cmd = self.command_path
        cfg.lhm_bridge_exe = self.status_path + ".missing-exe"
        self.backend = LibreHardwareMonitorBridgeBackend(cfg)

    def tearDown(self):
        self.backend.close()
        for path in (self.status_path, self.command_path):
            try:
                os.remove(path)
            except OSError:
                pass

    def test_reads_sensors_and_fans(self):
        snap = self.backend.read()
        self.assertTrue(snap.ok)
        self.assertAlmostEqual(snap.cpu_temp_c, 62.5)
        self.assertAlmostEqual(snap.gpu_temp_c, 57.0)
        self.assertAlmostEqual(snap.cpu_power_w, 41.2)
        self.assertAlmostEqual(snap.cpu_load_percent, 83.0)
        self.assertAlmostEqual(snap.fan_rpm, 2050)
        self.assertIn("/acer/control/1", self.backend.discover_fans())
        self.assertIn("/acer/control/4", self.backend.discover_fans())

    def test_writes_fan_commands(self):
        self.backend.set_fan_speed("/acer/control/1", 55)
        with open(self.command_path, encoding="utf-8") as fh:
            payload = fh.read()
        self.assertIn("/acer/control/1|55.0;", payload)
        self.backend.reset_fan("/acer/control/1")
        with open(self.command_path, encoding="utf-8") as fh:
            payload = fh.read()
        self.assertIn("/acer/control/1|default;", payload)

    def test_batches_all_fans_in_one_file(self):
        self.backend.apply_fans({"/acer/control/1": 35, "/acer/control/4": 70})
        with open(self.command_path, encoding="utf-8") as fh:
            payload = fh.read()
        self.assertIn("/acer/control/1|35.0;", payload)
        self.assertIn("/acer/control/4|70.0;", payload)
        self.assertEqual(payload.count("|"), 2)


class ThermalControlTests(unittest.TestCase):
    def test_integral_sheds_load_and_recovers(self):
        ctrl = HeaterController(quiet_config(heat_cpu=True, yield_to_user=False))
        try:
            first = ctrl._component_intensity("cpu", True, 100, 90, 75, 95, 1.0)
            last = first
            for _ in range(30):
                last = ctrl._component_intensity("cpu", True, 100, 90, 75, 95, 1.0)
            self.assertLess(last, 30.0)
            self.assertLess(last, first)

            warm = last
            for _ in range(80):
                warm = ctrl._component_intensity("cpu", True, 100, 70, 75, 95, 1.0)
            self.assertGreater(warm, 50.0)
        finally:
            ctrl.close()


class ControllerTests(unittest.TestCase):
    def test_user_activity_throttles_heater(self):
        cfg = quiet_config(heat_cpu=True, base_intensity=100,
                           yield_to_user=True, user_priority_aggressiveness=1.0)
        ctrl = HeaterController(cfg)
        ctrl.running = True  # do not actually spawn workers in tests
        busy = ActivitySnapshot(user_active=True, user_cpu_fraction=0.9,
                                foreground_cpu_fraction=0.9, idle_s=0.2)
        cpu, _gpu = ctrl._effective_intensities(HardwareSnapshot(cpu_temp_c=70),
                                                busy, False)
        self.assertLess(cpu, 20.0)

        idle = ActivitySnapshot(user_active=False, user_cpu_fraction=0.0,
                                idle_s=30.0)
        cpu_idle, _ = ctrl._effective_intensities(HardwareSnapshot(cpu_temp_c=70),
                                                  idle, False)
        self.assertAlmostEqual(cpu_idle, 100.0)

    def test_tick_updates_snapshot(self):
        ctrl = HeaterController(quiet_config())
        for _ in range(3):
            ctrl.tick()
        snap = ctrl.get_snapshot()
        self.assertGreater(snap.tick_count, 0)
        self.assertGreater(len(snap.cpu_history), 0)
        self.assertTrue(snap.hardware.ok)
        ctrl.close()


if __name__ == "__main__":
    unittest.main()
