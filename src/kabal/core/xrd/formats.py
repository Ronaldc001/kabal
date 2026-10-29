"""Readers for XRD files: STOE WinXPOW ``.raw``, generic ASCII (``.xy .dat .xye .txt .csv``) and PANalytical ``.xrdml``.

Never guesses a format: a file that does not look like what its reader expects raises :class:`XrdParseError` saying what was
found. The STOE layout below was validated point by point against ASCII exports of the same scans (see
``docs/phase_11_xrd_design.md`` section 2); fields whose meaning is not verified are kept in ``meta`` but never used.
"""

from __future__ import annotations

import hashlib
import re
import struct
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import numpy as np

from kabal.core.xrd.model import RADIATIONS, ParsedScan, Wavelength, XrdParseError

XRD_EXTENSIONS = (".raw", ".xy", ".dat", ".xye", ".txt", ".csv", ".xrdml")

STOE_MAGIC = b"RAW_1.06Powdat"
_STOE_DATA_OFFSET = 2560  # int32 counts
_STOE_RANGE_OFFSETS = (2092, 2100, 2108)  # float32 2θ start, end, step (8 bytes apart)
_STOE_WL_OFFSET = 322  # float32 Kα1, Kα2 at 322, 326
_STOE_TIME_OFFSETS = (2048, 2064)  # start / end text "dd-Mon-yy HH:MM"
_MONTHS = {
    m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)
}


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sniff_xrd_format(path: str | Path) -> str | None:
    """ "stoe_raw" | "xrdml" | "ascii" for a file whose CONTENT is an XRD pattern, otherwise ``None`` (never decided by the extension)."""
    from kabal.core.xrd.detect import detect_xrd_format

    return detect_xrd_format(path)


def parse_xrd_file(path: str | Path) -> ParsedScan:
    """Read an XRD file (format detected from its content) and stamp the file name and sha256."""
    p = Path(path)
    if not p.is_file():
        raise XrdParseError(f"File not found: {p}")
    fmt = sniff_xrd_format(p)
    if fmt is None and _looks_like_text(p):
        fmt = "ascii"  # a text file that is not a clean pattern: the ASCII reader says exactly what is wrong with it
    if fmt == "stoe_raw":
        scan = parse_stoe_raw(p)
    elif fmt == "xrdml":
        scan = parse_xrdml(p)
    elif fmt == "ascii":
        scan = parse_ascii(p)
    else:
        raise XrdParseError(
            f"'{p.name}' is not a supported XRD file. Supported: STOE WinXPOW .raw (RAW_1.06), PANalytical .xrdml, "
            "and ASCII with 2θ and intensity columns (.xy, .dat, .xye, .txt, .csv)."
        )
    scan.source_filename = p.name
    scan.file_hash = file_sha256(p)
    _check_pattern(scan)
    return scan


def _looks_like_text(p: Path) -> bool:
    try:
        with open(p, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return False
    return b"\x00" not in head and not head.startswith(b"<")


def _check_pattern(scan: ParsedScan) -> None:
    if scan.two_theta.size < 3:
        raise XrdParseError(f"'{scan.source_filename}' has fewer than 3 data points.")
    if scan.two_theta.shape != scan.intensity.shape:
        raise XrdParseError("2θ and intensity have different lengths.")
    if not np.all(np.isfinite(scan.two_theta)) or not np.all(np.isfinite(scan.intensity)):
        raise XrdParseError(f"'{scan.source_filename}' contains non-numeric or infinite values.")
    if np.any(np.diff(scan.two_theta) <= 0):
        raise XrdParseError(f"The 2θ column of '{scan.source_filename}' is not strictly increasing.")


# --------------------------------------------------------------------------------------------------------- STOE .raw


def _stoe_time(b: bytes, offset: int) -> str | None:
    raw = b[offset : offset + 16].split(b"\x00")[0].decode("latin1", "replace").strip()
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{2}) (\d{1,2}):(\d{2})", raw)
    if not m or m.group(2).capitalize() not in _MONTHS:
        return None
    try:
        return datetime(  # noqa: DTZ001 - instrument local time, no zone is recorded
            2000 + int(m.group(3)),
            _MONTHS[m.group(2).capitalize()],
            int(m.group(1)),
            int(m.group(4)),
            int(m.group(5)),
            tzinfo=None,
        ).isoformat()
    except ValueError:
        return None


def parse_stoe_raw(path: str | Path) -> ParsedScan:
    """STOE WinXPOW ``RAW_1.06Powdat`` (layout in the module docstring). Raises with the reason when the layout is not met."""
    p = Path(path)
    b = p.read_bytes()
    if not b.startswith(STOE_MAGIC):
        raise XrdParseError(f"'{p.name}' is not a STOE RAW_1.06 file; export it as ASCII (.xy) from WinXPOW.")
    if len(b) < _STOE_DATA_OFFSET + 8:
        raise XrdParseError(
            f"'{p.name}' is too short for the STOE RAW_1.06 layout; export it as ASCII (.xy) from WinXPOW."
        )
    start, end, step = (struct.unpack_from("<f", b, o)[0] for o in _STOE_RANGE_OFFSETS)
    if not (step > 0 and end > start):
        raise XrdParseError(
            f"'{p.name}': 2θ range/step ({start}, {end}, {step}) is not valid; export it as ASCII (.xy)."
        )
    n_float = (end - start) / step + 1
    n = round(n_float)
    if abs(n_float - n) > 0.01 or n < 3:
        raise XrdParseError(
            f"'{p.name}': the point count from the 2θ range ({n_float:.3f}) is not an integer; export it as ASCII (.xy)."
        )
    if len(b) < _STOE_DATA_OFFSET + 4 * n:
        raise XrdParseError(f"'{p.name}' has {len(b)} bytes, fewer than the {n} points need; export it as ASCII (.xy).")
    counts = np.frombuffer(b, dtype="<i4", count=n, offset=_STOE_DATA_OFFSET).astype(float)
    if counts.min() < 0:
        raise XrdParseError(
            f"'{p.name}': negative counts were read at the expected position; export it as ASCII (.xy)."
        )
    # the file stores start/end/step as float32: build the grid from the rounded values (0.001 deg resolution) so it equals the ASCII export
    step_r = round(float(step), 6)
    start_r = round(float(start), 6)
    two_theta = start_r + step_r * np.arange(n, dtype=float)

    ka1, ka2, third = struct.unpack_from("<3f", b, _STOE_WL_OFFSET)
    warnings: list[str] = []
    if 0.3 < ka1 < 3.0 and 0.3 < ka2 < 3.0 and ka2 >= ka1:
        # the Kα2/Kα1 ratio is NOT taken from the file (the third value's meaning is unverified): the tabulated default applies
        wl = Wavelength(round(float(ka1), 6), round(float(ka2), 6), None, "file", "none")
    else:
        wl = Wavelength()
        warnings.append("No usable wavelength was found in the file header; set the radiation by hand.")
    texts = [t.decode("latin1", "replace").strip() for t in b[32:128].split(b"\x00") if t.strip()]
    name = texts[0] if texts else p.stem
    comment = " ".join(texts[1:])
    t_start, t_end = (_stoe_time(b, o) for o in _STOE_TIME_OFFSETS)
    return ParsedScan(
        name=name,
        two_theta=two_theta,
        intensity=counts,
        esd=None,
        wavelength=wl,
        format="stoe_raw",
        acquired_at=t_start or _stoe_time(b, 16),
        geometry="unknown",
        time_per_step_s=None,
        comment=comment,
        meta={
            "header_magic": STOE_MAGIC.decode(),
            "acquisition_end": t_end,
            "raw_float_at_330_unverified": float(third),
            "raw_float_at_2116_unverified": float(struct.unpack_from("<f", b, 2116)[0]),
            "two_theta_start": start_r,
            "two_theta_step": step_r,
        },
        warnings=warnings,
    )


# -------------------------------------------------------------------------------------------------------- ASCII


_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
_WL_RE = re.compile(r"(?:wave\s*length|lambda|λ)[^0-9\-+]*([0-9]+[.,][0-9]+)", re.IGNORECASE)
_ANODE_RE = re.compile(r"\b(Cu|Mo|Co|Cr|Fe|Ag)\s*K\s*(?:a|α|alpha)", re.IGNORECASE)


def _to_float(tok: str, decimal_comma: bool) -> float | None:
    t = tok.strip()
    if decimal_comma:
        t = t.replace(",", ".")
    return float(t) if _NUM.match(t) else None


def parse_ascii(path: str | Path) -> ParsedScan:
    """Generic ASCII pattern: 2 or 3 numeric columns (2θ, intensity[, esd]); other leading lines are kept as header text."""
    p = Path(path)
    text = None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = p.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise XrdParseError(f"'{p.name}' is not readable text.")
    rows: list[list[float]] = []
    header: list[str] = []
    ncols = 0
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if ";" in s:
            sep, decimal_comma = ";", True
        elif "\t" in s:
            sep, decimal_comma = "\t", "," in s and "." not in s
        elif "," in s and " " not in s:
            sep, decimal_comma = ",", False
        else:
            sep, decimal_comma = None, False
        toks = [t for t in (s.split(sep) if sep else s.split()) if t.strip() != ""]
        vals = [_to_float(t, decimal_comma) for t in toks]
        if 2 <= len(vals) <= 3 and all(v is not None for v in vals) and ncols in (0, len(vals)):
            ncols = len(vals)
            rows.append([float(v) for v in vals])  # type: ignore[arg-type]
        elif not rows:
            header.append(s.lstrip("#; ").strip())
        else:
            raise XrdParseError(f"'{p.name}': line not understood after the data started: '{s[:60]}'")
    if len(rows) < 3:
        raise XrdParseError(f"'{p.name}': no table with 2 or 3 numeric columns (2θ, intensity[, esd]) was found.")
    arr = np.asarray(rows, dtype=float)
    wl = Wavelength()
    htext = "\n".join(header)
    m = _WL_RE.search(htext)
    if m:
        wl = Wavelength(float(m.group(1).replace(",", ".")), None, None, "file")
    else:
        a = _ANODE_RE.search(htext)
        if a:
            rad = RADIATIONS[a.group(1).capitalize()]
            wl = Wavelength(rad.ka1, rad.ka2, None, "file")
    warnings = (
        []
        if wl.known
        else ["The file has no wavelength: set the radiation (Cu, Mo, …) before using d, Q or phase matching."]
    )
    return ParsedScan(
        name=p.stem,
        two_theta=arr[:, 0],
        intensity=arr[:, 1],
        esd=arr[:, 2] if arr.shape[1] == 3 else None,
        wavelength=wl,
        format="ascii",
        comment=header[0] if header else "",
        meta={"header_lines": header[:20], "columns": int(arr.shape[1])},
        warnings=warnings,
    )


# ------------------------------------------------------------------------------------------------------- .xrdml


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_all(root: ET.Element, name: str) -> list[ET.Element]:
    return [e for e in root.iter() if _local(e.tag) == name]


def _find(root: ET.Element, name: str) -> ET.Element | None:
    found = _find_all(root, name)
    return found[0] if found else None


def parse_xrdml(path: str | Path) -> ParsedScan:
    """PANalytical ``.xrdml``: first scan's 2θ positions (start/end or list), counts, wavelength, time per step, mode, date."""
    p = Path(path)
    try:
        root = ET.parse(p).getroot()
    except ET.ParseError as e:
        raise XrdParseError(f"'{p.name}' is not valid XML: {e}") from e
    scans = _find_all(root, "scan")
    if not scans:
        raise XrdParseError(f"'{p.name}': no <scan> element found.")
    scan = scans[0]
    dp = _find(scan, "dataPoints")
    if dp is None:
        raise XrdParseError(f"'{p.name}': no <dataPoints> element found.")
    counts_el = _find(dp, "counts")
    if counts_el is None:
        counts_el = _find(dp, "intensities")
    if counts_el is None or not (counts_el.text or "").strip():
        raise XrdParseError(f"'{p.name}': no <counts> or <intensities> found.")
    y = np.asarray(counts_el.text.split(), dtype=float)
    time_s: float | None = None
    ct = _find(dp, "commonCountingTime")
    if ct is not None and ct.text:
        time_s = float(ct.text)
    tt = None
    for pos in _find_all(dp, "positions"):
        if pos.attrib.get("axis") == "2Theta":
            tt = pos
            break
    if tt is None:
        raise XrdParseError(f"'{p.name}': no 2Theta <positions> found (only 2θ scans are supported).")
    lst = _find(tt, "listPositions")
    if lst is not None and (lst.text or "").strip():
        x = np.asarray(lst.text.split(), dtype=float)
    else:
        s_el, e_el = _find(tt, "startPosition"), _find(tt, "endPosition")
        if s_el is None or e_el is None:
            raise XrdParseError(f"'{p.name}': 2Theta positions have neither a list nor start/end.")
        x = np.linspace(float(s_el.text), float(e_el.text), y.size)
    if x.size != y.size:
        raise XrdParseError(f"'{p.name}': {x.size} positions but {y.size} counts.")
    wl = Wavelength()
    uw = _find(root, "usedWavelength")
    if uw is not None:

        def _f(name: str) -> float | None:
            el = _find(uw, name)
            return float(el.text) if el is not None and el.text else None

        k1, k2, ratio = _f("kAlpha1"), _f("kAlpha2"), _f("ratioKAlpha2KAlpha1")
        if k1:
            wl = Wavelength(k1, k2, ratio, "file", "file" if ratio else "none")
    mode = "unknown"
    meas = _find(root, "xrdMeasurement")
    if meas is not None and "transmission" in meas.attrib.get("measurementType", "").lower():
        mode = "transmission"
    sid = _find(root, "sampleId")
    name = sid.text.strip() if sid is not None and sid.text and sid.text.strip() else p.stem
    t0 = _find(scan, "startTimeStamp")
    if t0 is None:
        t0 = _find(root, "startTimeStamp")
    acquired = None
    if t0 is not None and t0.text:
        try:
            stamp = datetime.fromisoformat(t0.text.strip())
            acquired = (stamp.replace(tzinfo=None) if stamp.tzinfo else stamp).isoformat()
        except ValueError:
            acquired = None
    warnings = (
        [] if wl.known else ["The file has no wavelength: set the radiation before using d, Q or phase matching."]
    )
    return ParsedScan(
        name=name,
        two_theta=x,
        intensity=y,
        wavelength=wl,
        format="xrdml",
        acquired_at=acquired,
        geometry=mode,
        time_per_step_s=time_s,
        meta={"scan_mode": scan.attrib.get("mode", "")},
        warnings=warnings,
    )
