"""Which reference cycle the retention of each experiment is computed against (2026-11-17), for the Experiment view, Compare and the
Dashboard. One rule, in this order:

1. the plot's fixed cycle (the Retention box's "Reference cycle", when it is not 0 = "each experiment's own");
2. the cycle a dashboard panel saved for that experiment (``analysis.reference_cycles``, so a panel keeps its look);
3. the experiment's stored reference (``RateSettings.retention_ref_cycle``; amber until confirmed);
4. the suggestion (``core.analysis.retention_ref.suggest_reference``): the first full cycle when cycle 1 is partial (amber, "first
   full cycle, suggested"), else the first cycle.

Every plotted experiment gets a :class:`ResolvedReference`; the views list them under the plot, amber when a value is a suggestion or
unconfirmed, with the "check the reference cycle" warning when retention exceeds 110 %.
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from typing import Any

from kabal.core.analysis.retention_ref import apply_reference, get_thresholds, high_retention, suggest_reference

logger = logging.getLogger(__name__)

SOURCE_TEXT = {
    "plot": "fixed for this plot",
    "panel": "as saved with the panel",
    "stored": "chosen",
    "suggested": "first full cycle, suggested",
    "default": "first cycle",
}


@dataclass(frozen=True)
class ResolvedReference:
    exp_id: str
    name: str
    cycle: int | None
    source: str
    amber: bool
    reason: str = ""
    high_pct: float | None = None
    #: the project's high-retention threshold (%) the warning was judged against
    high_limit: float = 110.0

    def text(self) -> str:
        if self.cycle is None:
            return f"{self.name}: no cycle with a capacity"
        bits = f"{self.name}: retention vs cycle {self.cycle} ({SOURCE_TEXT.get(self.source, self.source)}"
        if self.source == "stored" and self.amber:
            bits += ", unconfirmed"
        bits += ")"
        if self.source == "suggested" and self.reason:
            bits += f": {self.reason}"
        if self.high_pct is not None:
            bits += f". Retention reaches {self.high_pct:.0f} % (> {self.high_limit:.0f} %): check the reference cycle"
        return bits


def stored_reference(catalog: Any, exp_id: str) -> tuple[int | None, bool]:
    """``(stored cycle, confirmed)`` of an experiment (``(None, False)`` without a catalog or a stored value)."""
    if catalog is None:
        return None, False
    try:
        rs = catalog.rate_settings(exp_id)
    except Exception:
        logger.exception("Could not read the reference cycle of %s", exp_id)
        return None, False
    shown = rs.shown_reference()  # stored in file numbers, shown renumbered
    return shown, bool(rs.retention_ref_confirmed) and shown is not None


def set_stored_reference(catalog: Any, exp_id: str, cycle: int | None, confirmed: bool) -> None:
    """Store an experiment's reference cycle given in the shown numbering (``None`` clears it: the suggestion applies again).
    It is stored as the file's cycle number."""
    from dataclasses import replace

    rs = catalog.rate_settings(exp_id)
    file_cycle = rs.file_cycle(int(cycle)) if cycle else None
    catalog.set_rate_settings(exp_id, replace(rs, retention_ref_cycle=file_cycle, retention_ref_confirmed=bool(cycle) and confirmed))


def resolve(
    catalog: Any, exp_id: str, name: str, rows: list[Any], basis: str, forced: int = 0, panel_map: dict[str, Any] | None = None,
    skip_partial: bool = True,
) -> tuple[list[Any], ResolvedReference]:
    """The rows with retention against the experiment's reference, and that reference (see the module doc)."""
    amber = False
    reason = ""
    partial_pct, high_limit = get_thresholds(catalog)
    if forced and int(forced) > 0:
        cycle, source = int(forced), "plot"
    elif panel_map and exp_id in panel_map and _cycle_of(panel_map[exp_id]):
        cycle, source = _cycle_of(panel_map[exp_id]), "panel"
    else:
        stored, confirmed = stored_reference(catalog, exp_id)
        if stored is not None:
            cycle, source, amber = int(stored), "stored", not confirmed
        else:
            sug = suggest_reference(rows, basis, partial_pct / 100.0)
            if sug.partial_first and not skip_partial:  # "Skip partial first cycle" is off: the first cycle with a capacity, as it is
                cycle = next((int(r.cycle) for r in sorted(rows, key=lambda r: r.cycle) if r.q_discharge_Ah > 0 or r.q_charge_Ah > 0), 1)
                source = "default"
            else:
                cycle = sug.cycle or 1
                source = "suggested" if sug.partial_first else "default"
                amber, reason = sug.partial_first, sug.reason
    out, used = apply_reference(rows, cycle, basis)
    return out, ResolvedReference(exp_id, name, used, source, amber, reason, high_retention(out, high_limit), high_limit)


def _cycle_of(v: Any) -> int | None:
    if isinstance(v, dict):
        v = v.get("cycle")
    return int(v) if isinstance(v, int) and not isinstance(v, bool) and v >= 1 else None


def notes_html(refs: list[ResolvedReference]) -> str:
    """One line per experiment: muted when settled, amber when suggested / unconfirmed or retention > 110 %."""
    lines = []
    for r in refs:
        warn = r.amber or r.high_pct is not None
        color = "#b45309" if warn else "#5b5e64"
        lines.append(f"<div style='font-size:12px; line-height:1.4; color:{color};'>{html.escape(r.text())}</div>")
    return "".join(lines)


def panel_map(refs: list[ResolvedReference]) -> dict[str, dict[str, int]]:
    """``{experiment id: {"cycle": n}}`` for ``analysis.reference_cycles`` of a saved panel."""
    return {r.exp_id: {"cycle": int(r.cycle)} for r in refs if r.cycle is not None}


__all__ = ["ResolvedReference", "notes_html", "panel_map", "resolve", "set_stored_reference", "stored_reference"]
