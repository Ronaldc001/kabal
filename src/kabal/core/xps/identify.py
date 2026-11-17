"""Survey peak identification (review of 2026-11-16, E): label the peaks of a survey with the nearest tabulated element and level.

The energies come from a published, citable table shipped with the code (``data/core_levels_elam2002.csv``: Elam, Ravel and Sieber
2002 via XrayDB, public domain; see ``data/README.md``). Nothing is typed from memory. They are element absorption-edge energies,
so a label is a *candidate* ("nearest tabulated level"), shown with its distance; Auger peaks are not in the table and stay
unlabelled.

**A peak inside a narrow region of the same sample** (e.g. the survey peak at 528 eV inside the measured "O 1s" window) is labelled
with that region's line: the user's own measurement, not the table. This matters: the table's light-element energies are far from
measured XPS peaks (its O 1s level is 543.1 eV; the O 1s peaks of the user's files are at 528–532 eV as measured) and its source
does not state the energy zero.

Other peaks get table candidates, ranked (no photoionisation cross-sections are in the table, so no intensity is assumed):
1. elements whose narrow regions were measured in the same sample;
2. elements that explain more than one survey peak (several of their levels match);
3. the smallest distance.
A table candidate is drawn on the plot ("S 2s?") only for an element the sample's narrow regions measured, within
``SAMPLE_TOLERANCE_EV``; any other peak is drawn as "?" with its candidates in the hover text (on the user's surveys the nearest
foreign levels are exotic: Nd, Os, Y …, the table having no intensities), never as a fact.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from kabal.core.xps.background import moving_mean, noise_sigma

DATA_FILE = Path(__file__).parent / "data" / "core_levels_elam2002.csv"
SOURCE_LABEL = "Elam, Ravel & Sieber 2002 (via XrayDB, public domain)"
NIST_XPS_URL = "https://srdata.nist.gov/xps/"
NIST_XPS_LABEL = "NIST X-ray Photoelectron Spectroscopy Database (SRD 20)"
#: a survey peak matches a level within this distance (eV): chemical shifts and charging move real peaks by a few eV (proposal)
MATCH_TOLERANCE_EV = 4.0
#: … and within this distance for an element the sample's narrow regions measured (the table's S 2p is 1.5–3.9 eV from the measured
#: S 2p of the user's surveys, as measured; proposal)
SAMPLE_TOLERANCE_EV = 8.0
#: levels shallower than this are valence-like and not labelled; deeper than the Al Kα photon energy cannot be excited
MIN_LEVEL_EV = 20.0
AL_KA_EV = 1486.6
#: spin-orbit partners closer than this are one label ("2p" for 2p1/2 + 2p3/2) at their mean energy
MERGE_PARTNERS_EV = 2.0
#: Auger peaks (answer of 2026-11-17): no published Auger kinetic-energy table with a licence that allows shipping it was found
#: (XrayDB has none; see data/README.md), so a survey peak above this binding energy that no narrow region explains is labelled
#: "Auger?" (with Al Kα, KE = 1486.6 − BE < 587 eV there: the O KLL and transition-metal LMM range of the user's surveys)
AUGER_BE_EV = 900.0
AUGER_NOTE = "no citable Auger table is shipped, so the line is not named"


@dataclass(frozen=True)
class CoreLevel:
    z: int
    element: str
    orbital: str  # "1s", "2p", "2p3/2" ...
    energy_eV: float

    @property
    def label(self) -> str:
        return f"{self.element} {self.orbital}"


@lru_cache(maxsize=1)
def core_levels(photon_eV: float = AL_KA_EV) -> tuple[CoreLevel, ...]:
    """The levels between ``MIN_LEVEL_EV`` and the photon energy; spin-orbit partners within ``MERGE_PARTNERS_EV`` become one level
    (``Ti 2p`` at their mean), farther ones stay apart (``2p3/2``, ``2p1/2``)."""
    rows: dict[tuple[int, str, str], list[tuple[str, float]]] = {}
    with DATA_FILE.open(encoding="utf-8") as fh:
        reader = csv.DictReader(line for line in fh if not line.startswith("#"))
        for r in reader:
            e = float(r["binding_energy_eV"])
            if not (MIN_LEVEL_EV <= e < photon_eV):
                continue
            orb = r["orbital"]
            shell = orb.split("/")[0][:-1] if "/" in orb else orb  # "2p1/2" -> "2p"
            rows.setdefault((int(r["Z"]), r["element"], shell), []).append((orb, e))
    out = []
    for (z, el, shell), lv in rows.items():
        energies = [e for _o, e in lv]
        if len(lv) > 1 and max(energies) - min(energies) <= MERGE_PARTNERS_EV:
            out.append(CoreLevel(z, el, shell, float(np.mean(energies))))
        else:
            out.extend(CoreLevel(z, el, o, e) for o, e in lv)
    return tuple(sorted(out, key=lambda c: c.energy_eV))


@dataclass(frozen=True)
class SurveyPeak:
    """A survey peak: the narrow region of the sample it falls in (``region_line``), and its table candidates, best first."""

    energy_eV: float
    height: float
    candidates: tuple[tuple[CoreLevel, float], ...]  # (level, peak − level in eV)
    region_line: str | None = None
    sample_elements: frozenset[str] = frozenset()
    #: placed at the survey maximum inside a measured narrow region although no peak passed the threshold (answer of 2026-11-17)
    below_threshold: bool = False

    @property
    def label(self) -> str:
        """The text drawn on the plot: the region's line; else the best candidate of a measured element with "?"; else "?"."""
        if self.region_line:
            return self.region_line
        best = self.candidates[0][0] if self.candidates else None
        if best is not None and best.element in self.sample_elements:
            return f"{best.label}?"
        return "Auger?" if self.energy_eV > AUGER_BE_EV else "?"

    @property
    def hover(self) -> str:
        head = f"{self.energy_eV:.1f} eV · " + (f"in your {self.region_line} region" if self.region_line else "not in a narrow region")
        if self.below_threshold:
            head += " (the survey maximum in that window; below the detection threshold)"
        if self.energy_eV > AUGER_BE_EV and not self.region_line:
            head += (f" · above {AUGER_BE_EV:g} eV: probably an Auger peak (kinetic energy {AL_KA_EV - self.energy_eV:.1f} eV with "
                     f"Al Kα; {AUGER_NOTE})")
        if not self.candidates:
            return head + ("" if self.energy_eV > AUGER_BE_EV else " · no tabulated level within reach")
        cands = ", ".join(f"{c.label} ({d:+.1f} eV)" for c, d in self.candidates[:4])
        return f"{head} · nearest tabulated levels: {cands}"


def find_survey_peaks(be: np.ndarray, y: np.ndarray, min_sigma: float = 5.0, min_fraction: float = 0.005) -> list[tuple[float, float]]:
    """``(energy, height above its surroundings)`` of the survey peaks: maxima of the 5-point smoothed survey whose prominence rises
    above ``min_sigma`` noise σ and ``min_fraction`` of the largest prominence (surveys have strong backgrounds, so prominence, not
    height, is used). Highest prominence first."""
    from scipy.signal import find_peaks

    e = np.asarray(be, dtype=float)
    y = np.asarray(y, dtype=float)
    order = np.argsort(e)
    e, y = e[order], y[order]
    if e.size < 5:
        return []
    s = moving_mean(y, 5)
    idx, props = find_peaks(s, prominence=min_sigma * noise_sigma(y))
    if idx.size == 0:
        return []
    prom = props["prominences"]
    keep = prom >= min_fraction * float(prom.max())
    pairs = [(float(e[i]), float(p)) for i, p in zip(idx[keep], prom[keep], strict=True)]
    return sorted(pairs, key=lambda p: -p[1])


#: library entries named on hover within this distance of the point (eV, calibrated axis; the approved suggestion tolerance)
HOVER_LIBRARY_EV = 0.5
#: how many element-level candidates a hover lists
HOVER_LEVELS = 3


def hover_candidates(
    be_cal: np.ndarray,
    regions: list[tuple[str, float, float]],
    library: list[tuple[str, str, float, str]],
    sample_elements: set[str],
    photon_eV: float = AL_KA_EV,
) -> list[str]:
    """One hover text per point (answer of 2026-11-17, C), on the calibrated axis ``be_cal``, in this order:

    1. the sample's measured narrow regions whose window holds the point, and the user's chemical-state library entries
       ``(name, line, BE, source)`` within ``HOVER_LIBRARY_EV``;
    2. core levels of the Elam table within reach (8 eV for a measured element, 4 eV otherwise), marked "element-level candidate
       (± several eV)", measured elements first, then by distance;
    3. "Auger?" above ``AUGER_BE_EV`` (no Auger table is shipped).
    Lines are joined with ``<br>`` (Plotly hover text)."""
    import html as _html

    e = np.asarray(be_cal, dtype=float)
    levels = core_levels(photon_eV)
    lev_e = np.array([lv.energy_eV for lv in levels])
    measured = np.array([lv.element in sample_elements for lv in levels])
    reach = np.where(measured, max(MATCH_TOLERANCE_EV, SAMPLE_TOLERANCE_EV), MATCH_TOLERANCE_EV)
    out = []
    for x in e:
        parts = []
        regs = [line for line, lo, hi in regions if lo <= x <= hi]
        if regs:
            parts.append("in your " + ", ".join(dict.fromkeys(regs)) + " region")
        libs = sorted(((abs(x - be), name, line, be, src) for name, line, be, src in library if abs(x - be) <= HOVER_LIBRARY_EV))
        for _d, name, line, be, src in libs[:3]:
            parts.append(f"library: {_html.escape(name)} ({_html.escape(line)}, {be:g} eV, {_html.escape(src)}; Δ {x - be:+.2f} eV)")
        d = x - lev_e
        idx = np.nonzero(np.abs(d) <= reach)[0]
        if idx.size:
            order = sorted(idx, key=lambda i: (not measured[i], abs(d[i])))[:HOVER_LEVELS]
            cands = ", ".join(f"{levels[i].label} ({d[i]:+.1f} eV)" for i in order)
            parts.append(f"element-level candidate (± several eV): {cands}")
        if x > AUGER_BE_EV:
            parts.append(f"Auger? (kinetic energy {photon_eV - x:.1f} eV; no Auger table shipped)")
        out.append("<br>".join(parts) if parts else "no candidate")
    return out


def label_measured_lines(
    found: list[SurveyPeak], be: np.ndarray, y: np.ndarray, regions: list[tuple[str, float, float]], sample_elements: set[str]
) -> list[SurveyPeak]:
    """Every line with a measured narrow region gets a label on the survey, whatever the threshold (answer of 2026-11-17): a
    window that holds no labelled peak gets one at the survey's smoothed maximum inside it (``be`` on the same axis as the windows)."""
    e = np.asarray(be, dtype=float)
    order = np.argsort(e)
    s = moving_mean(np.asarray(y, dtype=float)[order], 5)
    e = e[order]
    have = {p.region_line for p in found if p.region_line}
    out = list(found)
    by_line: dict[str, tuple[float, float]] = {}
    for line, lo, hi in regions:  # copies of a line: the union of their windows
        a, b = by_line.get(line, (lo, hi))
        by_line[line] = (min(a, lo), max(b, hi))
    for line, (lo, hi) in by_line.items():
        if line in have:
            continue
        m = (e >= lo) & (e <= hi)
        if m.sum() < 3:
            continue
        i = int(np.argmax(np.where(m, s, -np.inf)))
        out.append(SurveyPeak(float(e[i]), float(s[i] - s[m].min()), (), line, frozenset(sample_elements), below_threshold=True))
    return out


def identify_peaks(
    peaks: list[tuple[float, float]],
    sample_elements: set[str] | None = None,
    tolerance_eV: float = MATCH_TOLERANCE_EV,
    photon_eV: float = AL_KA_EV,
    regions: list[tuple[str, float, float]] | None = None,
) -> list[SurveyPeak]:
    """The candidates of each peak (energies on the calibrated axis), ranked as in the module docstring. ``regions`` = the narrow
    regions of the sample as ``(line label, low eV, high eV)`` on the same axis: a peak inside one takes its line as label (the
    narrowest window wins when windows overlap)."""
    levels = core_levels(photon_eV)
    sample_elements = sample_elements or set()
    def reach(lv: CoreLevel) -> float:
        return max(tolerance_eV, SAMPLE_TOLERANCE_EV) if lv.element in sample_elements else tolerance_eV

    matches = [[(lv, pe - lv.energy_eV) for lv in levels if abs(pe - lv.energy_eV) <= reach(lv)] for pe, _h in peaks]
    explained: dict[str, int] = {}
    for m in matches:
        for el in {lv.element for lv, _d in m}:
            explained[el] = explained.get(el, 0) + 1
    out = []
    for (pe, h), m in zip(peaks, matches, strict=True):
        ranked = sorted(m, key=lambda c: (c[0].element not in sample_elements, -explained[c[0].element], abs(c[1])))
        inside = [(hi - lo, line) for line, lo, hi in (regions or []) if lo <= pe <= hi]
        out.append(SurveyPeak(pe, h, tuple(ranked), min(inside)[1] if inside else None, frozenset(sample_elements)))
    return out


__all__ = [
    "AL_KA_EV",
    "AUGER_BE_EV",
    "MATCH_TOLERANCE_EV",
    "NIST_XPS_LABEL",
    "NIST_XPS_URL",
    "SAMPLE_TOLERANCE_EV",
    "SOURCE_LABEL",
    "CoreLevel",
    "SurveyPeak",
    "core_levels",
    "find_survey_peaks",
    "hover_candidates",
    "identify_peaks",
    "label_measured_lines",
]
