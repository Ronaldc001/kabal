"""Native OS file dialogs and browser upload fallback for Kabal.

Per PRD Section 11 and Phase 4 specifications:
- Native OS dialogs (tkinter) run in a separate short-lived subprocess to avoid
  freezing or threading conflicts on Windows.
- Returns selected path(s) via stdout JSON; cancelling returns None or empty list cleanly.
- If running under GitHub Codespaces or headless Linux, falls back to browser upload.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class DialogError(Exception):
    """Raised when native OS dialog execution fails."""


DIALOG_RUNNER_SCRIPT = """
import io
import json
import sys

def main():
    try:
        # Enforce UTF-8 for stdin/stdout on Windows
        if sys.platform == "win32":
            sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
            sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)

        raw_in = sys.stdin.read()
        payload = json.loads(raw_in) if raw_in.strip() else {}
        dtype = payload.get("type")
        kwargs = payload.get("kwargs", {})

        if dtype == "open_file":
            res = filedialog.askopenfilename(**kwargs)
        elif dtype == "open_files":
            res = list(filedialog.askopenfilenames(**kwargs))
        elif dtype == "save_file":
            res = filedialog.asksaveasfilename(**kwargs)
        elif dtype == "directory":
            res = filedialog.askdirectory(**kwargs)
        else:
            res = None

        root.destroy()
        sys.stdout.write(json.dumps({"status": "ok", "result": res}))
        sys.stdout.flush()
    except Exception as exc:
        sys.stderr.write(f"Dialog error: {exc}")
        sys.stderr.flush()
        sys.exit(1)

if __name__ == "__main__":
    main()
"""


def is_codespaces() -> bool:
    """Return True if running inside a GitHub Codespace."""
    return os.environ.get("CODESPACES", "").lower() == "true"


def can_use_native_dialogs() -> bool:
    """Return True if native OS file dialogs can be displayed."""
    if is_codespaces():
        return False
    # On Windows and macOS, a GUI desktop is standard
    if sys.platform in ["win32", "darwin"]:
        return True
    # On Linux, verify DISPLAY or WAYLAND_DISPLAY is present
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


PROJECTS_DIR = Path("projects")


def get_projects_dir() -> Path:
    """Return projects directory inside the workspace, ensuring it exists."""
    env_dir = os.environ.get("KABAL_PROJECTS_DIR")
    if env_dir:
        p = Path(env_dir).resolve()
    else:
        p = PROJECTS_DIR.resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _run_tkinter_dialog_subprocess(dialog_type: str, kwargs: dict) -> Any:
    """Run tkinter filedialog in a short-lived subprocess and return decoded result.

    Instruments every step with INFO logs. A user cancellation logs
    'Dialog cancelled by user' and returns None (or [] for multi-file).
    Any empty or invalid result raises DialogError.
    """
    logger.info("Dialog subprocess started for dialog_type='%s', kwargs=%s", dialog_type, kwargs)
    try:
        payload = json.dumps({"type": dialog_type, "kwargs": kwargs})
        proc = subprocess.run(
            [sys.executable, "-u", "-c", DIALOG_RUNNER_SCRIPT],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except Exception as exc:
        err_msg = f"Failed to execute native dialog subprocess: {exc}"
        logger.error(err_msg)
        raise DialogError(err_msg) from exc

    logger.info("Dialog subprocess finished with returncode=%d", proc.returncode)
    logger.info("Dialog subprocess raw stdout received: %r", proc.stdout)

    if proc.returncode != 0:
        err_msg = f"Dialog subprocess failed with returncode {proc.returncode}: {proc.stderr.strip()}"
        logger.error(err_msg)
        raise DialogError(err_msg)

    out = proc.stdout.strip()
    if not out:
        err_msg = "Dialog subprocess returned empty stdout with returncode 0"
        logger.error(err_msg)
        raise DialogError(err_msg)

    try:
        decoded = json.loads(out)
    except json.JSONDecodeError as exc:
        err_msg = f"Failed to parse JSON from dialog subprocess stdout: {exc} (raw: {out!r})"
        logger.error(err_msg)
        raise DialogError(err_msg) from exc

    logger.info("Dialog JSON parsed: %r", decoded)
    if isinstance(decoded, dict):
        res = decoded.get("result")
    else:
        res = decoded

    # Handle user cancellation: empty string or empty list from tkinter means cancel
    if res is None or res == "" or res == []:
        logger.info("Dialog cancelled by user (dialog_type='%s')", dialog_type)
        return [] if dialog_type == "open_files" else None

    return res


def ask_open_project_file() -> Path | None:
    """Show native dialog to select a Kabal .batdb project file."""
    if not can_use_native_dialogs():
        return None
    res = _run_tkinter_dialog_subprocess(
        "open_file",
        {
            "title": "Open Kabal Project",
            "filetypes": [("Kabal Project", "*.batdb"), ("All Files", "*.*")],
        },
    )
    if not res:
        return None
    p = Path(res)
    logger.info("Path returned from dialog: %s", p)
    return p


def ask_new_project_file() -> Path | None:
    """Show native dialog to create a new Kabal .batdb project file."""
    if not can_use_native_dialogs():
        return None
    res = _run_tkinter_dialog_subprocess(
        "save_file",
        {
            "title": "New Kabal Project",
            "defaultextension": ".batdb",
            "filetypes": [("Kabal Project", "*.batdb")],
        },
    )
    if not res:
        return None
    p = Path(res)
    logger.info("Path returned from dialog: %s", p)
    return p


def ask_save_project_copy() -> Path | None:
    """Show native dialog to save a copy of the project as a new .batdb file."""
    if not can_use_native_dialogs():
        return None
    res = _run_tkinter_dialog_subprocess(
        "save_file",
        {
            "title": "Save Project Copy As...",
            "defaultextension": ".batdb",
            "filetypes": [("Kabal Project", "*.batdb")],
        },
    )
    if not res:
        return None
    p = Path(res)
    logger.info("Path returned from dialog: %s", p)
    return p


def ask_import_files() -> list[Path]:
    """Show native multi-file dialog to select cycling and electrochemical data files."""
    if not can_use_native_dialogs():
        return []
    res = _run_tkinter_dialog_subprocess(
        "open_files",
        {
            "title": "Import Battery Data Files",
            "filetypes": [
                ("Battery Data Files", "*.mpt;*.mpr;*.txt;*.csv"),
                ("BioLogic MPT", "*.mpt"),
                ("BioLogic MPR", "*.mpr"),
                ("Text / CSV", "*.txt;*.csv"),
                ("All Files", "*.*"),
            ],
        },
    )
    if not res:
        return []
    paths = [Path(p) for p in res if p]
    logger.info("%d paths returned from dialog: %s", len(paths), [str(p) for p in paths])
    return paths


def ask_import_xrd_files() -> list[Path]:
    """Show native multi-file dialog to select XRD patterns (STOE .raw, ASCII, PANalytical .xrdml)."""
    if not can_use_native_dialogs():
        return []
    res = _run_tkinter_dialog_subprocess(
        "open_files",
        {
            "title": "Import XRD Scans",
            "filetypes": [
                ("XRD patterns", "*.raw;*.xy;*.dat;*.xye;*.txt;*.csv;*.xrdml"),
                ("STOE WinXPOW", "*.raw"),
                ("ASCII patterns", "*.xy;*.dat;*.xye;*.txt;*.csv"),
                ("PANalytical", "*.xrdml"),
                ("All Files", "*.*"),
            ],
        },
    )
    if not res:
        return []
    return [Path(p) for p in res if p]


def ask_import_folder() -> list[Path] | None:
    """Show native directory dialog and collect all supported data files in that folder.

    Returns:
        List of discovered file paths, or None if the dialog was cancelled by the user.
    """
    if not can_use_native_dialogs():
        return None
    res = _run_tkinter_dialog_subprocess(
        "directory",
        {"title": "Import All Files from Folder"},
    )
    if res is None:
        return None

    folder = Path(res)
    logger.info("Path returned from dialog: %s", folder)
    if not folder.is_dir():
        err_msg = f"Selected path is not a directory: '{folder}'"
        logger.error(err_msg)
        raise DialogError(err_msg)

    supported_exts = {".mpt", ".mpr", ".txt", ".csv"}
    found_files: list[Path] = []
    ext_counts: dict[str, int] = {}
    for root, _, files in os.walk(folder):
        for f in files:
            p = Path(root) / f
            ext = p.suffix.lower()
            if ext in supported_exts:
                found_files.append(p)
                ext_counts[ext] = ext_counts.get(ext, 0) + 1

    found_files.sort()
    logger.info(
        "Files discovered in folder '%s': %d total files (by extension: %s)",
        folder,
        len(found_files),
        ext_counts,
    )
    if not found_files:
        logger.warning(
            "No supported battery data files (.mpt, .mpr, .txt, .csv) discovered in folder: %s",
            folder,
        )
    return found_files
