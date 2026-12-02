"""Temporarily raise the Windows processor power limit while heating.

Windows can cap the CPU with the "Maximum processor state" (PROCTHROTTLEMAX)
power setting.  Laptops often ship with aggressive caps (5-50 %), which makes
any CPU heater draw only a few watts.  While the radiator runs we lift the cap
to 100 % and restore the original value afterwards.
"""

from __future__ import annotations

import ctypes
import json
import os
import uuid
from ctypes import wintypes
from typing import Optional, Tuple

from ..config import app_data_dir


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> _GUID:
    # UUID.bytes_le matches the in-memory layout of a Windows GUID.
    return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


_SUB_PROCESSOR = _guid("54533251-82be-4824-96c1-47b60b740d00")
_PROCTHROTTLEMAX = _guid("bc5038f7-23e0-4960-96da-33abaf5935ec")

_powrprof = ctypes.WinDLL("powrprof.dll")
_kernel32 = ctypes.WinDLL("kernel32.dll")

_powrprof.PowerGetActiveScheme.argtypes = [
    wintypes.HKEY, ctypes.POINTER(ctypes.POINTER(_GUID))]
_powrprof.PowerGetActiveScheme.restype = wintypes.DWORD
_powrprof.PowerSetActiveScheme.argtypes = [wintypes.HKEY, ctypes.POINTER(_GUID)]
_powrprof.PowerSetActiveScheme.restype = wintypes.DWORD
_powrprof.PowerReadACValueIndex.argtypes = [
    wintypes.HKEY, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID),
    ctypes.POINTER(_GUID), ctypes.POINTER(wintypes.DWORD)]
_powrprof.PowerReadACValueIndex.restype = wintypes.DWORD
_powrprof.PowerReadDCValueIndex.argtypes = [
    wintypes.HKEY, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID),
    ctypes.POINTER(_GUID), ctypes.POINTER(wintypes.DWORD)]
_powrprof.PowerReadDCValueIndex.restype = wintypes.DWORD
_powrprof.PowerWriteACValueIndex.argtypes = [
    wintypes.HKEY, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID),
    ctypes.POINTER(_GUID), wintypes.DWORD]
_powrprof.PowerWriteACValueIndex.restype = wintypes.DWORD
_powrprof.PowerWriteDCValueIndex.argtypes = [
    wintypes.HKEY, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID),
    ctypes.POINTER(_GUID), wintypes.DWORD]
_powrprof.PowerWriteDCValueIndex.restype = wintypes.DWORD


class ProcessorPowerPlan:
    """Lifts PROCTHROTTLEMAX to 100 % while active and restores it afterwards."""

    _BACKUP_NAME = "power_plan_backup.json"

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.engaged = False
        self.last_error = ""
        self._scheme: Optional[_GUID] = None
        self._saved: Optional[Tuple[int, int]] = None

    # ------------------------------------------------------------------ public
    def engage(self) -> bool:
        if not self.enabled or self.engaged:
            return self.engaged
        try:
            scheme = self._active_scheme()
            saved = (self._read_ac(scheme), self._read_dc(scheme))
            self._write_backup(scheme, saved)
            if saved[0] >= 100 and saved[1] >= 100:
                # Already unrestricted; remember that and skip the writes.
                self._scheme, self._saved = scheme, saved
                self.engaged = True
                return True
            self._write_ac(scheme, 100)
            self._write_dc(scheme, 100)
            self._apply(scheme)
            self._scheme, self._saved = scheme, saved
            self.engaged = True
            self.last_error = ""
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            self._clear_backup()
            return False

    def restore(self) -> None:
        if not self.engaged:
            return
        try:
            scheme = self._scheme or self._active_scheme()
            if self._saved is not None:
                ac, dc = self._saved
                self._write_ac(scheme, ac)
                self._write_dc(scheme, dc)
                self._apply(scheme)
        except Exception:  # noqa: BLE001
            pass
        self.engaged = False
        self._clear_backup()

    @classmethod
    def restore_stale_backup(cls) -> bool:
        """Restore a limit left behind by a previous crashed session."""
        path = cls._backup_path()
        if not os.path.isfile(path):
            return False
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            scheme = _GUID.from_buffer_copy(uuid.UUID(data["scheme"]).bytes_le)
            ac = int(data["ac"])
            dc = int(data["dc"])
            plan = cls(enabled=False)
            plan._write_ac(scheme, ac)
            plan._write_dc(scheme, dc)
            plan._apply(scheme)
            os.remove(path)
            return True
        except Exception:  # noqa: BLE001
            return False

    def saved_percent(self) -> Optional[int]:
        if self._saved is None:
            return None
        return self._saved[0]

    # ----------------------------------------------------------------- private
    @classmethod
    def _backup_path(cls) -> str:
        return os.path.join(app_data_dir(), cls._BACKUP_NAME)

    def _write_backup(self, scheme: _GUID, saved: Tuple[int, int]) -> None:
        try:
            raw = bytes(ctypes.string_at(ctypes.byref(scheme), ctypes.sizeof(_GUID)))
            payload = {"scheme": str(uuid.UUID(bytes_le=raw)),
                       "ac": int(saved[0]), "dc": int(saved[1])}
            with open(self._backup_path(), "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
        except Exception:  # noqa: BLE001
            pass

    def _clear_backup(self) -> None:
        try:
            os.remove(self._backup_path())
        except OSError:
            pass

    def _active_scheme(self) -> _GUID:
        ptr = ctypes.POINTER(_GUID)()
        if _powrprof.PowerGetActiveScheme(None, ctypes.byref(ptr)) != 0 or not ptr:
            raise OSError("PowerGetActiveScheme failed")
        scheme = _GUID.from_buffer_copy(ctypes.string_at(ptr, ctypes.sizeof(_GUID)))
        try:
            ctypes.windll.ole32.CoTaskMemFree(ptr)
        except Exception:  # noqa: BLE001
            pass
        return scheme

    def _read_ac(self, scheme: _GUID) -> int:
        value = wintypes.DWORD()
        if _powrprof.PowerReadACValueIndex(
                None, ctypes.byref(scheme), ctypes.byref(_SUB_PROCESSOR),
                ctypes.byref(_PROCTHROTTLEMAX), ctypes.byref(value)) != 0:
            raise OSError("PowerReadACValueIndex failed")
        return int(value.value)

    def _read_dc(self, scheme: _GUID) -> int:
        value = wintypes.DWORD()
        if _powrprof.PowerReadDCValueIndex(
                None, ctypes.byref(scheme), ctypes.byref(_SUB_PROCESSOR),
                ctypes.byref(_PROCTHROTTLEMAX), ctypes.byref(value)) != 0:
            raise OSError("PowerReadDCValueIndex failed")
        return int(value.value)

    def _write_ac(self, scheme: _GUID, value: int) -> None:
        _powrprof.PowerWriteACValueIndex(
            None, ctypes.byref(scheme), ctypes.byref(_SUB_PROCESSOR),
            ctypes.byref(_PROCTHROTTLEMAX), wintypes.DWORD(int(value)))

    def _write_dc(self, scheme: _GUID, value: int) -> None:
        _powrprof.PowerWriteDCValueIndex(
            None, ctypes.byref(scheme), ctypes.byref(_SUB_PROCESSOR),
            ctypes.byref(_PROCTHROTTLEMAX), wintypes.DWORD(int(value)))

    def _apply(self, scheme: _GUID) -> None:
        _powrprof.PowerSetActiveScheme(None, ctypes.byref(scheme))
