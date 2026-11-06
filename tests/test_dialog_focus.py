"""The native file dialogs give the focus back to the Kabal window when they close (OK or Cancel).

Unit tests (every platform) check the title match, the owner passed to the dialog process and the fallback from the app process.
The ``desktop`` tests (Windows only, excluded by default: ``uv run pytest -m desktop``) open real windows: a stand-in "Kabal" window
with the real title and another program's window, then a real tkinter file dialog that is cancelled by a message; they check that the
dialog is in front while open and that Kabal, not the other window, is in front after it closes. They need an idle, unlocked desktop:
a program that keeps taking the focus (a full-screen game, a remote session) makes them fail or skip.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from kabal import win_focus
from kabal.ui import dialogs


def test_kabal_title_match():
    assert win_focus.is_kabal_title("Kabal — Straight to the insight")
    assert win_focus.is_kabal_title("Kabal — Straight to the insight - Microsoft Edge")
    assert not win_focus.is_kabal_title("Kabal")
    assert not win_focus.is_kabal_title("Notepad")
    assert not win_focus.is_kabal_title("")
    assert not win_focus.is_kabal_title(None)


def _fake_run(result: dict):
    def run(cmd, input, **kwargs):
        run.payload = json.loads(input)
        return SimpleNamespace(returncode=0, stdout=json.dumps(result), stderr="")

    return run


def test_owner_is_the_kabal_window_and_sent_to_the_dialog_process():
    fake = _fake_run({"status": "ok", "result": "", "focus_restored": True})
    with patch.object(dialogs, "dialog_owner", return_value=4242), patch.object(dialogs.subprocess, "run", fake), patch.object(
        dialogs, "bring_to_foreground"
    ) as again:
        assert dialogs._run_tkinter_dialog_subprocess("open_file", {"title": "t"}) is None
    assert fake.payload["owner"] == 4242
    again.assert_not_called()  # the dialog process restored the focus itself


def test_app_process_retries_when_the_dialog_process_could_not_restore():
    fake = _fake_run({"status": "ok", "result": "C:/x.batdb", "focus_restored": False})
    with patch.object(dialogs, "dialog_owner", return_value=4242), patch.object(dialogs.subprocess, "run", fake), patch.object(
        dialogs, "bring_to_foreground", return_value=True
    ) as again:
        assert dialogs._run_tkinter_dialog_subprocess("open_file", {"title": "t"}) == "C:/x.batdb"
    again.assert_called_once_with(4242)


def test_dialog_lock_still_refuses_a_second_dialog():
    """Round-4 protection: a second dialog is refused while one is open (never stacked behind the first)."""
    assert dialogs._DIALOG_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(dialogs.DialogBusyError):
            dialogs._run_tkinter_dialog_subprocess("open_file", {"title": "t"})
    finally:
        dialogs._DIALOG_LOCK.release()


# ---------------------------------------------------------------------------------------------------------------- desktop (real windows)

_WINDOWS_HELPER = r"""
import sys, tkinter as tk
other = tk.Tk(); other.title("Kabal test - other program"); other.geometry("420x200+80+80")
kabal = tk.Toplevel(other); kabal.title(sys.argv[1]); kabal.geometry("420x200+160+160")
def front():
    kabal.lift(); kabal.focus_force()
    print("ready", flush=True)
other.after(400, front)
other.after(30000, other.destroy)
other.mainloop()
"""


def _find_window(title: str, cls: str | None = None, timeout: float = 10.0) -> int | None:
    import ctypes
    from ctypes import wintypes

    u = win_focus._user32()
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found: list[int] = []

    def visit(hwnd, _l):
        if win_focus.window_title(hwnd) == title and u.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(hwnd, buf, 64)
            if cls is None or buf.value == cls:
                found.append(int(hwnd))
                return False
        return True

    u.EnumWindows.argtypes = [proc_type, wintypes.LPARAM]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        found.clear()
        u.EnumWindows(proc_type(visit), 0)
        if found:
            return found[0]
        time.sleep(0.1)
    return None


def _user_input() -> None:
    """Press and release F24 (no key on a real keyboard, so no program reacts to it): synthesized input clears the foreground lock."""
    import ctypes

    user32 = ctypes.WinDLL("user32")
    user32.keybd_event(0x87, 0, 0, 0)
    user32.keybd_event(0x87, 0, 2, 0)  # KEYEVENTF_KEYUP
    time.sleep(0.05)


def _cancel(hwnd: int) -> None:
    from ctypes import wintypes

    u = win_focus._user32()
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.PostMessageW(hwnd, 0x0111, 2, 0)  # WM_COMMAND, IDCANCEL: the Cancel button


@pytest.mark.desktop
@pytest.mark.skipif(sys.platform != "win32", reason="Windows focus rules")
@pytest.mark.parametrize(
    ("ask", "dialog_title"),
    [
        (dialogs.ask_open_project_file, "Open Kabal Project"),
        (dialogs.ask_new_project_file, "New Kabal Project"),
        (dialogs.ask_save_project_copy, "Save Project Copy As..."),
        (dialogs.ask_import_files, "Import Data Files"),
        (dialogs.ask_import_folder, "Import All Files from Folder"),
    ],
)
def test_kabal_window_is_in_front_after_cancel(ask, dialog_title):
    helper = subprocess.Popen(
        [sys.executable, "-c", _WINDOWS_HELPER, win_focus.KABAL_WINDOW_TITLE], stdout=subprocess.PIPE, text=True
    )
    try:
        assert helper.stdout.readline().strip() == "ready"
        kabal = _find_window(win_focus.KABAL_WINDOW_TITLE)
        other = _find_window("Kabal test - other program")
        assert kabal and other
        _user_input()  # stands in for the user's click on Kabal (Windows lets the process with the last input take the foreground)
        win_focus.bring_to_foreground(kabal)
        fg0 = win_focus.foreground_window()
        if fg0 != kabal:
            why = "no foreground window: the desktop is locked or asleep" if fg0 is None else "foreground lock"
            pytest.skip(f"Windows did not let the test put the stand-in Kabal window in front ({why})")
        assert win_focus.find_kabal_window() == kabal

        out: dict = {}
        worker = threading.Thread(target=lambda: out.setdefault("res", ask()), daemon=True)
        worker.start()
        dlg = _find_window(dialog_title, timeout=15.0)
        assert dlg, f"dialog '{dialog_title}' did not appear"
        time.sleep(0.5)
        # round-4 protection: the dialog is never hidden behind other windows
        assert win_focus.foreground_window() == dlg, win_focus.window_title(win_focus.foreground_window())
        _cancel(dlg)
        worker.join(15)
        assert not worker.is_alive()
        assert out["res"] in (None, [])
        time.sleep(0.3)
        fg = win_focus.foreground_window()
        assert fg == kabal, f"in front after the dialog: {win_focus.window_title(fg)!r}"
    finally:
        # never leave a real dialog open on the desktop (it would also block the next dialog: one at a time)
        leftover = _find_window(dialog_title, timeout=0.5)
        if leftover:
            _cancel(leftover)
        helper.kill()
        helper.wait(5)
