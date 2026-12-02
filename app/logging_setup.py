"""Logging setup: rotating file log plus an in-memory ring buffer for the GUI."""

from __future__ import annotations

import logging
import os
from collections import deque
from logging.handlers import RotatingFileHandler
from typing import Deque, List, Tuple

from .config import Config, app_data_dir

LOGGER_NAME = "radiator"

_memory_handler: "_MemoryHandler | None" = None
_configured = False


class _MemoryHandler(logging.Handler):
    def __init__(self, capacity: int = 300) -> None:
        super().__init__()
        self.records: Deque[logging.LogRecord] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def snapshot(self, limit: int = 200) -> List[Tuple[str, str, str]]:
        out = []
        for rec in list(self.records)[-limit:]:
            out.append((rec.asctime, rec.levelname, rec.getMessage()))
        return out


def setup_logging(config: Config) -> logging.Logger:
    global _memory_handler, _configured
    logger = logging.getLogger(LOGGER_NAME)
    if _configured:
        return logger

    logger.setLevel(getattr(logging, config.log_level.upper(), logging.INFO))
    logger.propagate = False

    fmt = logging.Formatter(
        fmt="%(asctime)s [%(levelname)-7s] %(message)s", datefmt="%H:%M:%S"
    )

    _memory_handler = _MemoryHandler(capacity=400)
    _memory_handler.setFormatter(fmt)
    logger.addHandler(_memory_handler)

    if config.log_to_file:
        try:
            path = os.path.join(app_data_dir(), "radiator.log")
            fh = RotatingFileHandler(path, maxBytes=512 * 1024, backupCount=3, encoding="utf-8")
            fh.setFormatter(logging.Formatter(
                fmt="%(asctime)s [%(levelname)-7s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            ))
            logger.addHandler(fh)
        except OSError:
            pass

    _configured = True
    return logger


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def recent_logs(limit: int = 200) -> List[Tuple[str, str, str]]:
    if _memory_handler is None:
        return []
    return _memory_handler.snapshot(limit)
