"""Logging configuration for Kabal.

Per PRD and Phase 4 requirements:
- Log file: logs/kabal.log
- Rotating file handler: ~5 MB max size, 3 backup files (logs/kabal.log.1, etc.).
- Safe helper to open the log folder on different OS environments.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

DEFAULT_LOG_DIR = Path("logs")
LOG_FILENAME = "kabal.log"
MAX_BYTES = 5 * 1024 * 1024  # 5 MB
BACKUP_COUNT = 3

_active_log_dir: Path | None = None
_configured_handler: RotatingFileHandler | None = None


def set_active_log_dir(log_dir: Path | str) -> Path:
    """Set the active log directory (e.g. for test sessions or custom locations)."""
    global _active_log_dir
    _active_log_dir = Path(log_dir).resolve()
    _active_log_dir.mkdir(parents=True, exist_ok=True)
    return _active_log_dir


def get_log_dir() -> Path:
    """Return the active log directory."""
    if _active_log_dir is not None:
        return _active_log_dir
    env_dir = os.environ.get("KABAL_LOG_DIR")
    if env_dir:
        p = Path(env_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p
    target_dir = DEFAULT_LOG_DIR.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def setup_logging(log_dir: Path | str | None = None) -> Path:
    """Configure rotating file handler and root logger.

    Returns the path to the active log file.
    """
    global _configured_handler, _active_log_dir
    if log_dir is not None:
        _active_log_dir = Path(log_dir).resolve()
        target_dir = _active_log_dir
    else:
        target_dir = get_log_dir()

    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = target_dir / LOG_FILENAME

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    # If handler is already pointing to this log_file, return it
    if _configured_handler is not None and Path(_configured_handler.baseFilename).resolve() == log_file:
        return log_file

    # Remove existing handler if switching directories
    if _configured_handler is not None:
        root_logger.removeHandler(_configured_handler)
        _configured_handler.close()
        _configured_handler = None

    # Also clean up any other RotatingFileHandlers attached previously
    for h in list(root_logger.handlers):
        if isinstance(h, RotatingFileHandler) and Path(h.baseFilename).resolve() != log_file:
            root_logger.removeHandler(h)
            h.close()

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)
    root_logger.addHandler(file_handler)
    _configured_handler = file_handler

    return log_file


def open_log_folder() -> bool:
    """Open the log folder in the native operating system file explorer.

    Returns True if launched successfully, False otherwise.
    """
    log_dir = get_log_dir()
    try:
        if sys.platform == "win32":
            os.startfile(log_dir)
            return True
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(log_dir)])
            return True
        else:
            subprocess.Popen(["xdg-open", str(log_dir)])
            return True
    except (OSError, RuntimeError) as e:
        logging.getLogger(__name__).warning("Could not open log folder: %s", e)
        return False
