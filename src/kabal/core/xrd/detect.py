"""Recognise XRD files by their CONTENT (magic bytes, XML root, numeric table), never by the extension (Phase 11b).

``.raw`` in particular is ambiguous (STOE WinXPOW, Bruker, other instruments), and the user's ASCII patterns come as ``.xy`` /
``.dat`` / ``.xye`` / ``.txt``. The electrochemistry formats (BioLogic ``.mpt`` / ``.mpr``, Maccor ``.txt``, column-mapped CSV) are
never claimed: they carry instrument headers or electrochemical column names and have more than three columns.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

STOE_MAGIC = b"RAW_1.06Powdat"
XRD_FORMATS = ("stoe_raw", "xrdml", "ascii")

#: Lines that mark a file as electrochemistry, not a diffraction pattern.
_ECHEM_MARKERS = re.compile(
    r"EC-Lab|Nb header lines|BIO-LOGIC|Maccor|Ewe/V|time/s|<I>/mA|\bI/mA\b|Voltage|Current|Cycle|\bfreq|Z/Ohm|Rec\t",
    re.IGNORECASE,
)
_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
_MIN_ROWS = 20
_MAX_LINES = 400
#: Largest median 2θ step (degrees) of a pattern; a time series sampled every second or two is not a diffraction pattern.
_MAX_MEDIAN_STEP = 1.0
_STEP_UNIFORMITY = 0.05  # relative spread of the step (the data of an XRD scan are on a regular grid)


def _numeric_row(line: str) -> list[float] | None:
    s = line.strip()
    if not s:
        return None
    if ";" in s:
        toks, comma = [t.strip() for t in s.split(";")], True
    elif "\t" in s:
        toks, comma = [t.strip() for t in s.split("\t")], "," in s and "." not in s
    elif "," in s and " " not in s:
        toks, comma = [t.strip() for t in s.split(",")], False
    else:
        toks, comma = s.split(), False
    toks = [t for t in toks if t != ""]
    if not 2 <= len(toks) <= 3:
        return None
    vals: list[float] = []
    for t in toks:
        tt = t.replace(",", ".") if comma else t
        if not _NUM.match(tt):
            return None
        vals.append(float(tt))
    return vals


def detect_xrd_format(path: str | Path) -> str | None:
    """``"stoe_raw"`` | ``"xrdml"`` | ``"ascii"`` when the CONTENT is an XRD pattern, otherwise ``None``."""
    p = Path(path)
    try:
        with open(p, "rb") as fh:
            head = fh.read(8192)
    except OSError:
        return None
    if head.startswith(STOE_MAGIC):
        return "stoe_raw"
    if b"\x00" in head:
        return None  # some other binary file (BioLogic .mpr, Bruker .raw, ...)
    stripped = head.lstrip()
    if stripped.startswith((b"<?xml", b"<xrdMeasurements")):
        return "xrdml" if b"xrdMeasurements" in head else None
    text = None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = p.read_text(encoding=enc)
            break
        except (UnicodeDecodeError, OSError):
            continue
    if text is None:
        return None
    rows: list[list[float]] = []
    ncols = 0
    for i, line in enumerate(text.splitlines()):
        if i >= _MAX_LINES:
            break
        if not line.strip():
            continue
        row = _numeric_row(line)
        if row is not None and ncols in (0, len(row)):
            ncols = len(row)
            rows.append(row)
        elif not rows:
            if _ECHEM_MARKERS.search(line):
                return None
        else:
            return None  # a text line after the table started: not a plain pattern
    if len(rows) < _MIN_ROWS:
        return None
    arr = np.asarray(rows, dtype=float)
    tt, y = arr[:, 0], arr[:, 1]
    steps = np.diff(tt)
    if np.any(steps <= 0) or tt[0] < 0 or tt[-1] > 180.0 or np.any(y < 0):
        return None
    med = float(np.median(steps))
    if med > _MAX_MEDIAN_STEP or float(np.max(np.abs(steps - med))) > _STEP_UNIFORMITY * med + 1e-9:
        return None
    return "ascii"


def is_xrd_file(path: str | Path) -> bool:
    return detect_xrd_format(path) is not None


__all__ = ["STOE_MAGIC", "XRD_FORMATS", "detect_xrd_format", "is_xrd_file"]
