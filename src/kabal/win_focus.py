"""Windows window focus helpers for the native file dialogs (ctypes only, no Panel, no tkinter).

The file dialogs run in a short-lived subprocess (``kabal.ui.dialogs``). Without care, Windows gives the focus to whatever window was
in front before the dialog when it closes, so the Kabal window drops behind another program. These helpers find the Kabal app window
by its title (so the dialog can be owned by it) and bring it back to the foreground after the dialog closes. This module is imported by
the dialog subprocess too, so it must stay light (standard library only). On other platforms every function is a harmless no-op.
"""

from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)

#: title of the Kabal page (``ui/app.py`` template); a browser may append its own name (" - Microsoft Edge"), so match the prefix
KABAL_WINDOW_TITLE = "Kabal — Straight to the insight"

_SW_RESTORE = 9


def is_kabal_title(title: str | None) -> bool:
    """True when ``title`` is the Kabal window's title (the page title, optionally followed by the browser's name)."""
    return bool(title) and title.strip().startswith(KABAL_WINDOW_TITLE)


def _user32():
    """A private user32 handle with 64-bit-safe signatures (does not change ``ctypes.windll.user32`` for other code)."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    hwnd = wintypes.HWND
    u.GetForegroundWindow.restype = hwnd
    u.GetForegroundWindow.argtypes = []
    u.GetWindowTextLengthW.argtypes = [hwnd]
    u.GetWindowTextW.argtypes = [hwnd, wintypes.LPWSTR, ctypes.c_int]
    u.IsWindowVisible.argtypes = [hwnd]
    u.IsWindow.argtypes = [hwnd]
    u.IsIconic.argtypes = [hwnd]
    u.ShowWindow.argtypes = [hwnd, ctypes.c_int]
    u.BringWindowToTop.argtypes = [hwnd]
    u.SetForegroundWindow.argtypes = [hwnd]
    u.GetWindowThreadProcessId.argtypes = [hwnd, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    u.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    return u


def window_title(hwnd: int | None) -> str:
    """The title of window ``hwnd`` ("" when it has none or is not a window)."""
    if sys.platform != "win32" or not hwnd:
        return ""
    import ctypes

    u = _user32()
    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def foreground_window() -> int | None:
    """Handle of the window that has the focus now (Windows only)."""
    if sys.platform != "win32":
        return None
    try:
        return int(_user32().GetForegroundWindow() or 0) or None
    except Exception:
        logger.debug("GetForegroundWindow failed", exc_info=True)
        return None


def find_kabal_window() -> int | None:
    """The Kabal app window: the foreground window when it is Kabal, else the top-most visible window with the Kabal title."""
    if sys.platform != "win32":
        return None
    fg = foreground_window()
    if fg and is_kabal_title(window_title(fg)):
        return fg
    import ctypes
    from ctypes import wintypes

    u = _user32()
    found: list[int] = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _lparam):
        if hwnd and u.IsWindowVisible(hwnd) and is_kabal_title(window_title(hwnd)):
            found.append(int(hwnd))
            return False  # EnumWindows goes top to bottom in z-order: the first match is the front-most Kabal window
        return True

    u.EnumWindows.argtypes = [proc_type, wintypes.LPARAM]
    u.EnumWindows(proc_type(visit), 0)
    return found[0] if found else None


def dialog_owner() -> int | None:
    """The window that should own a file dialog: the Kabal window when it can be found, else the current foreground window."""
    try:
        return find_kabal_window() or foreground_window()
    except Exception:
        logger.debug("finding the Kabal window failed", exc_info=True)
        return foreground_window()


def allow_foreground_for(hwnd: int | None) -> None:
    """Let the process that owns ``hwnd`` take the foreground (AllowSetForegroundWindow); call while this process has it."""
    if sys.platform != "win32" or not hwnd:
        return
    from ctypes import wintypes

    u = _user32()
    pid = wintypes.DWORD(0)
    import ctypes

    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value:
        u.AllowSetForegroundWindow(pid.value)


def bring_to_foreground(hwnd: int | None) -> bool:
    """Restore ``hwnd`` if minimised and make it the foreground window. Returns True when it is the foreground window afterwards.

    Joins the input queue of the current foreground thread for the call (AttachThreadInput), which lets a process that just owned a
    dialog hand the focus back to the window it belongs to."""
    if sys.platform != "win32" or not hwnd:
        return False
    import ctypes

    u = _user32()
    if not u.IsWindow(hwnd):
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, _SW_RESTORE)
    fg = u.GetForegroundWindow()
    fg_thread = u.GetWindowThreadProcessId(fg, None) if fg else 0
    me = kernel32.GetCurrentThreadId()
    attached = bool(fg_thread and fg_thread != me and u.AttachThreadInput(me, fg_thread, True))
    try:
        allow_foreground_for(hwnd)
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
    finally:
        if attached:
            u.AttachThreadInput(me, fg_thread, False)
    return int(u.GetForegroundWindow() or 0) == int(hwnd)
