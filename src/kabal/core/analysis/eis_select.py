"""Which EIS spectra are shown (Phase 9b.3): the shared spectrum filter and the compact card's selection.

Pure functions (no UI, no storage). The label of a spectrum (``Before cycling``, ``After discharge N``,
``After charge N``) tells where it lies in the cycling; ``classify_label`` reads it.

* **Workspace**: a *filter* (``All | Before cycling | After discharge | After charge | Potential window``) is applied
  first, then the All / One / Pick selection picks from the filtered list.
* **Compact card**: no selection of its own. It follows the Experiment view's Cycles and Direction controls
  (``card_spectra``); the workspace opens initialised from that state (``workspace_init_from_card``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from kabal.core.analysis.drt_tracking import classify_label
from kabal.core.analysis.profiles import parse_cycle_spec

FILTERS = ("All", "Before cycling", "After discharge", "After charge", "Potential window")
DEFAULT_WINDOW_TOL_V = 0.05
_KIND_OF_FILTER = {"Before cycling": "before", "After discharge": "discharge", "After charge": "charge"}
#: Direction control of the Experiment view -> kinds of spectra it keeps.
_DIRECTION_KINDS = {"Both": ("discharge", "charge"), "Discharge": ("discharge",), "Charge": ("charge",)}
_DIRECTION_WORDS = {"Both": "after discharge and charge", "Discharge": "after discharge", "Charge": "after charge"}


@dataclass(frozen=True)
class SpectrumFilter:
    """The spectrum filter of the EIS workspace (saved per project)."""

    mode: str = "All"
    target_V: float | None = None
    tol_V: float = DEFAULT_WINDOW_TOL_V

    def __post_init__(self) -> None:
        if self.mode not in FILTERS:
            raise ValueError(f"Unknown spectrum filter {self.mode!r}")


def _kind(spec: Any, labels: Mapping[str, str]) -> tuple[str, int]:
    return classify_label(labels.get(spec.spectrum_id, ""))


def in_potential_window(e_dc_V: float | None, target_V: float, tol_V: float) -> bool:
    """True when ``e_dc_V`` is within ``target_V`` +- ``tol_V`` (limits included)."""
    return e_dc_V is not None and abs(float(e_dc_V) - target_V) <= abs(tol_V) + 1e-9


def filter_spectra(specs: Sequence[Any], labels: Mapping[str, str], flt: SpectrumFilter) -> list[Any]:
    """Spectra passing ``flt``, in the given order. A potential window without a target keeps everything."""
    if flt.mode == "All":
        return list(specs)
    if flt.mode == "Potential window":
        if flt.target_V is None:
            return list(specs)
        return [s for s in specs if in_potential_window(s.e_dc_V, flt.target_V, flt.tol_V)]
    want = _KIND_OF_FILTER[flt.mode]
    return [s for s in specs if _kind(s, labels)[0] == want]


def select_from_filtered(filtered: Sequence[Any], mode: str, one_index: int, pick_spec: str) -> list[Any]:
    """The All / One / Pick selection (1-based positions) applied to the already filtered list."""
    n = len(filtered)
    if n == 0:
        return []
    if mode == "All":
        return list(filtered)
    if mode == "One":
        return [filtered[max(1, min(one_index, n)) - 1]]
    if not pick_spec:
        return list(filtered[: min(5, n)])
    chosen = [filtered[i - 1] for i in parse_cycle_spec(pick_spec, list(range(1, n + 1))) if 1 <= i <= n]
    return chosen or list(filtered[:1])


def card_spectra(
    specs: Sequence[Any], labels: Mapping[str, str], cycles: Sequence[int] | None, direction: str
) -> list[Any]:
    """Spectra of the compact card, from the Experiment view's Cycles and Direction.

    ``cycles`` None means Cycles = All: every spectrum (``Before cycling`` included) of the chosen direction,
    all of them when the direction is Both. With cycles given: the spectra after the discharge and / or charge
    of those cycles (``Before cycling`` belongs to no cycle and is not shown).
    """
    kinds = _DIRECTION_KINDS.get(direction, _DIRECTION_KINDS["Both"])
    if cycles is None:
        if direction == "Both":
            return list(specs)
        return [s for s in specs if _kind(s, labels)[0] in kinds]
    wanted = {int(c) for c in cycles}
    out = []
    for s in specs:
        kind, cycle = _kind(s, labels)
        if kind in kinds and cycle in wanted:
            out.append(s)
    return out


def format_cycles(cycles: Sequence[int] | None) -> str:
    """``all cycles``, ``cycle 2``, ``cycles 1–3`` or ``cycles 1, 3, 7``."""
    if cycles is None:
        return "all cycles"
    cs = sorted({int(c) for c in cycles})
    if not cs:
        return "no cycles"
    if len(cs) == 1:
        return f"cycle {cs[0]}"
    if cs[-1] - cs[0] + 1 == len(cs):
        return f"cycles {cs[0]}–{cs[-1]}"
    return "cycles " + ", ".join(str(c) for c in cs)


def card_status_text(n_shown: int, cycles: Sequence[int] | None, direction: str) -> str:
    """Status line of the card, e.g. ``3 spectra · after discharge · cycles 1–3``."""
    word = "spectrum" if n_shown == 1 else "spectra"
    where = "incl. Before cycling" if cycles is None and direction == "Both" else _DIRECTION_WORDS.get(direction, "")
    return f"{n_shown} {word} · {where} · {format_cycles(cycles)}"


def compress_positions(positions: Sequence[int]) -> str:
    """``[1, 2, 3, 5]`` -> ``1-3, 5`` (the Pick syntax)."""
    ps = sorted({int(p) for p in positions})
    parts: list[str] = []
    i = 0
    while i < len(ps):
        j = i
        while j + 1 < len(ps) and ps[j + 1] == ps[j] + 1:
            j += 1
        parts.append(str(ps[i]) if i == j else f"{ps[i]}-{ps[j]}")
        i = j + 1
    return ", ".join(parts)


def workspace_init_from_card(
    specs: Sequence[Any], labels: Mapping[str, str], cycles: Sequence[int] | None, direction: str
) -> tuple[str, str, str]:
    """``(filter mode, selection mode, pick text)`` that make the workspace show what the card shows.

    The filter follows Direction (Both: All). Cycles All selects All; otherwise Pick lists the positions of
    the card's spectra in the filtered list.
    """
    mode = {"Discharge": "After discharge", "Charge": "After charge"}.get(direction, "All")
    if cycles is None:
        return mode, "All", ""
    filtered = filter_spectra(specs, labels, SpectrumFilter(mode))
    shown = {s.spectrum_id for s in card_spectra(specs, labels, cycles, direction)}
    positions = [i + 1 for i, s in enumerate(filtered) if s.spectrum_id in shown]
    if not positions:
        return mode, "All", ""
    return mode, "Pick...", compress_positions(positions)


def match_text(n_match: int) -> str:
    """``N spectra match`` (potential window feedback)."""
    return f"{n_match} spectrum matches" if n_match == 1 else f"{n_match} spectra match"
