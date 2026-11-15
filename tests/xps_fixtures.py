"""Synthetic PHI MultiPak files built byte by byte (Phase 14a), with the layout of ``core/xps/formats_phi.py``. No user data."""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np


@dataclass
class Region:
    name: str
    z: int
    start: float
    step: float
    y: np.ndarray  # shape (n_cycles, n_points) or (n_points,)
    pass_energy: float = 27.0

    @property
    def cycles(self) -> np.ndarray:
        y = np.asarray(self.y, dtype=float)
        return y[None, :] if y.ndim == 1 else y


def gaussian(be: np.ndarray, centre: float, fwhm: float, height: float) -> np.ndarray:
    return height * np.exp(-4 * np.log(2) * (be - centre) ** 2 / fwhm**2)


def axis(start: float, step: float, n: int) -> np.ndarray:
    return start + step * np.arange(n)


def build_phi(
    regions: list[Region],
    *,
    file_type: str = "SPECTRUM",
    position_name: str = "B25_035V_Dch_01",
    position_id: int = 14,
    tables: dict[str, np.ndarray] | None = None,
    file_date: str = "2026 11 9",
    extra_header: str = "",
) -> bytes:
    """A PHI file: ``SOFH`` header with the region table, the 16-byte block header, 96-byte descriptors and float32 data.

    ``tables`` (``.pro``): unit text -> array of shape ``(n_regions, n_cycles)``, written as the trailing descriptors."""
    n_cycles = regions[0].cycles.shape[0]
    lines = [
        "SOFH", "Platform: PC", "Technique: XPS", "TechniqueEx: XPS", f"FileType: {file_type}", "FileDesc: Test",
        "InstrumentModel: GENESIS", f"FileDate: {file_date}", "EnergyReference: none 0.0", "AnalyserWorkFcn: 4.382 eV",
        "SourceAnalyserAngle: 45.0 d", "XraySource: Al 1486.6 mono", f"DefectPosID: {position_id}", f"DefectPosName: {position_name}",
        "DefectPosComment: ", "Channel Info: 1 1 1.165", "Channel Info: 2 1 1.112",
    ]  # fmt: skip
    if file_type == "DEPTHPRO":
        lines += [f"NoDPDataCyc: {n_cycles}", "SputterMode: Alternating"]
    if extra_header:
        lines += extra_header.splitlines()
    lines.append(f"NoSpectralReg: {len(regions)}")
    for k, r in enumerate(regions, start=1):
        n = r.cycles.shape[1]
        end = r.start + r.step * (n - 1)
        lines.append(
            f"SpectralRegDef: {k} {k} {r.name} {r.z} {n} {r.step:.4f} {r.start:.4f} {end:.4f} {r.start:.4f} {end:.4f} "
            f"0.160000 {r.pass_energy:.2f} HEIGHT"
        )
        lines.append(f"SpectralRegDef2: {k} {abs(r.start - end):.1f} 1 0 8 1")
    lines.append("EOFH")
    head = ("\r\n".join(lines) + "\r\n").encode("latin-1")

    blocks: list[tuple[bytes, bytes]] = []  # (descriptor, data)
    for k, r in enumerate(regions, start=1):
        y = r.cycles.astype("<f4")
        blocks.append((_descriptor(k, y.shape[1], y.shape[0], b"pnt", b"cyc", b"c/s"), y.tobytes()))
    for j, (unit, arr) in enumerate((tables or {}).items(), start=len(regions) + 1):
        a = np.asarray(arr, dtype="<f4")
        blocks.append((_table_descriptor(j, a.shape[1], a.shape[0], unit.encode()), a.tobytes()))
    n_desc = len(blocks)
    block = struct.pack("<4i", 1, n_desc, 96 * n_desc, 16)
    offset = 16 + 96 * n_desc
    descs, datas = [], []
    for desc, payload in blocks:
        d = bytearray(desc)
        struct.pack_into("<2i", d, 76, len(payload), offset)
        descs.append(bytes(d))
        datas.append(payload)
        offset += len(payload)
    return head + block + b"".join(descs) + b"".join(datas)


def _descriptor(index: int, n_points: int, n_cycles: int, x: bytes, second: bytes, unit: bytes) -> bytes:
    d = bytearray(96)
    struct.pack_into("<8i", d, 0, index, 1, 1, index, 1, n_points, n_cycles, 1)
    d[32:32 + len(x)] = x
    struct.pack_into("<i", d, 36, 1)
    d[40:40 + len(second)] = second
    d[56:56 + len(unit)] = unit
    d[72:74] = b"f4"
    return bytes(d)


def _table_descriptor(index: int, n_cycles: int, n_regions: int, unit: bytes) -> bytes:
    d = bytearray(96)
    struct.pack_into("<8i", d, 0, index, 1, 1, 0, 8, n_cycles, n_regions, 1)
    d[32:35] = b"cyc"
    d[40:43] = b"reg"
    d[56:56 + len(unit)] = unit
    d[72:74] = b"f4"
    return bytes(d)


def c1s_survey_spectrum(c1s_centre: float = 282.0, s2p_centre: float | None = None) -> bytes:
    """A small SPECTRUM file: survey + C 1s (Gaussian at ``c1s_centre``) [+ an S 2p doublet]."""
    be_s = axis(1100.0, -0.8, 1376)
    survey = 200.0 + gaussian(be_s, c1s_centre, 2.0, 5e4)
    be_c = axis(296.0, -0.1, 201)
    c1s = 1000.0 + gaussian(be_c, c1s_centre, 1.2, 2e4)
    regions = [Region("Su1s", 111, 1100.0, -0.8, survey, 224.0), Region("C1s", 6, 296.0, -0.1, c1s)]
    if s2p_centre is not None:
        be_p = axis(175.0, -0.1, 201)
        s2p = 500.0 + gaussian(be_p, s2p_centre, 1.0, 4000) + gaussian(be_p, s2p_centre + 1.18, 1.0, 2000)
        regions.append(Region("S2p", 16, 175.0, -0.1, s2p))
    return build_phi(regions)


__all__ = ["Region", "axis", "build_phi", "c1s_survey_spectrum", "gaussian"]
