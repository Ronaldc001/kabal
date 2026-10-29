"""Synthetic XRD patterns and file writers shared by the XRD tests (no real data)."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

LOCAL_XRD = Path(__file__).parent / "data" / "local_xrd"


def pseudo_voigt(x: np.ndarray, pos: float, fwhm: float, eta: float, area: float) -> np.ndarray:
    """Unit-area-normalised pseudo-Voigt scaled to ``area`` (same shape as ``core.xrd.peaks.pseudo_voigt``)."""
    sigma = fwhm / (2.0 * np.sqrt(2.0 * np.log(2.0)))
    gauss = np.exp(-0.5 * ((x - pos) / sigma) ** 2) / (sigma * np.sqrt(2.0 * np.pi))
    gamma = fwhm / 2.0
    lor = gamma / np.pi / ((x - pos) ** 2 + gamma**2)
    return area * (eta * lor + (1.0 - eta) * gauss)


def synthetic_pattern(
    peaks: list[tuple[float, float, float, float]] | None = None,
    background: tuple[float, float, float] = (200.0, -1.5, 0.0),
    start: float = 10.0,
    end: float = 70.0,
    step: float = 0.015,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(two_theta, total, background)`` with peaks ``(pos, fwhm, eta, area)`` on a polynomial background (c0, c1, c2)."""
    peaks = (
        peaks
        if peaks is not None
        else [(28.44, 0.12, 0.5, 400.0), (47.30, 0.15, 0.5, 250.0), (56.12, 0.18, 0.5, 150.0)]
    )
    x = np.round(np.arange(start, end + step / 2, step), 6)
    t = (x - start) / (end - start)
    bg = background[0] + background[1] * (x - start) + background[2] * (x - start) ** 2
    del t
    y = bg.copy()
    for pos, fwhm, eta, area in peaks:
        y = y + pseudo_voigt(x, pos, fwhm, eta, area)
    return x, y, bg


def build_stoe_raw(
    counts: np.ndarray,
    start: float = 10.0,
    step: float = 0.015,
    name: str = "2026_01_01_TEST_SCAN",
    comment: str = "",
    ka1: float = 1.540598,
    ka2: float = 1.544390,
    t_start: str = "05-Oct-26 15:49",
    t_end: str = "05-Oct-26 15:57",
) -> bytes:
    """Bytes of a STOE ``RAW_1.06Powdat`` file following the layout validated against the user's files."""
    n = int(counts.size)
    buf = bytearray(2560 + 4 * n + 1024)
    buf[0:14] = b"RAW_1.06Powdat"
    buf[16 : 16 + len(t_start)] = t_start.encode("latin1")
    buf[32 : 32 + len(name)] = name.encode("latin1")
    if comment:
        buf[65 : 65 + len(comment)] = comment.encode("latin1")
    struct.pack_into("<3f", buf, 322, ka1, ka2, 0.3061560094356537)
    struct.pack_into("<f", buf, 2092, start)
    struct.pack_into("<f", buf, 2100, start + step * (n - 1))
    struct.pack_into("<f", buf, 2108, step)
    struct.pack_into("<f", buf, 2116, 480.0)
    buf[2048 : 2048 + len(t_start)] = t_start.encode("latin1")
    buf[2064 : 2064 + len(t_end)] = t_end.encode("latin1")
    buf[2560 : 2560 + 4 * n] = counts.astype("<i4").tobytes()
    return bytes(buf)


def write_ascii_xy(path: Path, x: np.ndarray, y: np.ndarray) -> None:
    path.write_text("".join(f"{a:9.3f} {b:8.0f}\r\n" for a, b in zip(x, y, strict=True)), encoding="ascii")
