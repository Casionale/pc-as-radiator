"""Headless demonstration with the simulated backend.

    python demo.py

Runs the real controller for 12 seconds, prints live telemetry and shows how
the heater yields to a simulated busy user process. No hardware is touched.
"""

from __future__ import annotations

import threading
import time

from app.config import Config
from app.core.controller import HeaterController
from app.core.state import ActivitySnapshot
from app.logging_setup import setup_logging

cfg = Config(hardware_backend="mock", heat_cpu=True, heat_gpu=False,
             base_intensity=100, log_to_file=False)
setup_logging(cfg)
ctrl = HeaterController(cfg)
# Show the control logic without actually loading the real CPU.
ctrl._apply_heat = lambda *_args: None
start = time.monotonic()
ctrl.running = True
ctrl._start_time = start

stop = threading.Event()


def fake_user() -> None:
    """Simulate a user working in a browser from t=4s to t=8s."""
    while not stop.is_set():
        busy = 4.0 <= time.monotonic() - start <= 8.0
        ctrl.activity_monitor.snapshot = lambda b=busy: ActivitySnapshot(
            idle_s=0.1 if b else 30.0,
            user_active=b,
            user_cpu_fraction=0.8 if b else 0.0,
            foreground_cpu_fraction=0.8 if b else 0.0,
            foreground_name="chrome.exe" if b else "",
        )
        stop.wait(0.2)


threading.Thread(target=fake_user, daemon=True).start()
try:
    for _ in range(24):
        ctrl.tick()
        s = ctrl.get_snapshot()
        print(f"t={s.uptime_s:5.1f}s  CPU={s.hardware.cpu_temp_c:5.1f}°C  "
              f"нагрев={s.heater.effective_intensity:5.1f}%  "
              f"пользователь={'ДА' if s.activity.user_active else 'нет':3}  "
              f"мощность={s.power_w:5.1f}Вт  кулер={s.heater.fan_percent:5.1f}%")
        stop.wait(0.5)
finally:
    stop.set()
    ctrl.close()
