"""DRT evolution over a series of spectra (Phase 9b.2): peak tracks, track names and the heatmap grid.

Pure functions on numpy / dataclasses (no UI, no storage). Design: ``docs/phase_9b2_design.md``.

Peak tracking links the peaks of consecutive spectra of one direction (discharge or charge) into tracks:

1. Candidates are *all* detected peaks of each spectrum, each with its ``robust`` flag.
2. A peak is linked to a track last seen in the previous spectrum or, with the gap tolerance, in one of the
   ``max_gap`` spectra before it, by optimal one-to-one assignment (Hungarian) on ``|log10(tau / tau_last)|``,
   allowed only up to ``gate`` decades. The distance is measured against the track's *last* position, so a slow
   drift is followed.
3. An unmatched peak starts a new track; a track not matched for more than ``max_gap`` spectra is closed.
4. Splitting follows from the one-to-one assignment (the closer peak continues the track, the other starts a new
   one); nothing is merged.

No physical meaning is attached to any track. A track is *faded* (shown, never hidden) when it is present in a
single spectrum or when no more than ``fade_share`` of its peaks are robust.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from kabal.core._lazy import lazy_func

linear_sum_assignment = lazy_func("scipy.optimize", "linear_sum_assignment")  # imported on first use

from kabal.core.analysis.drt import DRTPeak

TRACKING_VERSION = "1"
#: Largest ``|log10(tau)|`` step between consecutive links (same as the robustness window of the peaks).
LINK_GATE_DECADES = 0.25
#: A track may miss this many consecutive spectra and still be continued.
MAX_GAP = 1
#: Tracks with a robust share up to this value are faded (50 % included: the borderline cases).
FADE_ROBUST_SHARE = 0.5
#: Half width of a stored track-name band, in decades of tau.
NAME_BAND_DECADES = 0.25
DIRECTIONS = ("discharge", "charge")
#: Sentinel direction of a name that applies to both directions.
BOTH = "both"

_LABEL_RE = re.compile(r"^\s*(Before cycling|After (discharge|charge) (\d+))", re.IGNORECASE)


def classify_label(label: str) -> tuple[str, int]:
    """``(kind, cycle)`` of a spectrum label: kind is ``before`` (cycle 0), ``discharge``, ``charge`` or ``other``.

    The labels come from ``derive_eis_spectrum_labels`` (``Before cycling``, ``After discharge N``,
    ``After charge N``, optionally followed by `` · E V``); a Compare label may have a ``name: `` prefix.
    """
    text = (
        label.split(": ", 1)[1]
        if ": " in label and not label.lstrip().lower().startswith(("before", "after"))
        else label
    )
    m = _LABEL_RE.match(text)
    if not m:
        return "other", -1
    if m.group(1).lower().startswith("before"):
        return "before", 0
    return m.group(2).lower(), int(m.group(3))


@dataclass
class SeriesSpectrum:
    """One spectrum of a series: identity, position in the experiment and its peaks."""

    spectrum_id: str
    label: str
    kind: str  # before | discharge | charge | other
    cycle: int
    time_s: float
    e_dc_V: float | None
    peaks: list[DRTPeak] = field(default_factory=list)
    #: Dense DRT curve (tau in s, gamma in Ohm) for Cascade / Heatmap; not needed for tracking.
    tau: np.ndarray | None = None
    gamma: np.ndarray | None = None
    #: Measured frequency range (Hz) of the spectrum; the ends of the curve near it are "near the measurement limit".
    f_min_hz: float | None = None
    f_max_hz: float | None = None


def split_series(spectra: list[SeriesSpectrum], include_before: bool = False) -> dict[str, list[SeriesSpectrum]]:
    """Discharge and charge series, each in cycle (then time) order. ``Before cycling`` is prepended when asked."""
    ordered = sorted(spectra, key=lambda s: (s.cycle, s.time_s))
    before = [s for s in ordered if s.kind == "before"]
    out: dict[str, list[SeriesSpectrum]] = {}
    for d in DIRECTIONS:
        out[d] = (before if include_before else []) + [s for s in ordered if s.kind == d]
    return out


@dataclass
class Track:
    """Peaks linked across the spectra of one series. ``members`` maps series position -> peak."""

    members: dict[int, DRTPeak]
    track_id: int = 0  # 1-based, increasing median tau within the series

    @property
    def n(self) -> int:
        return len(self.members)

    @property
    def positions(self) -> list[int]:
        return sorted(self.members)

    @property
    def median_log10_tau(self) -> float:
        return float(np.median([math.log10(p.tau_s) for p in self.members.values()]))

    @property
    def tau_range(self) -> tuple[float, float]:
        taus = [p.tau_s for p in self.members.values()]
        return min(taus), max(taus)

    @property
    def robust_share(self) -> float:
        return sum(1 for p in self.members.values() if p.robust) / len(self.members)

    @property
    def near_limit(self) -> bool:
        """True when any member peak lies within half a decade of the measured frequency limits."""
        return any(p.near_limit for p in self.members.values())

    @property
    def single(self) -> bool:
        return len(self.members) == 1

    @property
    def gaps(self) -> list[int]:
        """Series positions inside the track's span where the track has no peak (bridged by the gap tolerance)."""
        pos = self.positions
        return [i for i in range(pos[0], pos[-1] + 1) if i not in self.members]

    def faded(self, fade_share: float = FADE_ROBUST_SHARE) -> bool:
        """Faded = present in one spectrum only, or robust share <= ``fade_share`` (borderline cases included)."""
        return self.single or self.robust_share <= fade_share

    @property
    def name_key(self) -> str:
        return f"T{self.track_id}"


def link_tracks(
    series_peaks: list[list[DRTPeak]],
    gate: float = LINK_GATE_DECADES,
    max_gap: int = MAX_GAP,
) -> list[Track]:
    """Link the peaks of consecutive spectra into tracks (see the module docstring).

    ``series_peaks[i]`` are the peaks of the i-th spectrum of the series (time order). Tracks are returned
    sorted by increasing median tau and numbered ``track_id = 1, 2, ...``.
    """
    tracks: list[Track] = []
    last_seen: list[int] = []
    for i, peaks in enumerate(series_peaks):
        active = [k for k in range(len(tracks)) if i - last_seen[k] <= max_gap + 1]
        used: set[int] = set()
        if active and peaks:
            big = 1e6
            cost = np.full((len(active), len(peaks)), big)
            for a, k in enumerate(active):
                ref = tracks[k].members[last_seen[k]]
                for b, p in enumerate(peaks):
                    d = abs(math.log10(p.tau_s / ref.tau_s))
                    if d <= gate:
                        cost[a, b] = d
            rows, cols = linear_sum_assignment(cost)
            for a, b in zip(rows, cols, strict=True):
                if cost[a, b] < big / 10:
                    k = active[a]
                    tracks[k].members[i] = peaks[b]
                    last_seen[k] = i
                    used.add(int(b))
        for b, p in enumerate(peaks):
            if b not in used:
                tracks.append(Track({i: p}))
                last_seen.append(i)
    tracks.sort(key=lambda t: t.median_log10_tau)
    for j, t in enumerate(tracks, 1):
        t.track_id = j
    return tracks


def track_series(
    spectra: list[SeriesSpectrum],
    include_before: bool = False,
    gate: float = LINK_GATE_DECADES,
    max_gap: int = MAX_GAP,
) -> dict[str, tuple[list[SeriesSpectrum], list[Track]]]:
    """Tracks per direction: ``{direction: (series, tracks)}`` (an empty series gives no tracks)."""
    out: dict[str, tuple[list[SeriesSpectrum], list[Track]]] = {}
    for d, series in split_series(spectra, include_before).items():
        out[d] = (series, link_tracks([s.peaks for s in series], gate, max_gap))
    return out


@dataclass
class EvoGroup:
    """The spectra of one experiment (with their DRT curves and peaks), in the order they were shown."""

    experiment_id: str
    name: str
    spectra: list[SeriesSpectrum]
    color: str | None = None  # experiment colour in Compare; None in the Experiment view
    #: Free-text provenance lines for exports (lambda, KK threshold, engine, ...).
    meta: list[str] = field(default_factory=list)


@dataclass
class GroupTracks:
    """Tracks of one experiment per direction: ``{direction: (series, tracks, assigned names)}``."""

    group: EvoGroup
    by_direction: dict[str, tuple[list[SeriesSpectrum], list[Track], dict[int, TrackName]]] = field(
        default_factory=dict
    )


# ---------------------------------------------------------------------------------------------------- names


@dataclass(frozen=True)
class TrackName:
    """A user's name for the tracks of an experiment near ``log10_tau_center`` (within ``half_width`` decades)."""

    log10_tau_center: float
    name: str
    direction: str = BOTH  # BOTH | discharge | charge
    half_width: float = NAME_BAND_DECADES


def assign_names(tracks: list[Track], direction: str, names: list[TrackName]) -> dict[int, TrackName]:
    """Map ``track_id`` -> the stored name band it carries.

    A band names the track of this direction whose median log10 tau is nearest to its centre and within its
    half width; a track carries at most one name (the nearest band wins), a band names at most one track.
    """
    applicable = [n for n in names if n.direction in (BOTH, direction) and n.name.strip()]
    pairs: list[tuple[float, int, int]] = []
    for bi, band in enumerate(applicable):
        for t in tracks:
            d = abs(t.median_log10_tau - band.log10_tau_center)
            if d <= band.half_width:
                pairs.append((d, bi, t.track_id))
    pairs.sort()
    out: dict[int, TrackName] = {}
    taken: set[int] = set()
    for _d, bi, tid in pairs:
        if tid in out or bi in taken:
            continue
        out[tid] = applicable[bi]
        taken.add(bi)
    return out


def display_name(track: Track, assigned: dict[int, TrackName]) -> str:
    """The stored name of a track, else ``T<id>``."""
    band = assigned.get(track.track_id)
    return band.name.strip() if band else track.name_key


# ---------------------------------------------------------------------------------------------------- heatmap


def heatmap_grid(
    curves: list[tuple[np.ndarray, np.ndarray]], n_grid: int = 400, grid: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Resample DRT curves onto one common log10(tau) grid: ``(log10_tau, Z[n_grid, n_curves])``.

    The grid spans the union of the curves' ranges unless ``grid`` (log10 tau values) is given, which lets several
    panels share one grid.

    Each curve ``(tau, gamma)`` covers the tau range of its own spectrum; it is interpolated linearly in log10
    tau *inside* that range only. Outside it the cell is NaN (blank), never extrapolated. Nothing is
    interpolated between spectra (every curve is its own column).
    """
    if not curves:
        return np.array([]), np.zeros((0, 0))
    if grid is None:
        lo = min(float(np.log10(np.min(t))) for t, _ in curves)
        hi = max(float(np.log10(np.max(t))) for t, _ in curves)
        grid = np.linspace(lo, hi, n_grid)
    z = np.full((len(grid), len(curves)), np.nan)
    for j, (tau, gamma) in enumerate(curves):
        lt = np.log10(np.asarray(tau, dtype=float))
        order = np.argsort(lt)
        lt, g = lt[order], np.asarray(gamma, dtype=float)[order]
        inside = (grid >= lt[0] - 1e-12) & (grid <= lt[-1] + 1e-12)
        z[inside, j] = np.interp(grid[inside], lt, g)
    return grid, z
