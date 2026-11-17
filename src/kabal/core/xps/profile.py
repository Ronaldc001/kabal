"""Depth-profile labels of PHI files (Phase 14a; the user's answers 11–13 of 2026-11-15, design section 15).

* The ion source is shown **exactly as the header gives it**: the ion and the setting text of the ``DepthCalDef`` line
  (``Ar+ '2kV2x2_1myA'``). The user confirmed the profiles were sputtered with monatomic Ar⁺, not GCIB.
* The horizontal axis is **"Sputter cycle"** (it is not known whether cycle 0 is the unsputtered surface). The times decoded from the
  ``s`` table are shown marked **"unverified"**; they are given only when every region has the same time per cycle (a ``NoSputter``
  series stores what looks like elapsed times instead: no sputter times then).
* Plots of a monatomic Ar⁺ profile carry :data:`MONATOMIC_AR_NOTE`.
* An acquisition is **sputtered** when it is a depth profile whose ``SputterMode`` is not ``NoSputter``; otherwise **surface-only**.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from kabal.core.xps.fit import FitLimits, FitModel, FitResult, fit_region
from kabal.core.xps.model import PHI_DEPTH_PROFILE

SPUTTER_CYCLE_TITLE = "Sputter cycle"
UNVERIFIED = "unverified"
MONATOMIC_AR_NOTE = (
    "Monatomic Ar+ sputtering: metal reduction and preferential S loss can be beam-induced; "
    "compare with an unsputtered sample of the same state."
)
SURFACE_ONLY = "surface-only"
SPUTTERED = "sputtered"
KIND_LABELS = {SURFACE_ONLY: "Surface-only", SPUTTERED: "Sputtered"}
NO_SPUTTER = "NoSputter"
_QUOTED = re.compile(r"'[^']*'")


@dataclass(frozen=True)
class SputterInfo:
    """What the header says about sputtering (``None`` = not stated)."""

    mode: str | None  # SputterMode: Alternating | NoSputter | ...
    ion: str | None  # the DepthCalDef ion token as written (``Ar+``)
    setting: str | None  # the DepthCalDef setting text as written, quotes included (``'2kV2x2_1myA'``)
    depth_cal_def: str | None  # the whole DepthCalDef value

    @property
    def source_text(self) -> str | None:
        """The ion source exactly as the header gives it: ``Ar+ '2kV2x2_1myA'``."""
        parts = [p for p in (self.ion, self.setting) if p]
        return " ".join(parts) or None

    @property
    def is_monatomic_ar(self) -> bool:
        return (self.ion or "").strip() == "Ar+"


def _text(header: dict[str, Any], key: str) -> str | None:
    v = header.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    return None if v is None else (str(v).strip() or None)


def sputter_info(header: dict[str, Any]) -> SputterInfo:
    """Read ``SputterMode`` and the first ``DepthCalDef`` line (``1 Layer1 1 0.0000 0.0000 Ar+ 6.00 ... '2kV2x2_1myA' ...``)."""
    mode = _text(header, "SputterMode")
    dcd = _text(header, "DepthCalDef")
    ion = setting = None
    if dcd:
        tokens = dcd.split()
        ion = tokens[5] if len(tokens) > 5 else None
        m = _QUOTED.search(dcd)
        setting = m.group() if m else None
    return SputterInfo(mode, ion, setting, dcd)


def sample_kind(file_type: str | None, sputter_mode: str | None) -> str:
    """``sputtered`` for a depth profile that was sputtered, else ``surface-only``."""
    if file_type == PHI_DEPTH_PROFILE and sputter_mode and sputter_mode != NO_SPUTTER:
        return SPUTTERED
    return SURFACE_ONLY


def cycle_times(tables: dict[str, Any], sputter_mode: str | None) -> list[float] | None:
    """The time per cycle (s) of the ``s`` table when every region has the same row and the series was sputtered, else ``None``.

    The meaning of these values is NOT verified (design 1.5): callers show them marked :data:`UNVERIFIED`."""
    if sputter_mode == NO_SPUTTER or "s" not in tables:
        return None
    arr = np.asarray(tables["s"], dtype=float)
    if arr.ndim != 2 or arr.shape[0] == 0 or not np.all(arr == arr[0]):
        return None
    return [float(v) for v in arr[0]]


def cycle_tick_labels(n_cycles: int, times_s: list[float] | None) -> list[str]:
    """Tick labels of the "Sputter cycle" axis: ``0``, ``1`` … with the decoded time when known (``0 · 90 s (unverified)``)."""
    if times_s is None or len(times_s) != n_cycles:
        return [str(i) for i in range(n_cycles)]
    return [f"{i} · {t:g} s ({UNVERIFIED})" for i, t in enumerate(times_s)]


def profile_note(info: SputterInfo, sputtered: bool = True) -> str | None:
    """The note shown on profile plots: monatomic Ar⁺ only, and only when the series was sputtered (a ``NoSputter`` series names
    ``Ar+`` in its ``DepthCalDef`` too, but no beam touched the sample)."""
    return MONATOMIC_AR_NOTE if (sputtered and info.is_monatomic_ar) else None


def relative_to_first(values: list[float | None]) -> list[float | None]:
    """Each value divided by the first one (``None`` where a value, or the first, is missing or not positive)."""
    first = values[0] if values else None
    if first is None or not (math.isfinite(first) and first > 0):
        return [None for _ in values]
    return [None if (v is None or not math.isfinite(v)) else v / first for v in values]


def fit_cycles(
    cycles: list[tuple[np.ndarray, np.ndarray, np.ndarray | None]],
    template: FitModel,
    limits: FitLimits | None = None,
    start: int = 0,
) -> list[FitResult]:
    """Sequential fit of a series (design 7.3, the default first pass). The template cycle ``start`` is fitted from ``template``;
    then the later cycles one after the other, each from the result of the one before, and the earlier cycles the same way going
    back (a failed cycle hands the template on). Each cycle is ``(e, y, sigma)``: the as-measured energies, the data minus its
    background and the counting-noise σ (``None`` = unweighted). The template's fixed values, links and doublet rules hold in every
    cycle; areas are free, so a component may fade (it is then flagged "not significant", never removed). Results in cycle order."""
    n = len(cycles)
    start = min(max(int(start), 0), max(n - 1, 0))
    out: list[FitResult | None] = [None] * n
    for order in (range(start, n), range(start - 1, -1, -1)):
        prev = out[start].model if (out[start] is not None and out[start].ok) else template
        for c in order:
            e, y, sigma = cycles[c]
            res = fit_region(e, y, prev, limits=limits, sigma=sigma)
            out[c] = res
            prev = res.model if res.ok else template
    return [r for r in out if r is not None]


__all__ = [
    "KIND_LABELS",
    "MONATOMIC_AR_NOTE",
    "SPUTTERED",
    "SPUTTER_CYCLE_TITLE",
    "SURFACE_ONLY",
    "UNVERIFIED",
    "SputterInfo",
    "cycle_tick_labels",
    "cycle_times",
    "fit_cycles",
    "profile_note",
    "relative_to_first",
    "sample_kind",
    "sputter_info",
]
