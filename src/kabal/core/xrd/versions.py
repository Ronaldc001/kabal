"""Saved processed patterns ("pattern versions") of an XRD scan (Phase 11d).

A version is DERIVED data: the raw points plus a recipe (:class:`ProcessingParams`) reproduce it exactly, so only the recipe and its
metadata are stored; the computed arrays are cached by the service. Pure data: no Panel, DuckDB or storage imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kabal.core.xrd.processing import ProcessingParams

#: Bump when a change in the processing code makes the SAME recipe give different numbers (recorded with every version).
XRD_PROCESSING_VERSION = "1"

RAW = "raw"  #: the pattern choice meaning "the counts as measured"
ACTIVE = "active"  #: the pattern choice meaning "the scan's current active processing"


@dataclass(frozen=True)
class PatternVersion:
    """One saved processed pattern of a scan."""

    version_id: str  # V1, V2, ... unique within the scan
    name: str
    processing: ProcessingParams
    created_at: str
    parser_version: str = ""
    engine_version: str = XRD_PROCESSING_VERSION
    kabal_version: str = ""
    background_name: str | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "version_id": self.version_id, "name": self.name, "processing": self.processing.to_json(), "created_at": self.created_at,
            "parser_version": self.parser_version, "engine_version": self.engine_version, "kabal_version": self.kabal_version,
            "background_name": self.background_name, "note": self.note,
        }  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> PatternVersion:
        return cls(
            version_id=str(d["version_id"]), name=str(d.get("name") or d["version_id"]), processing=ProcessingParams.from_json(d.get("processing")),
            created_at=str(d.get("created_at") or ""), parser_version=str(d.get("parser_version") or ""),
            engine_version=str(d.get("engine_version") or ""), kabal_version=str(d.get("kabal_version") or ""),
            background_name=d.get("background_name"), note=str(d.get("note") or ""),
        )  # fmt: skip


def recipe_lines(p: ProcessingParams, background_name: str | None = None) -> list[str]:
    """The methods and their values, one per line (what the ⓘ buttons and the exports show)."""
    lines = []
    if p.background_scan_id:
        lines.append(
            f"Holder / capillary background: {background_name or p.background_scan_id} × {p.background_scale:g}"
        )
    if p.strip_ka2:
        lines.append("Kα2 stripping (Rachinger): on" + (f", ratio {p.ka2_ratio:g}" if p.ka2_ratio is not None else ""))
    else:
        lines.append("Kα2 stripping: off")
    if p.baseline == "snip":
        lines.append(f"Baseline: SNIP, {p.snip_iterations} iterations")
    elif p.baseline == "poly":
        lines.append(f"Baseline: polynomial, order {p.poly_order}, {p.poly_iterations} iterations")
    elif p.baseline == "arpls":
        lines.append(f"Baseline: arPLS, λ = {p.arpls_lambda:g}, ratio = {p.arpls_ratio:g}")
    else:
        lines.append("Baseline: none")
    lines.append(
        f"Smoothing: Savitzky–Golay, window {p.smooth_window} points, order {p.smooth_order}"
        if p.smooth
        else "Smoothing: off"
    )
    if p.normalise == "peak":
        lines.append(
            f"Normalisation: to the peak at {p.norm_peak_two_theta:g}° 2θ"
            if p.norm_peak_two_theta is not None
            else "Normalisation: to a peak"
        )
    elif p.normalise == "none":
        lines.append("Normalisation: none")
    elif p.normalise == "cps":
        lines.append("Normalisation: counts per second (counting time of the scan)")
    else:
        lines.append(f"Normalisation: to the {'maximum' if p.normalise == 'max' else 'area'}")
    return lines


def next_version_id(existing: list[PatternVersion]) -> str:
    used = {v.version_id for v in existing}
    n = 1
    while f"V{n}" in used:
        n += 1
    return f"V{n}"
