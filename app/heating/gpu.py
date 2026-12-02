"""GPU heat source with pluggable backends.

Priority: PyOpenCL (vendor-independent) -> PyTorch CUDA -> external tool.
All backends are optional; the app stays fully functional without them.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from typing import Optional

from ..config import Config
from .base import HeatSource

_OPENCL_KERNEL = """
__kernel void heat_kernel(__global float* out, float seed, int iters) {
    int gid = get_global_id(0);
    float x = seed + (float)gid * 0.017f;
    for (int i = 0; i < iters; ++i) {
        x = sin(x) * cos(x) + sqrt(fabs(x)) * 0.031f;
        x = fma(x, 1.0001f, 0.0001f);
        x = fma(x, 1.00001f, -0.00002f);
        x = fma(x, 1.00002f, 0.00003f);
        x = fma(x, 1.00003f, -0.00004f);
    }
    out[gid] = x;
}
"""


class GpuHeater(HeatSource):
    name = "GPU"

    def __init__(self, config: Config) -> None:
        self.config = config
        self.backend = "none"
        self.intensity = 0.0
        self.active = False
        self.last_error = ""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._cl = None
        self._torch = None
        self._proc: Optional[subprocess.Popen] = None
        self._device_name = ""

    # ------------------------------------------------------------------ API
    def start(self, intensity: float) -> bool:
        if self.active:
            self.set_intensity(intensity)
            return True
        self.intensity = max(0.0, min(100.0, intensity))
        self._stop.clear()
        choice = self.config.gpu_backend
        if choice == "none":
            self.last_error = "GPU-нагрев отключён в настройках"
            return False

        if choice in ("auto", "opencl"):
            if self._init_opencl():
                self.backend = f"OpenCL: {self._device_name}" if self._device_name else "OpenCL"
            elif choice == "opencl":
                self.last_error = "PyOpenCL не установлен или нет GPU с OpenCL"
        if self.backend == "none" and choice in ("auto", "torch"):
            if self._init_torch():
                self.backend = "CUDA (PyTorch)"
            elif choice == "torch":
                self.last_error = "PyTorch с CUDA недоступен"
        if self.backend == "none" and choice in ("auto", "external"):
            if self.config.gpu_external_cmd.strip():
                if self._start_external():
                    self.backend = "Внешняя утилита"
                else:
                    self.last_error = "Не удалось запустить внешнюю утилиту"
            elif choice == "external":
                self.last_error = "Не указана команда внешней утилиты"
        if self.backend == "none":
            self.last_error = (
                "нет доступного бэкенда. Установите pyopencl "
                "(pip install pyopencl) или укажите внешнюю утилиту в настройках"
            )
            return False

        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="gpu-heat")
        self._thread.start()
        self.active = True
        return True

    def set_intensity(self, intensity: float) -> None:
        self.intensity = max(0.0, min(100.0, float(intensity)))

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._proc is not None and self._proc.poll() is None:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(self._proc.pid), "/T", "/F"],
                               capture_output=True, timeout=5)
            else:
                self._proc.terminate()
        self._proc = None
        self._cl = None
        self._torch = None
        self._device_name = ""
        self.active = False
        self.backend = "none"

    # -------------------------------------------------------------- backends
    def _init_opencl(self) -> bool:
        try:
            import pyopencl as cl  # type: ignore
            platforms = cl.get_platforms()
            candidates = []
            for platform in platforms:
                try:
                    devices = platform.get_devices(device_type=cl.device_type.GPU)
                except Exception:  # noqa: BLE001
                    continue
                for device in devices:
                    try:
                        units = int(device.get_info(cl.device_info.MAX_COMPUTE_UNITS))
                    except Exception:  # noqa: BLE001
                        units = 0
                    name = ""
                    try:
                        name = device.get_info(cl.device_info.NAME)
                    except Exception:  # noqa: BLE001
                        pass
                    # Prefer discrete GPUs: more compute units first, NVIDIA next.
                    score = units
                    if "nvidia" in name.lower() or "geforce" in name.lower() or \
                            "rtx" in name.lower() or "gtx" in name.lower():
                        score += 1000
                    candidates.append((score, platform, device, units))
            if not candidates:
                return False
            candidates.sort(key=lambda item: item[0], reverse=True)
            _, platform, device, units = candidates[0]
            ctx = cl.Context([device])
            queue = cl.CommandQueue(ctx)
            program = cl.Program(ctx, _OPENCL_KERNEL).build()
            kernel = cl.Kernel(program, "heat_kernel")
            global_size = max(units * 256, 8192)
            out = cl.Buffer(ctx, cl.mem_flags.WRITE_ONLY,
                            global_size * 4)
            self._cl = (cl, queue, kernel, out, global_size)
            try:
                self._device_name = str(device.get_info(cl.device_info.NAME))
            except Exception:  # noqa: BLE001
                self._device_name = "OpenCL GPU"
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"OpenCL: {exc}"
            return False

    def _init_torch(self) -> bool:
        try:
            import torch  # type: ignore
            if not torch.cuda.is_available():
                return False
            device = torch.device("cuda:0")
            a = torch.randn(2048, 2048, device=device, dtype=torch.float32)
            b = torch.randn(2048, 2048, device=device, dtype=torch.float32)
            self._torch = (torch, device, a, b)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"CUDA: {exc}"
            return False

    def _start_external(self) -> bool:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
            self._proc = subprocess.Popen(self.config.gpu_external_cmd, shell=True,
                                          creationflags=flags)
            return True
        except OSError:
            return False

    # ------------------------------------------------------------------ loop
    def _loop(self) -> None:
        window = 0.2
        seed = 1.0
        while not self._stop.is_set():
            duty = max(0.0, min(1.0, self.intensity / 100.0))
            if duty <= 0.001:
                self._stop.wait(0.05)
                continue
            start = time.perf_counter()
            try:
                while not self._stop.is_set() and (time.perf_counter() - start) < window * duty:
                    if self._cl is not None:
                        self._run_opencl(seed)
                    elif self._torch is not None:
                        self._run_torch()
                    else:
                        self._stop.wait(0.05)
                    seed += 0.13
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"Ошибка GPU-нагрева: {exc}"
                break
            remaining = window - (time.perf_counter() - start)
            if remaining > 0:
                self._stop.wait(remaining)

    def _run_opencl(self, seed: float) -> None:
        cl, queue, kernel, out, size = self._cl
        try:  # pyopencl normally brings numpy, but keep it optional
            import numpy as np
            seed_arg, iters_arg = np.float32(seed), np.int32(20000)
        except ImportError:
            seed_arg, iters_arg = float(seed), 20000
        event = kernel(queue, (size,), None, out, seed_arg, iters_arg)
        event.wait()

    def _run_torch(self) -> None:
        torch, device, a, b = self._torch
        c = torch.matmul(a, b)
        c.sum().item()  # synchronise so the GPU actually does the work
