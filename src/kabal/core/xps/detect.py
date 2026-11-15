"""Recognise XPS files by CONTENT, never by extension (Phase 14a)."""

from __future__ import annotations

from pathlib import Path

from kabal.core.xps.formats_phi import is_phi_file

HEAD_BYTES = 512


def detect_xps_format(path: str | Path) -> str | None:
    """``"phi"`` for a PHI MultiPak file (``.spe`` / ``.pro``), else ``None``. An unreadable file is ``None`` (the caller reports it)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(HEAD_BYTES)
    except OSError:
        return None
    return "phi" if is_phi_file(head) else None


def phi_file_type(path: str | Path) -> str | None:
    """The ``FileType`` of a PHI header (``SPECTRUM`` / ``DEPTHPRO`` / ...), read from the first lines only, or ``None``."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(HEAD_BYTES).decode("latin-1")
    except OSError:
        return None
    for line in head.splitlines():
        if line.startswith("FileType:"):
            return line.partition(":")[2].strip() or None
    return None


__all__ = ["detect_xps_format", "phi_file_type"]
