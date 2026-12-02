"""Entry point: python main.py"""

from __future__ import annotations

import ctypes
import multiprocessing
import sys
import tkinter as tk
from ctypes import wintypes

from app.config import Config
from app.gui.main_window import RadiatorApp
from app.logging_setup import get_logger, setup_logging


_MUTEX_NAME = "PCasRadiator_SingleInstance"
_mutex_handle = None


def _already_running() -> bool:
    """Best-effort single-instance guard (two instances would fight over the bridge)."""
    global _mutex_handle
    if sys.platform != "win32":
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL,
                                          wintypes.LPCWSTR]
        _mutex_handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    except Exception:  # noqa: BLE001
        return False


def _message(text: str, title: str = "PC as Radiator") -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x00000040)
    except Exception:  # noqa: BLE001
        print(text)


def main() -> None:
    multiprocessing.freeze_support()  # required for spawned CPU heater workers on Windows

    if _already_running():
        _message("PC as Radiator уже запущен.\n\n"
                 "Найдите окно программы на панели задач — второй экземпляр "
                 "мешал бы первому управлять датчиками и кулерами.")
        return

    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass

    config = Config.load()
    setup_logging(config)
    log = get_logger()
    log.info("Запуск GUI")

    root = tk.Tk()
    RadiatorApp(root, config)
    root.mainloop()


if __name__ == "__main__":
    main()
