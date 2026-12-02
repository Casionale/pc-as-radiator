"""Windows user-activity and process-priority detection via ctypes (no 3rd party deps).

Requirement: user processes always win over the heater. We detect the foreground
app and the CPU load of "protected" apps, then report a 0..1 user-pressure score.
The controller uses that score to throttle the heater and to boost those apps.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from typing import Dict, List, Optional

from ..config import Config
from .state import ActivitySnapshot

IS_WINDOWS = sys.platform == "win32"


if IS_WINDOWS:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    HIGH_PRIORITY_CLASS = 0x00000080
    ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
    NORMAL_PRIORITY_CLASS = 0x00000020
    BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
    IDLE_PRIORITY_CLASS = 0x00000040

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_SET_INFORMATION = 0x0200
    TH32CS_SNAPPROCESS = 0x00000002

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD),
                    ("dwHighDateTime", wintypes.DWORD)]

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    PFILETIME = ctypes.POINTER(FILETIME)
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
    user32.GetLastInputInfo.restype = wintypes.BOOL
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE, PFILETIME, PFILETIME,
                                         PFILETIME, PFILETIME]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetPriorityClass.restype = wintypes.BOOL
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD


def _filetime_to_int(ft: "FILETIME") -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class WindowsActivityMonitor:
    """Samples process CPU times and reports how busy the user's apps are."""

    def __init__(self, config: Config, cpu_count: int) -> None:
        self.config = config
        self.cpu_count = max(1, cpu_count)
        self._last_proc_times: Dict[int, int] = {}
        self._last_sample = time.monotonic()
        self._boosted: Dict[int, int] = {}  # pid -> original priority class
        self._my_pid = os.getpid()

    # ---------------------------------------------------------------- public
    def snapshot(self) -> ActivitySnapshot:
        snap = ActivitySnapshot()
        if not IS_WINDOWS:
            return snap

        snap.idle_s = self._idle_seconds()
        pid, _ = self._foreground_process()
        snap.foreground_pid = pid

        processes = self._enumerate_processes()
        snap.foreground_name = processes.get(pid, "")
        protected = {n.lower() for n in self.config.protected_processes}
        wanted: Dict[int, str] = {}
        for proc_pid, proc_name in processes.items():
            if proc_pid in (0, 4, self._my_pid):
                continue
            low = proc_name.lower()
            if low in protected or (pid and proc_pid == pid):
                wanted[proc_pid] = proc_name

        fractions = self._cpu_fractions(wanted)
        if fractions:
            snap.user_cpu_fraction = max(fractions.values())
        if pid in fractions:
            snap.foreground_cpu_fraction = fractions[pid]
        snap.active_processes = [name for p, name in wanted.items()
                                 if fractions.get(p, 0.0) >= self.config.user_load_threshold]

        snap.user_active = (
            snap.idle_s < self.config.user_idle_threshold_s
            or snap.user_cpu_fraction >= self.config.user_load_threshold
            or snap.foreground_cpu_fraction >= self.config.user_load_threshold
        )
        return snap

    def boost_foreground(self) -> None:
        """Give the foreground user app a scheduler boost (reversible)."""
        if not IS_WINDOWS or not self.config.boost_foreground_process:
            return
        pid = self._foreground_process()[0]
        if not pid or pid == self._my_pid or pid in self._boosted:
            return
        handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
        if not handle:
            return
        try:
            # Read current class by opening with query rights.
            qh = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            current = NORMAL_PRIORITY_CLASS
            if qh:
                try:
                    current = kernel32.GetPriorityClass(qh) or NORMAL_PRIORITY_CLASS
                finally:
                    kernel32.CloseHandle(qh)
            if kernel32.SetPriorityClass(handle, HIGH_PRIORITY_CLASS):
                self._boosted[pid] = current
        finally:
            kernel32.CloseHandle(handle)

    def release_boosts(self) -> None:
        if not IS_WINDOWS:
            return
        for pid, original in list(self._boosted.items()):
            handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
            if handle:
                try:
                    kernel32.SetPriorityClass(handle, original)
                finally:
                    kernel32.CloseHandle(handle)
            self._boosted.pop(pid, None)

    # --------------------------------------------------------------- private
    def _idle_seconds(self) -> float:
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 999.0
        elapsed_ms = (kernel32.GetTickCount64() - info.dwTime) & 0xFFFFFFFF
        return elapsed_ms / 1000.0

    def _foreground_process(self):
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 0, ""
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value), ""

    def _enumerate_processes(self) -> Dict[int, str]:
        result: Dict[int, str] = {}
        snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snapshot == ctypes.c_void_p(-1).value or not snapshot:
            return result
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                result[int(entry.th32ProcessID)] = entry.szExeFile
                ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        return result

    def _cpu_fractions(self, wanted: Dict[int, str]) -> Dict[int, float]:
        now = time.monotonic()
        wall_100ns = (now - self._last_sample) * 1e7
        self._last_sample = now
        if wall_100ns <= 0:
            return {pid: 0.0 for pid in wanted}
        capacity = wall_100ns * self.cpu_count
        out: Dict[int, float] = {}
        current: Dict[int, int] = {}
        for pid in wanted:
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                out[pid] = 0.0
                continue
            try:
                creation, exit_, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
                if not kernel32.GetProcessTimes(handle, ctypes.byref(creation),
                                                ctypes.byref(exit_),
                                                ctypes.byref(kernel), ctypes.byref(user)):
                    out[pid] = 0.0
                    continue
                total = _filetime_to_int(kernel) + _filetime_to_int(user)
                current[pid] = total
                prev = self._last_proc_times.get(pid)
                out[pid] = max(0.0, min(1.0, (total - prev) / capacity)) \
                    if prev is not None else 0.0
            finally:
                kernel32.CloseHandle(handle)
        # Keep only still-watched processes plus a small tail to avoid growth.
        merged = dict(self._last_proc_times)
        merged.update(current)
        self._last_proc_times = {p: t for p, t in merged.items()
                                 if p in wanted or len(self._last_proc_times) < 512}
        return out


if IS_WINDOWS:
    kernel32.GetPriorityClass.argtypes = [wintypes.HANDLE]
    kernel32.GetPriorityClass.restype = wintypes.DWORD
else:  # pragma: no cover - allows importing the module on non-Windows hosts
    WindowsActivityMonitor = object  # type: ignore
