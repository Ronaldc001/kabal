"""PHI MultiPak ``.spe`` (single spectrum) and ``.pro`` (depth profile) reader (Phase 14a).

Layout decoded from the user's files and validated by byte accounting (``docs/phase_14_xps_design.md`` sections 1.2, 1.5):

* ASCII header from ``SOFH`` to ``EOFH`` (CRLF, ``Key: value`` lines). The acquired regions are the ``SpectralRegDef`` /
  ``SpectralRegDef2`` rows (the ``...Full`` rows are the acquisition template and are not used).
* After ``EOFH\\r\\n`` a binary block, little endian: four int32 ``(1, n_descriptors, 96 * n_descriptors, 16)``, then one 96-byte
  descriptor per data block (24 int32 with ASCII tags), then the data.
* Region descriptor ``k``: int[0] = k + 1, int[5] = points, int[6] = cycles, tag ``c/s`` at byte 56, ``f4`` at byte 72, int[19] =
  byte count (= points x cycles x 4), int[20] = data offset from the start of the block. The data are float32 counts per second,
  cycle after cycle. The first value belongs to the first (highest) binding energy.
* A ``.pro`` has two more descriptors (tag ``reg`` at byte 40): tables of cycles x regions float32 values stored region after region,
  unit text at byte 56 (``s``, ``c/s * eV``). Their meaning is not verified (design 1.5): returned, never used in a calculation.

Every check that fails raises :class:`XpsParseError` naming the check; nothing is imported partially.
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path
from typing import Any

import numpy as np

from kabal.core.xps.model import PHI_DEPTH_PROFILE, PHI_SPECTRUM, ParsedRegion, ParsedXps, XpsParseError

MAGIC = b"SOFH"
END_OF_HEADER = b"EOFH\r\n"
DESCRIPTOR_BYTES = 96
BLOCK_HEADER_BYTES = 16
SUPPORTED_FILE_TYPES = (PHI_SPECTRUM, PHI_DEPTH_PROFILE)


def is_phi_file(head: bytes) -> bool:
    """True when ``head`` (the first bytes of a file) starts a PHI MultiPak XPS file."""
    return head.startswith(MAGIC) and b"Technique: XPS" in head[:400]


def _parse_header(text: str) -> dict[str, Any]:
    """``Key: value`` lines -> dict. A key that repeats (``Channel Info``, ``SpectralRegDef`` ...) keeps every value in a list."""
    out: dict[str, Any] = {}
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if line in ("SOFH", "EOFH", "") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key in out:
            prev = out[key]
            out[key] = [*prev, value] if isinstance(prev, list) else [prev, value]
        else:
            out[key] = value
    return out


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    return list(v) if isinstance(v, list) else [v]


def _region_rows(header: dict[str, Any]) -> list[tuple[list[str], list[str]]]:
    defs = _as_list(header.get("SpectralRegDef"))
    defs2 = _as_list(header.get("SpectralRegDef2"))
    n_text = header.get("NoSpectralReg")
    try:
        n = int(str(n_text).strip())
    except (TypeError, ValueError) as e:
        raise XpsParseError("The header has no valid 'NoSpectralReg' line.") from e
    if len(defs) != n or len(defs2) != n:
        raise XpsParseError(
            f"The header announces {n} regions but has {len(defs)} 'SpectralRegDef' and {len(defs2)} 'SpectralRegDef2' lines."
        )
    return [(d.split(), d2.split()) for d, d2 in zip(defs, defs2, strict=True)]


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("latin-1", "replace").strip()


def parse_phi_bytes(data: bytes, source_filename: str = "") -> ParsedXps:
    """Decode a PHI ``.spe`` / ``.pro`` file held in memory."""
    if not is_phi_file(data[:512]):
        raise XpsParseError("Not a PHI MultiPak XPS file (no 'SOFH' header with 'Technique: XPS').")
    cut = data.find(END_OF_HEADER)
    if cut < 0:
        raise XpsParseError("The header has no 'EOFH' end line.")
    b0 = cut + len(END_OF_HEADER)
    header = _parse_header(data[:cut].decode("latin-1"))
    file_type = str(header.get("FileType", "")).strip()
    if file_type not in SUPPORTED_FILE_TYPES:
        raise XpsParseError(
            f"PHI file type '{file_type or '(none)'}' is not supported (only {', '.join(SUPPORTED_FILE_TYPES)})."
        )
    rows = _region_rows(header)
    if len(data) < b0 + BLOCK_HEADER_BYTES:
        raise XpsParseError("The file ends before the data block.")
    one, n_desc, desc_bytes, block_header = struct.unpack_from("<4i", data, b0)
    if block_header != BLOCK_HEADER_BYTES or desc_bytes != DESCRIPTOR_BYTES * n_desc:
        raise XpsParseError(
            f"Unexpected data block header ({one}, {n_desc}, {desc_bytes}, {block_header}): this PHI layout is not known."
        )
    n_regions = len(rows)
    if n_desc < n_regions:
        raise XpsParseError(f"The data block describes {n_desc} blocks but the header lists {n_regions} regions.")
    if b0 + block_header + desc_bytes > len(data):
        raise XpsParseError("The file ends inside the data descriptors.")

    descs: list[tuple[tuple[int, ...], bytes]] = []
    for k in range(n_desc):
        o = b0 + block_header + DESCRIPTOR_BYTES * k
        raw = data[o : o + DESCRIPTOR_BYTES]
        descs.append((struct.unpack("<24i", raw), raw))

    n_cycles = descs[0][0][6] if descs else 1
    if n_cycles < 1:
        raise XpsParseError(f"The first region has {n_cycles} cycles.")
    end = b0 + block_header + desc_bytes
    regions: list[ParsedRegion] = []
    for k, (f, f2) in enumerate(rows):
        ints, raw = descs[k]
        try:
            name, z, n_pts = f[2], int(f[3]), int(f[4])
            step, start, end_e = float(f[5]), float(f[6]), float(f[7])
            pass_energy = float(f[11])
        except (IndexError, ValueError) as e:
            raise XpsParseError(f"Region {k + 1}: the 'SpectralRegDef' line cannot be read ({' '.join(f)}).") from e
        if ints[0] != k + 1:
            raise XpsParseError(f"Region {k + 1}: its data descriptor is numbered {ints[0]}.")
        if ints[5] != n_pts:
            raise XpsParseError(f"Region {k + 1} ({name}): the header says {n_pts} points, the data block {ints[5]}.")
        if ints[6] != n_cycles:
            raise XpsParseError(f"Region {k + 1} ({name}): {ints[6]} cycles, the first region has {n_cycles}.")
        if raw[72:74] != b"f4":
            raise XpsParseError(f"Region {k + 1} ({name}): data type {raw[72:76]!r}, expected float32 ('f4').")
        unit = _cstr(raw[56:72])
        if unit != "c/s":
            raise XpsParseError(f"Region {k + 1} ({name}): intensity unit '{unit}', expected counts per second ('c/s').")
        nbytes, offset = ints[19], ints[20]
        if nbytes != 4 * n_pts * n_cycles:
            raise XpsParseError(f"Region {k + 1} ({name}): {nbytes} data bytes, expected {4 * n_pts * n_cycles}.")
        if b0 + offset + nbytes > len(data) or offset < block_header + desc_bytes:
            raise XpsParseError(f"Region {k + 1} ({name}): the data lie outside the file.")
        if n_pts > 1 and abs(start + step * (n_pts - 1) - end_e) > max(1e-6, abs(step) * 1e-3):
            raise XpsParseError(
                f"Region {k + 1} ({name}): start {start} + step {step} x {n_pts - 1} points does not end at {end_e} eV."
            )
        y = np.frombuffer(data, "<f4", n_pts * n_cycles, b0 + offset).astype(float).reshape(n_cycles, n_pts)
        if not np.all(np.isfinite(y)):
            raise XpsParseError(f"Region {k + 1} ({name}): the data contain values that are not finite numbers.")
        end = max(end, b0 + offset + nbytes)
        raw_fields = {
            "def_fields_9_10": [f[8], f[9]] if len(f) > 9 else [],
            "def_field_11": f[10] if len(f) > 10 else None,
            "def_field_13": f[12] if len(f) > 12 else None,
            "def2": f2[1:],
        }
        regions.append(
            ParsedRegion(
                index=k + 1, name=name, atomic_number=z, n_points=n_pts, step_eV=step, start_eV=start, end_eV=end_e,
                pass_energy_eV=pass_energy, intensity=y, raw_fields=raw_fields,
            )
        )  # fmt: skip

    tables: dict[str, np.ndarray] = {}
    for ints, raw in descs[n_regions:]:
        nbytes, offset = ints[19], ints[20]
        n_c, n_r = ints[5], ints[6]
        if raw[72:74] != b"f4" or n_c * n_r * 4 != nbytes or b0 + offset + nbytes > len(data):
            raise XpsParseError(f"Data block {ints[0]} (a table) is not consistent ({n_c} x {n_r} values, {nbytes} bytes).")
        if n_c != n_cycles or n_r != n_regions:
            raise XpsParseError(f"Data block {ints[0]} has {n_c} x {n_r} values for {n_cycles} cycles x {n_regions} regions.")
        values = np.frombuffer(data, "<f4", n_c * n_r, b0 + offset).astype(float).reshape(n_r, n_c)
        tables[_cstr(raw[56:72]) or f"table {ints[0]}"] = values
        end = max(end, b0 + offset + nbytes)
    if end != len(data):
        raise XpsParseError(f"The data end at byte {end} but the file has {len(data)} bytes: this PHI layout is not known.")
    if file_type == PHI_SPECTRUM and n_cycles != 1:
        raise XpsParseError(f"A single spectrum file with {n_cycles} cycles.")

    suffix = Path(source_filename).suffix.lower()
    fmt = "phi-pro" if file_type == PHI_DEPTH_PROFILE or suffix == ".pro" else "phi-spe"
    return ParsedXps(
        source_filename=source_filename,
        file_hash=hashlib.sha256(data).hexdigest(),
        file_format=fmt,
        file_type=file_type,
        header=header,
        regions=tuple(regions),
        n_cycles=n_cycles,
        tables=tables,
    )


def parse_phi_file(path: str | Path) -> ParsedXps:
    """Read and decode a PHI file from disk."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as e:
        raise XpsParseError(f"Cannot read {p.name}: {e}") from e
    return parse_phi_bytes(data, p.name)


__all__ = ["is_phi_file", "parse_phi_bytes", "parse_phi_file"]
