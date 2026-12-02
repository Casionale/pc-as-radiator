"""CPU heat source: one pinned low-priority worker process per spare logical core."""

from __future__ import annotations

import multiprocessing as mp
import os
from typing import List, Optional

from ..config import Config
from .base import HeatSource
from . import cpu_worker

_CTX = mp.get_context("spawn")


class CpuHeater(HeatSource):
    name = "CPU"

    def __init__(self, config: Config) -> None:
        self.config = config
        self.intensity = _CTX.Value("d", 0.0)
        self.stop_event = _CTX.Event()
        self.processes: List[mp.Process] = []
        self.workers = 0
        self.active = False
        self.last_error = ""

    def _worker_count(self) -> int:
        logical = os.cpu_count() or 4
        available = max(0, logical - int(self.config.reserve_cores))
        cap = int(self.config.max_heater_cores)
        if cap > 0:
            available = min(available, cap)
        return max(0, available)

    def start(self, intensity: float) -> bool:
        if self.active:
            self.set_intensity(intensity)
            return True
        count = self._worker_count()
        if count <= 0:
            self.last_error = "Нет свободных ядер для нагрева"
            return False
        self.stop_event.clear()
        self.intensity.value = max(0.0, min(100.0, intensity))
        self.processes = []
        low_priority = self.config.yield_to_user
        for core in range(count):
            try:
                proc = _CTX.Process(
                    target=cpu_worker.burn_loop,
                    args=(core, self.intensity, self.stop_event, low_priority),
                    daemon=True,
                )
                proc.start()
                self.processes.append(proc)
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"Ошибка запуска воркера: {exc}"
                break
        self.workers = len(self.processes)
        self.active = self.workers > 0
        return self.active

    def set_intensity(self, intensity: float) -> None:
        self.intensity.value = max(0.0, min(100.0, float(intensity)))

    def stop(self) -> None:
        self.stop_event.set()
        for proc in self.processes:
            if proc.is_alive():
                proc.join(timeout=1.5)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=1.0)
        self.processes = []
        self.workers = 0
        self.active = False

    def alive_workers(self) -> int:
        return sum(1 for p in self.processes if p.is_alive())
