"""How the reference phases are drawn under the XRD patterns (round 1123i): stick heights, their scale, the minimum height, the height of
the reference panel, and the guide lines through the patterns. Pure numpy; no Plotly.

* **Stick height ×** (1–10): every stick is multiplied, then clipped to its row (a weak reflection becomes readable, the strong ones
  fill the row).
* **Stick scale**: Linear (I / I_max) | √ (√(I / I_max)) | Log (log₁₀(1 + 99·I / I_max) / 2, 0 → 0 and 1 → 1).
* **Minimum stick height** (% of the row, default 10 %): no reflection is drawn shorter (so a 1 % line is still seen).
* **Panel height**: Small | Medium | Large: the reference rows' share of the figure (× 0.6 / 1 / 1.6).
* **Guide lines** (per phase, off by default): a thin dashed vertical line in the phase colour at each reflection above
  ``guide_pct`` % of the phase's strongest one, through the whole figure, under the traces.

A measured reference drawn as its profile uses the same height and scale (no minimum: it is a line, not sticks).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

STICK_SCALES = ("linear", "sqrt", "log")
STICK_SCALE_LABELS = {"Linear": "linear", "√": "sqrt", "Log": "log"}
PANEL_HEIGHTS = ("small", "medium", "large")
PANEL_HEIGHT_LABELS = {"Small": "small", "Medium": "medium", "Large": "large"}
PANEL_FACTOR = {"small": 0.6, "medium": 1.0, "large": 1.6}
HEIGHT_RANGE = (1.0, 10.0)
DEFAULT_MIN_PCT = 10.0
DEFAULT_GUIDE_PCT = 5.0


@dataclass(frozen=True)
class RefDisplay:
    """The reference-panel settings of one plot (PlotSpec display fields ``stick_height``, ``stick_scale``, ``stick_min``,
    ``panel_height``, ``guides``, ``guide_pct``)."""

    height: float = 1.0
    scale: str = "linear"
    min_pct: float = DEFAULT_MIN_PCT
    panel: str = "medium"
    guides: tuple[str, ...] = ()  # reference ids with guide lines
    guide_pct: float = DEFAULT_GUIDE_PCT

    @property
    def panel_factor(self) -> float:
        return PANEL_FACTOR.get(self.panel, 1.0)


def ref_display_of(d: Mapping[str, Any] | None) -> RefDisplay:
    """A :class:`RefDisplay` from a PlotSpec display dict / the controls (missing or invalid values: the defaults)."""
    d = d or {}
    lo, hi = HEIGHT_RANGE
    try:
        height = min(hi, max(lo, float(d.get("stick_height") or 1.0)))
    except (TypeError, ValueError):
        height = 1.0
    scale = d.get("stick_scale") if d.get("stick_scale") in STICK_SCALES else "linear"
    panel = d.get("panel_height") if d.get("panel_height") in PANEL_HEIGHTS else "medium"
    try:
        min_pct = min(100.0, max(0.0, float(d["stick_min"]))) if d.get("stick_min") is not None else DEFAULT_MIN_PCT
    except (TypeError, ValueError):
        min_pct = DEFAULT_MIN_PCT
    try:
        guide_pct = min(100.0, max(0.0, float(d["guide_pct"]))) if d.get("guide_pct") is not None else DEFAULT_GUIDE_PCT
    except (TypeError, ValueError):
        guide_pct = DEFAULT_GUIDE_PCT
    return RefDisplay(height, str(scale), min_pct, str(panel), tuple(str(g) for g in d.get("guides") or ()), guide_pct)


def scaled(rel: np.ndarray, scale: str) -> np.ndarray:
    """``rel`` (0–1) on the chosen scale (0 → 0, 1 → 1)."""
    r = np.clip(np.asarray(rel, dtype=float), 0.0, 1.0)
    if scale == "sqrt":
        return np.sqrt(r)
    if scale == "log":
        return np.log10(1.0 + 99.0 * r) / 2.0
    return r


def stick_heights(intensity: np.ndarray, disp: RefDisplay | None = None) -> np.ndarray:
    """The height of each stick as a fraction of its row (0–1): scaled, × the height factor, at least the minimum, at most the row."""
    disp = disp or RefDisplay()
    inten = np.asarray(intensity, dtype=float)
    if inten.size == 0:
        return inten
    imax = float(np.nanmax(inten)) if np.isfinite(inten).any() else 0.0
    rel = inten / imax if imax > 0 else np.zeros_like(inten)
    h = scaled(rel, disp.scale) * float(disp.height)
    return np.clip(np.maximum(h, disp.min_pct / 100.0), 0.0, 1.0)


def profile_heights(y01: np.ndarray, disp: RefDisplay | None = None) -> np.ndarray:
    """A measured profile (0–1) as drawn in its row: scaled and × the height factor, clipped to the row (no minimum)."""
    disp = disp or RefDisplay()
    return np.clip(scaled(np.asarray(y01, dtype=float), disp.scale) * float(disp.height), 0.0, 1.0)


def guide_mask(intensity: np.ndarray, guide_pct: float = DEFAULT_GUIDE_PCT) -> np.ndarray:
    """The reflections that get a guide line: at least ``guide_pct`` % of the phase's strongest one."""
    inten = np.asarray(intensity, dtype=float)
    if inten.size == 0:
        return np.zeros(0, dtype=bool)
    imax = float(np.nanmax(inten))
    return inten >= (guide_pct / 100.0) * imax if imax > 0 else np.zeros(inten.shape, dtype=bool)


__all__ = [
    "DEFAULT_GUIDE_PCT", "DEFAULT_MIN_PCT", "HEIGHT_RANGE", "PANEL_FACTOR", "PANEL_HEIGHTS", "PANEL_HEIGHT_LABELS", "STICK_SCALES",
    "STICK_SCALE_LABELS", "RefDisplay", "guide_mask", "profile_heights", "ref_display_of", "scaled", "stick_heights",
]  # fmt: skip
