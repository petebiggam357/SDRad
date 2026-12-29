"""Rotating file + in-memory ring diagnostic logger for SDRad (0.0.1-alpha)."""

from __future__ import annotations

from collections import deque
from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import platform
import sys
import tempfile
import threading
from typing import Any

from sdrad import __version__


def get_log_dir() -> Path:
    """Return cross-platform writable log directory (~/.config/sdrad/logs or %APPDATA%\\sdrad\\logs)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        base = Path(xdg) / "sdrad" / "logs"
    elif os.name == "nt" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"]) / "sdrad" / "logs"
    else:
        base = Path.home() / ".config" / "sdrad" / "logs"
    try:
        base.mkdir(parents=True, exist_ok=True)
        probe = base / ".write_probe"
        probe.touch()
        probe.unlink(missing_ok=True)
        return base
    except OSError:
        fb = Path(tempfile.gettempdir()) / "sdrad-logs"
        fb.mkdir(parents=True, exist_ok=True)
        return fb


class _RingMemoryHandler(logging.Handler):
    def __init__(self, maxlen: int = 300) -> None:
        super().__init__()
        self._buf: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        entry = {
            "ts": datetime.fromtimestamp(record.created).strftime("%H:%M:%S.%f")[:-3],
            "level": record.levelname,
            "source": getattr(record, "source", record.name),
            "message": record.getMessage(),
        }
        with self._lock:
            self._buf.append(entry)

    def recent(self, limit: int = 120) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._buf)
        return items[-max(1, limit) :]

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()


_INIT_LOCK = threading.Lock()
_INITIALIZED = False
_LOG_FILE: Path = get_log_dir() / "sdrad.log"
_MEM_HANDLER = _RingMemoryHandler(maxlen=300)


def get_logger(name: str = "sdrad") -> logging.Logger:
    """Return a configured SDRad logger backed by a rotating log file and in-memory UI ring."""
    global _INITIALIZED, _LOG_FILE
    root = logging.getLogger("sdrad")
    with _INIT_LOCK:
        if not _INITIALIZED:
            root.setLevel(logging.INFO)
            root.propagate = False
            fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
            try:
                _LOG_FILE = get_log_dir() / "sdrad.log"
                fh = RotatingFileHandler(str(_LOG_FILE), maxBytes=2_000_000, backupCount=3, encoding="utf-8")
                fh.setFormatter(fmt)
                root.addHandler(fh)
            except OSError:
                pass
            _MEM_HANDLER.setFormatter(fmt)
            root.addHandler(_MEM_HANDLER)
            _INITIALIZED = True
            root.info(
                "SDRad v%s logger ready (%s %s, Python %s, log=%s)",
                __version__,
                platform.system(),
                platform.release(),
                sys.version.split()[0],
                _LOG_FILE,
            )
    return logging.getLogger(name)


def log_frontend_event(level: str, source: str, message: str) -> None:
    """Record a diagnostic or error event reported by Electron main/renderer."""
    logger = get_logger(f"sdrad.{source or 'ui'}")
    lvl = getattr(logging, str(level).upper(), logging.INFO)
    logger.log(lvl, "%s", str(message)[:1000], extra={"source": source or "ui"})


def get_recent_logs(limit: int = 120) -> list[dict[str, Any]]:
    get_logger("sdrad")
    return _MEM_HANDLER.recent(limit=limit)


def clear_recent_logs() -> None:
    _MEM_HANDLER.clear()


def get_log_file_path() -> Path:
    get_logger("sdrad")
    return _LOG_FILE
