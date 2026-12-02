"""Child-process CPU burner — ZERO third-party dependencies.

On 64-bit Windows we allocate a tiny executable SSE2 loop with VirtualAlloc
and call it through ctypes (4 independent addpd accumulators ~= 8 FLOP/iteration).
On other platforms a pure-Python arithmetic loop is used. Both convert almost
all consumed electricity into heat; the SSE2 path is much more power-dense.

Each worker is pinned to one logical core and runs at a low scheduler priority
so user processes always win.
"""

import ctypes
import os
import platform
import sys
import time
from ctypes import wintypes

IS_WINDOWS = sys.platform == "win32"
IS_X64 = platform.machine().lower() in ("amd64", "x86_64")

if IS_WINDOWS:
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
    IDLE_PRIORITY_CLASS = 0x00000040
    _k32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
    _k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]

# movupd (unaligned-safe) xmm0..xmm4 from [rdx]; 4x addpd xmm0..3,xmm4;
# dec rcx; jnz; store xmm0 back so the work cannot be optimised away.
_SSE2_CODE = bytes([
    0x66, 0x0F, 0x10, 0x02, 0x66, 0x0F, 0x10, 0x0A,
    0x66, 0x0F, 0x10, 0x12, 0x66, 0x0F, 0x10, 0x1A,
    0x66, 0x0F, 0x10, 0x22,
    0x66, 0x0F, 0x58, 0xC4, 0x66, 0x0F, 0x58, 0xCC,
    0x66, 0x0F, 0x58, 0xD4, 0x66, 0x0F, 0x58, 0xDC,
    0x48, 0x83, 0xE9, 0x01, 0x48, 0x85, 0xC9,
    0x75, 0xE7,
    0x66, 0x0F, 0x11, 0x02, 0xC3,
])
_FN_TYPE = ctypes.CFUNCTYPE(None, ctypes.c_uint64, ctypes.POINTER(ctypes.c_double))


def _make_sse2_burner():
    """Return (fn, keepalive) or (None, None) if JIT allocation is blocked."""
    if not (IS_WINDOWS and IS_X64):
        return None, None
    try:
        k32 = _k32
        k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t,
                                     wintypes.DWORD, wintypes.DWORD]
        k32.VirtualAlloc.restype = ctypes.c_void_p
        address = k32.VirtualAlloc(None, len(_SSE2_CODE), 0x1000 | 0x2000, 0x40)
        if not address:
            return None, None
        ctypes.memmove(address, _SSE2_CODE, len(_SSE2_CODE))
        fn = _FN_TYPE(address)
        probe = (ctypes.c_double * 2)(1.5, 2.25)
        fn(64, probe)
        if probe[0] <= 1.5:
            return None, None
        return fn, fn  # keepalive reference
    except Exception:
        return None, None


def _python_burn(n: int, buf) -> None:
    x = buf[0]
    for _ in range(n):
        x = x * 1.000001 + 0.0001
    buf[0] = x


def burn_loop(core_index: int, intensity, stop_event,
              low_priority: bool = True, _unused=None) -> None:
    """Run until stop_event is set. `intensity` is a multiprocessing.Value (0..100)."""
    if IS_WINDOWS:
        try:
            process = _k32.GetCurrentProcess()
            _k32.SetProcessAffinityMask(process, 1 << core_index)
            _k32.SetPriorityClass(process,
                                  IDLE_PRIORITY_CLASS if low_priority
                                  else BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:
            pass

    burner, _keepalive = _make_sse2_burner()
    if burner is None:
        burner = _python_burn
    buf = (ctypes.c_double * 2)(1.5, 2.25)
    window = 0.1
    chunk = 2_000_000 if burner is not _python_burn else 20_000

    try:
        while not stop_event.is_set():
            duty = max(0.0, min(1.0, float(intensity.value) / 100.0))
            if duty <= 0.001:
                stop_event.wait(0.05)
                continue
            active = window * duty
            start = time.perf_counter()
            while not stop_event.is_set() and (time.perf_counter() - start) < active:
                burner(chunk, buf)
                if buf[0] > 1e100:  # keep numbers in range
                    buf[0] = 1.5
            remaining = window - (time.perf_counter() - start)
            if remaining > 0:
                stop_event.wait(remaining)
    except (KeyboardInterrupt, SystemExit):
        pass
