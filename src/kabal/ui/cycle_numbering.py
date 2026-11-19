""""Treat cycle N as cycle 1" in the side panel of Analyze and Compare (user's request of 2026-11-17).

One row per plotted experiment: ``<name>  Treat cycle [ N ] as cycle 1``. N = 1 is the file's own numbering. A larger N renumbers
every cycling plot of that experiment (voltage profile, dQ/dV, capacity and CE, retention, rate capability) and hides the earlier
cycles; the file's number stays in the tooltips (``File cycle = cycle + N - 1``). When cycle 1 is only a partial cycle (below 50 % of
the median capacity, the project's threshold) the box suggests the first full cycle in amber; nothing is stored until the user
confirms. The value is stored with the experiment (``RateSettings.first_cycle``) and saved in the PlotSpec of a ☆ panel.

The rows are made by :class:`CycleNumbering`; the host supplies ``numbering_experiments()`` (``[(experiment id, name)]``) and
``set_first_cycle(experiment id, cycle, confirmed)`` (stores it and redraws).
"""

from __future__ import annotations

import html
import logging
from dataclasses import replace
from typing import Any

import panel as pn

from kabal.core.analysis.cycle_origin import hidden_cycles, suggest_first_cycle
from kabal.core.analysis.retention_ref import get_thresholds

logger = logging.getLogger(__name__)

_SMALL = (
    ".bk-btn { height: 28px !important; padding: 0 10px !important; font-size: 12.5px !important; background: #ffffff !important; "
    "color: #1f3a5f !important; border: 1px solid #8a8f98 !important; border-radius: 6px !important; box-shadow: none !important; }"
)
TIP = (
    "Say which cycle of the file is the first real one. Every plot of this experiment is numbered from it and the earlier cycles are "
    "hidden; the file's own number stays in the tooltips (File cycle = cycle + N − 1). 1 = the file's numbering."
)


def stored_first_cycle(catalog: Any, exp_id: str) -> tuple[int, bool]:
    """``(first cycle, confirmed)`` stored for an experiment (``(1, False)`` when none)."""
    if catalog is None:
        return 1, False
    try:
        rs = catalog.rate_settings(exp_id)
    except Exception:  # an unreadable setting never breaks the panel; logged
        logger.exception("Could not read the first cycle of %s", exp_id)
        return 1, False
    return int(rs.first_cycle), bool(rs.first_cycle_confirmed)


def store_first_cycle(catalog: Any, exp_id: str, cycle: int, confirmed: bool) -> None:
    """Store ``cycle`` (1 clears it) with the experiment; the retention reference and the excluded cycles are stored as the file's cycle numbers, so they keep pointing at the same
    physical cycle (``RateSettings.shown_reference`` / ``shown_excluded`` give the renumbered view)."""
    rs = catalog.rate_settings(exp_id)
    n = max(int(cycle or 1), 1)
    catalog.set_rate_settings(exp_id, replace(rs, first_cycle=n, first_cycle_confirmed=bool(n > 1 and confirmed)))
    logger.info("First cycle of %s: %s (%s)", exp_id, n, "confirmed" if confirmed else "unconfirmed")


def suggestion_for(catalog: Any, exp_id: str) -> tuple[int | None, str]:
    """The suggested first cycle of an experiment from its cycle summary in the file's own numbering, with the reason."""
    if catalog is None:
        return None, ""
    try:
        from kabal.core.analysis.efficiency import compute_cycle_summary_cached

        exp = catalog.get_experiment(exp_id) or {}
        df = catalog.get_experiment_timeseries(exp_id, apply_origin=False)
        if df is None or df.empty:
            return None, ""
        _sum, rows = compute_cycle_summary_cached(
            df=df, first_half_cycle=exp.get("first_half_cycle") or "discharge", mode="nominal",
            active_mass_g=exp.get("active_mass_g"), area_cm2=exp.get("area_cm2"), reference_mass_g=None,
        )  # fmt: skip
        partial, _high = get_thresholds(catalog)
        return suggest_first_cycle(rows, "discharge", partial / 100.0)
    except Exception:  # a suggestion is never worth breaking the panel; logged
        logger.exception("Could not suggest the first cycle of %s", exp_id)
        return None, ""


def earlier_rows(
    catalog: Any, exp_id: str, exp: dict[str, Any], *, first: int, mode: str, active_mass_g: float | None, area_cm2: float | None,
    reference_mass_g: float | None, basis: str, ref_cycle: int | None, shown_rows: list[Any], potential_window: Any = None,
) -> list[Any]:
    """Summary rows of the cycles that "Treat cycle N as cycle 1" hides, for the grey ✕ of Capacity & CE and Retention (2026-11-18).

    The rows carry the shown numbers (``file cycle − (N − 1)``, so zero and below) and a retention against the experiment's
    reference cycle (``ref_cycle``, in the shown numbering, found in ``shown_rows``). Empty when nothing is hidden or on any error
    (logged): the plot then simply has no grey points. ``first`` is the numbering in force (the experiment's stored one, or the one a
    dashboard panel saved).
    """
    if first <= 1:
        return []
    try:
        from kabal.core.analysis.efficiency import compute_cycle_summary_cached
        from kabal.core.analysis.retention_ref import _q

        raw = catalog.get_experiment_timeseries(exp_id, apply_origin=False)
        if raw is None or raw.empty or "cycle" not in raw.columns:
            return []
        sub = raw[(raw["cycle"] > 0) & (raw["cycle"] < first)]
        if sub.empty:
            return []
        _sum, rows = compute_cycle_summary_cached(
            df=sub, first_half_cycle=exp.get("first_half_cycle") or "discharge", mode=mode, active_mass_g=active_mass_g,
            area_cm2=area_cm2, reference_mass_g=reference_mass_g, potential_window=potential_window,
        )  # fmt: skip
        ref = next((r for r in shown_rows if ref_cycle is not None and int(r.cycle) == int(ref_cycle)), None)
        q_ref = _q(ref, basis) if ref is not None else 0.0
        k = first - 1
        out = []
        for r in rows:
            q = _q(r, basis)
            pct = q / q_ref * 100.0 if q_ref > 1e-9 and q > 1e-9 else None
            out.append(replace(r, cycle=int(r.cycle) - k, retention_pct=pct))
        return out
    except Exception:  # the grey points are decoration; logged
        logger.exception("Could not summarise the cycles hidden before cycle 1 of %s", exp_id)
        return []


class CycleNumbering:
    """The "Treat cycle N as cycle 1" rows of one side panel."""

    def __init__(self, host: Any) -> None:
        self.host = host
        self._silent = False
        self.box = pn.Column(
            margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-cycle-numbering"], visible=False,
        )  # fmt: skip
        self._rows: dict[str, dict[str, Any]] = {}

    def sync(self) -> None:
        """Rebuild the rows for the experiments the host plots now (cheap: one small row each)."""
        get = getattr(self.host, "numbering_experiments", None)
        exps: list[tuple[str, str]] = list(get()) if get is not None else []
        catalog = getattr(self.host, "catalog", None)
        if catalog is None or not exps:
            self.box.objects = []
            self.box.visible = False
            self._rows = {}
            return
        self._silent = True
        try:
            objects: list[Any] = [
                pn.pane.HTML(
                    f"<div style='font-size:13px; font-weight:600; color:#1c1d1f;' title='{html.escape(TIP, quote=True)}'>Cycle numbering</div>",
                    margin=(0, 0, 2, 0),
                )
            ]
            self._rows = {}
            for eid, name in exps:
                first, confirmed = stored_first_cycle(catalog, eid)
                sug, why = suggestion_for(catalog, eid)
                note = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-cycle-numbering-note"])
                spin = pn.widgets.IntInput(
                    name=f"{name}: treat cycle … as cycle 1" if len(exps) > 1 else "Treat cycle … as cycle 1", value=first, start=1,
                    sizing_mode="stretch_width", margin=(2, 0, 0, 0), css_classes=["kabal-cycle-first"], description=TIP,
                )  # fmt: skip
                confirm = pn.widgets.Button(
                    name="✓ Confirm", margin=(4, 8, 0, 0), css_classes=["kabal-cycle-first-confirm"], stylesheets=[_SMALL], visible=False,
                    description="Keep this numbering (it stays amber until confirmed)",
                )  # fmt: skip
                use = pn.widgets.Button(
                    name=f"Use cycle {sug}", margin=(4, 8, 0, 0), css_classes=["kabal-cycle-first-use"], stylesheets=[_SMALL],
                    visible=False, description="Treat the suggested first full cycle as cycle 1",
                )  # fmt: skip
                reset = pn.widgets.Button(
                    name="Reset to the file's numbering", margin=(4, 0, 0, 0), css_classes=["kabal-cycle-first-reset"], stylesheets=[_SMALL],
                    visible=False,
                )  # fmt: skip
                spin.param.watch(lambda e, i=eid: self._set(i, int(e.new or 1), False), "value")
                confirm.on_click(lambda _e, i=eid, w=spin: self._set(i, int(w.value or 1), True))
                use.on_click(lambda _e, i=eid, c=sug: self._set(i, int(c or 1), False))
                reset.on_click(lambda _e, i=eid: self._set(i, 1, False))
                self._rows[eid] = {"spin": spin, "note": note, "confirm": confirm, "use": use, "reset": reset}
                objects += [spin, note, pn.Row(confirm, use, reset, margin=0, css_classes=["kabal-cycle-numbering-actions"])]
                self._show(eid, first, confirmed, sug, why)
            self.box.objects = objects
            self.box.visible = True
        finally:
            self._silent = False

    def _show(self, eid: str, first: int, confirmed: bool, sug: int | None, why: str) -> None:
        """The note and the buttons of one row for its stored state (amber while a value is a suggestion or unconfirmed)."""
        r = self._rows[eid]
        catalog = getattr(self.host, "catalog", None)
        hidden: list[int] = []
        if first > 1 and catalog is not None:
            try:
                hidden = hidden_cycles(catalog.get_experiment_timeseries(eid, apply_origin=False), first)
            except Exception:  # only the note is lost; logged
                logger.exception("Could not list the hidden cycles of %s", eid)
        if first > 1:
            amber = not confirmed
            text = (
                f"Cycle {first} of the file is cycle 1; cycle{'s' if len(hidden) != 1 else ''} "
                f"{', '.join(str(c) for c in hidden) if hidden else 'before it'} hidden. File cycle = cycle + {first - 1}."
                + (" Not confirmed yet." if amber else "")
            )
            color = "#b45309" if amber else "#5b5e64"
        elif sug is not None:
            text, color = f"{why}. Suggestion: treat cycle {sug} as cycle 1.", "#b45309"
            amber = True
        else:
            text, color, amber = "", "#5b5e64", False
        r["note"].object = f"<div style='font-size:12px; line-height:1.4; color:{color};'>{html.escape(text)}</div>" if text else ""
        r["confirm"].visible = first > 1 and not confirmed
        r["use"].visible = first == 1 and sug is not None
        r["reset"].visible = first > 1
        del amber

    def _set(self, eid: str, cycle: int, confirmed: bool) -> None:
        if self._silent:
            return
        catalog = getattr(self.host, "catalog", None)
        if catalog is None:
            return
        try:
            store_first_cycle(catalog, eid, cycle, confirmed)
        except Exception:  # shown to the user, never silent
            logger.exception("Could not store the first cycle of %s", eid)
            notify = getattr(self.host, "notify_warning", None)
            if notify is not None:
                notify(f"Could not store the cycle numbering: {cycle}")
            return
        apply = getattr(self.host, "set_first_cycle", None)
        if apply is not None:
            apply(eid, cycle, confirmed)
        self.sync()


__all__ = ["TIP", "CycleNumbering", "store_first_cycle", "stored_first_cycle", "suggestion_for"]
