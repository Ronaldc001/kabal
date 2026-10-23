"""Logging configuration for Kabal.

Per PRD and Phase 4 requirements:
- Log file: logs/kabal.log
- Rotating file handler: ~5 MB max size, 3 backup files (logs/kabal.log.1, etc.).
- Safe helper to open the log folder on different OS environments.
"""

from __future__ import annotations

import functools
import logging
import os
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

LOG_FILENAME = "kabal.log"
MAX_BYTES = 5 * 1024 * 1024  # 5 MB
BACKUP_COUNT = 3

_active_log_dir: Path | None = None
_configured_handler: RotatingFileHandler | None = None
_instrumentation_installed = False


def get_user_app_data_dir() -> Path:
    """Return platform-specific user application data directory."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / "kabal"
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "kabal"
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
        return base / "kabal"


def set_active_log_dir(log_dir: Path | str) -> Path:
    """Set the active log directory (e.g. for test sessions or custom locations)."""
    global _active_log_dir
    _active_log_dir = Path(log_dir).resolve()
    _active_log_dir.mkdir(parents=True, exist_ok=True)
    return _active_log_dir


def get_log_dir() -> Path:
    """Return the active log directory (defaults to user app data dir)."""
    if _active_log_dir is not None:
        return _active_log_dir
    env_dir = os.environ.get("KABAL_LOG_DIR")
    if env_dir:
        p = Path(env_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p
    target_dir = get_user_app_data_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def _install_exception_hooks() -> None:
    """Install hooks to catch and log uncaught exceptions in main thread and background threads."""
    logger = logging.getLogger("kabal.uncaught")

    def _main_excepthook(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        logger.critical(
            "Uncaught exception on main thread:",
            exc_info=(exc_type, exc_value, exc_traceback),
        )

    sys.excepthook = _main_excepthook

    def _thread_excepthook(args: threading.ExceptHookArgs):
        logger.critical(
            "Uncaught exception in thread %s:",
            getattr(args.thread, "name", "unknown"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    threading.excepthook = _thread_excepthook


def _install_websocket_close_tracker() -> None:
    """Hook Bokeh WSHandler.on_close to record websocket close events with code and reason."""
    try:
        import bokeh.server.views.ws as ws_module

        if getattr(ws_module.WSHandler, "_kabal_tracked", False):
            return

        orig_on_close = ws_module.WSHandler.on_close

        @functools.wraps(orig_on_close)
        def tracked_on_close(self):
            code = getattr(self, "close_code", None)
            reason = getattr(self, "close_reason", None)
            remote = getattr(getattr(self, "request", None), "remote_ip", "unknown")
            logging.getLogger("kabal.websocket").warning(
                "WebSocket connection closed: code=%s, reason=%r, client_ip=%s",
                code,
                reason,
                remote,
            )
            return orig_on_close(self)

        ws_module.WSHandler.on_close = tracked_on_close
        ws_module.WSHandler._kabal_tracked = True
    except Exception as e:  # noqa: BLE001
        logging.getLogger("kabal.logging").debug("Could not patch WSHandler.on_close: %s", e)


def _install_ioloop_timing() -> None:
    """Hook Tornado IOLoop._run_callback to measure execution time on main thread (> 1 s logged)."""
    try:
        import tornado.ioloop

        if getattr(tornado.ioloop.IOLoop, "_kabal_timed", False):
            return

        orig_run_callback = tornado.ioloop.IOLoop._run_callback

        @functools.wraps(orig_run_callback)
        def timed_run_callback(self, callback):
            t0 = time.perf_counter()
            try:
                return orig_run_callback(self, callback)
            finally:
                elapsed = time.perf_counter() - t0
                if elapsed > 1.0:
                    cb_name = getattr(
                        callback,
                        "__qualname__",
                        getattr(callback, "__name__", repr(callback)),
                    )
                    logging.getLogger("kabal.perf").warning(
                        "Main thread callback [%s] took %.3f s (> 1.0 s threshold)",
                        cb_name,
                        elapsed,
                    )

        tornado.ioloop.IOLoop._run_callback = timed_run_callback
        tornado.ioloop.IOLoop._kabal_timed = True
    except Exception as e:  # noqa: BLE001
        logging.getLogger("kabal.logging").debug("Could not patch IOLoop._run_callback: %s", e)


def log_plotly_figure_metrics(fig: Any, figure_name: str = "") -> None:
    """Log the serialized size in bytes and points per trace for a Plotly figure (DEBUG level only).

    Measuring the size serialises the whole figure (a deep copy of every trace), which cost about a tenth of opening an
    experiment: nothing is computed unless the ``kabal.figure`` logger is at DEBUG.
    """
    fig_logger = logging.getLogger("kabal.figure")
    if fig is None or not fig_logger.isEnabledFor(logging.DEBUG):
        return
    try:
        pts_per_trace: list[int] = []
        for tr in getattr(fig, "data", []):
            n = 0
            if hasattr(tr, "x") and tr.x is not None:
                n = len(tr.x)
            elif hasattr(tr, "y") and tr.y is not None:
                n = len(tr.y)
            pts_per_trace.append(n)

        total_pts = sum(pts_per_trace)
        if hasattr(fig, "to_json"):
            json_str = fig.to_json()
            size_bytes = len(json_str.encode("utf-8"))
        else:
            size_bytes = 0

        detail_pts = (
            pts_per_trace
            if len(pts_per_trace) <= 12
            else pts_per_trace[:10] + ["..."]
        )
        fig_logger.debug(
            "Plotly figure [%s]: serialized size %d bytes (%.2f MB), %d traces, total %d points, points/trace: %s",
            figure_name or "unnamed",
            size_bytes,
            size_bytes / (1024 * 1024),
            len(pts_per_trace),
            total_pts,
            detail_pts,
        )
    except Exception as e:  # noqa: BLE001
        logging.getLogger("kabal.figure").debug("Could not measure figure: %s", e)


def setup_logging(log_dir: Path | str | None = None) -> Path:
    """Configure rotating file handler, root logger, and diagnostic tracking.

    Returns the path to the active log file.
    """
    global _configured_handler, _active_log_dir, _instrumentation_installed
    if log_dir is not None:
        _active_log_dir = Path(log_dir).resolve()
        target_dir = _active_log_dir
    else:
        target_dir = get_log_dir()

    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = target_dir / LOG_FILENAME

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    # Ensure tornado and bokeh loggers propagate to root
    for name in ("tornado.access", "tornado.application", "tornado.general", "bokeh", "bokeh.server"):
        logging.getLogger(name).setLevel(logging.INFO)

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
        "%(asctime)s [%(levelname)s] [%(threadName)s] %(name)s: %(message)s"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)
    root_logger.addHandler(file_handler)
    _configured_handler = file_handler

    if not _instrumentation_installed:
        _install_exception_hooks()
        _install_websocket_close_tracker()
        _install_ioloop_timing()
        start_ioloop_heartbeat()
        _instrumentation_installed = True

    return log_file


_HEARTBEAT_CALLBACK = None


def start_ioloop_heartbeat(interval_sec: float = 10.0) -> None:
    """Start a periodic heartbeat on Tornado IOLoop logging timestamp every 10 s.

    A gap > 15 s between consecutive heartbeats proves the process itself was frozen
    (e.g. OS sleep, suspension, or console block).
    """
    global _HEARTBEAT_CALLBACK
    try:
        import tornado.ioloop

        if _HEARTBEAT_CALLBACK is not None:
            return

        logger = logging.getLogger("kabal.heartbeat")

        def _beat() -> None:
            logger.info("heartbeat")

        _HEARTBEAT_CALLBACK = tornado.ioloop.PeriodicCallback(_beat, int(interval_sec * 1000))
        _HEARTBEAT_CALLBACK.start()
        logger.debug("IOLoop heartbeat scheduled (every %.1f s)", interval_sec)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("kabal.logging").debug("Could not start IOLoop heartbeat: %s", e)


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
