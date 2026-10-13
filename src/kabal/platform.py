"""Platform-specific utilities for Kabal."""

from __future__ import annotations

import logging
import sys

logger = logging.getLogger("kabal.platform")


def disable_windows_quick_edit() -> bool:
    """Disable Windows console QuickEdit mode for this process.

    On Windows, selecting text in the PowerShell/cmd console enters QuickEdit mode,
    which pauses all threads of the process until the user presses Enter or cancels selection.
    This function clears ENABLE_QUICK_EDIT_MODE while preserving ENABLE_EXTENDED_FLAGS.
    Wraps in try/except so it never breaks startup; logs the result.
    Does not modify any system setting outside this process.
    """
    if sys.platform != "win32":
        return False

    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        # STD_INPUT_HANDLE = -10
        h_stdin = kernel32.GetStdHandle(-10)
        if not h_stdin or h_stdin == -1:
            logger.debug("Console input handle not available (-10)")
            return False

        mode = wintypes.DWORD()
        if not kernel32.GetConsoleMode(h_stdin, ctypes.byref(mode)):
            err = kernel32.GetLastError()
            logger.debug(
                "GetConsoleMode returned 0 (code %s); stdin likely redirected or non-interactive",
                err,
            )
            return False

        ENABLE_QUICK_EDIT_MODE = 0x0040
        ENABLE_EXTENDED_FLAGS = 0x0080

        new_mode = (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
        if not kernel32.SetConsoleMode(h_stdin, new_mode):
            err = kernel32.GetLastError()
            logger.warning("SetConsoleMode failed to disable QuickEdit (code %s)", err)
            return False

        logger.info(
            "Windows console QuickEdit mode disabled for this process (mode was 0x%04x, now 0x%04x)",
            mode.value,
            new_mode,
        )
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not disable console QuickEdit mode: %s", e)
        return False
