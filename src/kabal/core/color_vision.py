"""Colour-vision deficiency simulation and a palette check (Phase 8d review round; the Figures view's "Colour vision" preview).

Pure logic (no Plotly, Panel or DuckDB). A colour is turned into how it appears with a full (severity 1) protanopia, deuteranopia or
tritanopia by the linear-RGB matrices of Machado, Oliveira & Fernandes (2009, "A physiologically-based model for simulation of colour
vision deficiency", IEEE TVCG 15(6)), or into its grey level (relative luminance, sRGB / Rec. 709 weights). The matrices below are
quoted from that paper's severity-1.0 table as commonly reproduced; they were not re-derived in this project.

:func:`similar_pairs` lists the palette colours that become hard to tell apart: CIE76 ΔE below a threshold in CIELAB (D65).
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from kabal.core import figure_template as ft

#: the simulations offered (key -> label); ``none`` = normal colour vision
MODES: dict[str, str] = {
    "none": "Normal vision",
    "deuteranopia": "Deuteranopia (green-blind)",
    "protanopia": "Protanopia (red-blind)",
    "tritanopia": "Tritanopia (blue-blind)",
    "greyscale": "Greyscale (print)",
}

_MATRICES: dict[str, tuple[tuple[float, float, float], ...]] = {
    "protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    "tritanopia": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}
#: ΔE (CIE76) below which two series colours are reported as hard to tell apart
SIMILAR_DELTA_E = 12.0


def _to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _to_srgb(c: float) -> float:
    c = min(1.0, max(0.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _linear_rgb(colour: str) -> tuple[float, float, float]:
    c = ft.parse_color(colour) or "#000000"
    return tuple(_to_linear(int(c[i : i + 2], 16) / 255.0) for i in (1, 3, 5))  # type: ignore[return-value]


def _hex(rgb_linear: Sequence[float]) -> str:
    return "#" + "".join(f"{round(_to_srgb(v) * 255):02X}" for v in rgb_linear)


def simulate(colour: str, mode: str) -> str:
    """How ``colour`` (any form :func:`~kabal.core.figure_template.parse_color` reads) looks with ``mode``; ``#RRGGBB``.
    An unreadable colour is returned unchanged."""
    parsed = ft.parse_color(str(colour))
    if parsed is None or mode == "none" or mode not in MODES:
        return parsed or colour
    r, g, b = _linear_rgb(parsed)
    if mode == "greyscale":
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        return _hex((y, y, y))
    m = _MATRICES[mode]
    return _hex(tuple(m[i][0] * r + m[i][1] * g + m[i][2] * b for i in range(3)))


def to_lab(colour: str) -> tuple[float, float, float]:
    """CIELAB (D65) of an sRGB colour."""
    r, g, b = _linear_rgb(colour)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > (6 / 29) ** 3 else t / (3 * (6 / 29) ** 2) + 4 / 29

    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def delta_e(a: str, b: str) -> float:
    """CIE76 colour difference of two colours."""
    la, lb = to_lab(a), to_lab(b)
    return math.dist(la, lb)


def similar_pairs(colours: Sequence[str], mode: str, threshold: float = SIMILAR_DELTA_E) -> list[tuple[int, int, float]]:
    """``(i, j, ΔE)`` (0-based, i < j) of the colours that look alike with ``mode``, closest first."""
    seen = [simulate(c, mode) for c in colours]
    out = [(i, j, delta_e(seen[i], seen[j])) for i in range(len(seen)) for j in range(i + 1, len(seen))]
    return sorted((p for p in out if p[2] < threshold), key=lambda p: p[2])
