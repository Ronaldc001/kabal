"""Step ④ Quantify of the XPS card (Phase 14d; design section 8, ``docs/ui_style.md`` "The XPS card").

Three read-only tables, each with one help sentence: the chemical-state shares of the region shown (from its fit), the sample's lines
with their areas and, when the user has entered sensitivity factors, atomic %; and the chemical states of the whole sample. The RSF
table is a project setting edited in a small popover (line, RSF, source); no factor is assumed by the app.
"""

from __future__ import annotations

import html
import math
from typing import TYPE_CHECKING, Any

import pandas as pd
import panel as pn

from kabal.core.xps.quant import SensitivityFactor
from kabal.storage.xps import XpsStoreError

if TYPE_CHECKING:
    from kabal.ui.xps_section import XpsSection

HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64; margin:0;'>{}</div>"
AMBER = "<div style='font-size:12.5px; line-height:1.4; color:#b45309;'>{}</div>"
TITLE = "<div style='font-size:13px; font-weight:700; color:#1f3a5f;'>{}</div>"

CONTROL_HELP = {
    "rsf": "Sensitivity factors…: the relative sensitivity factor (RSF) of each line, with its source, for this project. Atomic % "
    "appears once every line of the sample has one.",
    "region": "Shares of this region: the fitted areas of the components with the same chemical-state name, added, as % of all "
    "components (± 1σ from the fit, correlations included).",
    "sample": "Lines of this sample: area = data minus background integrated over the background range; atomic % = (area / RSF) "
    "over the sum for the included lines, once each has an RSF and all were measured at one pass energy.",
    "species": "Chemical states of this sample: the share of each state in its line and, with an RSF, its atomic % (line atomic % × "
    "share). These names are what Compare follows across samples.",
    "rsf_table": "One row per line, named as in the region list (e.g. S 2p, Ti 2p). Type the RSF of your instrument and where it "
    "comes from; an empty RSF leaves the line out.",
}
REGION_COLUMNS = ["Chemical state", "Components", "Area", "Share (%)", "± 1σ (%)"]
SAMPLE_COLUMNS = ["Include", "Line", "File", "PE (eV)", "Area (c/s·eV)", "RSF", "Atomic %", "Fit"]
MUTED = "<div style='font-size:12px; line-height:1.35; color:#5b5e64;'>{}</div>"
SPECIES_COLUMNS = ["Line", "Chemical state", "Share of line (%)", "± 1σ (%)", "Atomic %", "± 1σ (at. %)"]
RSF_COLUMNS = ["Line", "RSF", "Source"]


def _help(key: str) -> pn.pane.HTML:
    return pn.pane.HTML(
        HELP.format(html.escape(CONTROL_HELP[key])), margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-help"]
    )


def _pct(v: float | None, digits: int = 1) -> str:
    return "—" if v is None or not math.isfinite(v) else f"{v:.{digits}f}"


def _num(v: Any) -> float | None:
    try:
        f = float(str(v).strip().replace("−", "-").replace(",", "."))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _table(columns: list[str], css: str) -> pn.widgets.Tabulator:
    return pn.widgets.Tabulator(
        pd.DataFrame(columns=columns), show_index=False, sizing_mode="stretch_width", theme="simple", layout="fit_data_stretch",
        disabled=True, margin=(4, 0, 0, 0), css_classes=[css],
    )  # fmt: skip


class QuantStep:
    """The widgets of step ④; ``section`` gives the store, the sample and the region shown."""

    def __init__(self, section: XpsSection) -> None:
        self.s = section
        self.last: dict[str, Any] | None = None
        self.rsf_btn = pn.widgets.Button(name="Sensitivity factors…", button_type="default", margin=(0, 8, 0, 0),
                                         css_classes=["kabal-xps-quant-rsf"])  # fmt: skip
        self.region_title = pn.pane.HTML("", margin=(10, 0, 0, 0), sizing_mode="stretch_width")
        self.region_note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-quant-region-note"])
        self.region_table = _table(REGION_COLUMNS, "kabal-xps-quant-region")
        self.sample_table = pn.widgets.Tabulator(
            pd.DataFrame(columns=SAMPLE_COLUMNS), show_index=False, sizing_mode="stretch_width", theme="simple",
            layout="fit_data_stretch", margin=(4, 0, 0, 0), css_classes=["kabal-xps-quant-sample"],
            editors={**{c: None for c in SAMPLE_COLUMNS if c != "Include"}, "Include": {"type": "tickCross"}},
            formatters={"Include": {"type": "tickCross"}},
            header_tooltips={"Include": "Tick to include the line in atomic %; the included lines are normalised to 100 %"},
        )  # fmt: skip
        self._filling = False
        self.sample_table.on_edit(lambda e: self.s._safe(lambda: self.on_sample_edit(e.column, e.row, e.value)))
        self.sample_note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-quant-sample-note"])
        self.species_table = _table(SPECIES_COLUMNS, "kabal-xps-quant-species")

        self.rsf_table = pn.widgets.Tabulator(
            pd.DataFrame(columns=RSF_COLUMNS), show_index=False, sizing_mode="stretch_width", theme="simple", layout="fit_columns",
            css_classes=["kabal-xps-rsf-table"],
            header_tooltips={"RSF": "Relative sensitivity factor of the line for your instrument", "Source": "Where the value comes from"},
        )  # fmt: skip
        self.rsf_add = pn.widgets.Button(name="+ Line", button_type="light", margin=(6, 8, 0, 0))
        self.rsf_save = pn.widgets.Button(name="Save", button_type="primary", margin=(6, 8, 0, 0), css_classes=["kabal-xps-rsf-save"])
        self.rsf_close = pn.widgets.Button(name="Close", button_type="light", margin=(6, 0, 0, 0))
        self.rsf_popover = pn.Column(
            pn.pane.HTML(TITLE.format("Sensitivity factors (this project)"), margin=0), self.rsf_table, _help("rsf_table"),
            pn.Row(self.rsf_add, self.rsf_save, self.rsf_close, margin=0),
            visible=False, sizing_mode="stretch_width", margin=(8, 0, 0, 0), css_classes=["kabal-xps-rsf-popover"],
            styles={"background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "8px", "padding": "10px",
                    "box-shadow": "0 8px 24px rgba(15, 23, 42, 0.12)"},
        )  # fmt: skip

        self.panel = pn.Column(
            pn.Row(self.rsf_btn, margin=0), _help("rsf"), self.rsf_popover,
            self.region_title, self.region_table, self.region_note, _help("region"),
            pn.pane.HTML(TITLE.format("Lines of this sample"), margin=(12, 0, 0, 0)), self.sample_table, self.sample_note,
            _help("sample"),
            pn.pane.HTML(TITLE.format("Chemical states of this sample"), margin=(12, 0, 0, 0)), self.species_table, _help("species"),
            margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-step-quant"],
        )  # fmt: skip

        self.rsf_btn.on_click(lambda _e: self.s._safe(self.toggle_rsf_table))
        self.rsf_add.on_click(lambda _e: self.s._safe(self._add_rsf_row))
        self.rsf_save.on_click(lambda _e: self.s._safe(self.save_rsf_table))
        self.rsf_close.on_click(lambda _e: setattr(self.rsf_popover, "visible", False))

    def help_panes(self) -> list[Any]:
        """The longer explanations of this step (shown behind ⓘ)."""
        from kabal.ui.xps_fit_step import collect_help

        return collect_help(self.panel)

    @property
    def _ctx(self) -> tuple[Any, str, str]:
        store, acq, key = self.s.store, self.s.acquisition, self.s.current_region
        if store is None or acq is None or key is None:
            raise XpsStoreError("No XPS region shown.")
        return store, acq.acq_id, key

    def on_sample_edit(self, column: str, row: int, value: Any) -> None:
        """The Include tick of a line (row = position in the table, which follows ``quantify``'s line order)."""
        if column != "Include" or self._filling or self.last is None:
            return
        lines = self.last["lines"]
        if not 0 <= row < len(lines):
            return
        store, aid, _key = self._ctx
        store.set_line_included(aid, lines[row]["line"], bool(value))
        self.s._draw()

    # ------------------------------------------------------------------------------------------------------------ RSF table

    def toggle_rsf_table(self) -> None:
        if self.rsf_popover.visible:
            self.rsf_popover.visible = False
            return
        store, aid, _key = self._ctx
        rows = store.list_sensitivity_factors()
        have = {r.line.casefold() for r in rows}
        lines = [r["line"] for r in store.quantify(aid)["lines"]]
        data = [[r.line, f"{r.rsf:g}", r.source] for r in rows] + [[ln, "", ""] for ln in lines if ln.casefold() not in have]
        self.rsf_table.value = pd.DataFrame(data, columns=RSF_COLUMNS, dtype=object)
        self.rsf_popover.visible = True

    def _add_rsf_row(self) -> None:
        extra = pd.DataFrame([["", "", ""]], columns=RSF_COLUMNS, dtype=object)
        self.rsf_table.value = pd.concat([self.rsf_table.value, extra], ignore_index=True)

    def table_factors(self) -> list[SensitivityFactor]:
        """The rows of the RSF editor; a row with no RSF is left out (that line gets no atomic %)."""
        out = []
        for _, r in self.rsf_table.value.iterrows():
            line = " ".join(str(r["Line"] or "").split())
            raw = str(r["RSF"] if r["RSF"] is not None else "").strip()
            if not line or raw in ("", "nan"):
                continue
            v = _num(raw)
            if v is None:
                raise XpsStoreError(f"{line}: type the RSF as a number.")
            src = r["Source"]
            out.append(SensitivityFactor(line, v, "" if src is None or str(src) == "nan" else str(src)))
        return out

    def save_rsf_table(self) -> None:
        store, _aid, _key = self._ctx
        store.save_sensitivity_factors(self.table_factors())
        self.s._notify("success", "Sensitivity factors saved for this project.")
        self.rsf_popover.visible = False
        self.s._draw()

    # ------------------------------------------------------------------------------------------------------------ tables

    def refresh(self) -> None:
        """Fill the three tables for the sample and the region shown."""
        store, aid, key = self._ctx
        q = store.quantify(aid)
        self.last = q
        line = store.region_line(aid, key) or key
        shares, status = store.region_shares(aid, key)
        # round 1122f: a window holding several lines (V 2p in the O 1s window): the shares of each line, each adding up to 100 %
        lines = store.region_fit_lines(aid, key) or [line]
        per_line = [shares] + [store.region_shares(aid, key, ln)[0] for ln in lines[1:]]
        several = len(lines) > 1
        title = f"Shares of this region ({html.escape(line)})" if not several else (
            f"Shares of this region, per line ({html.escape(', '.join(lines))}): each line adds up to 100 %")
        self.region_title.object = TITLE.format(title)
        self.region_table.value = pd.DataFrame(
            [[(s.state if s.named else f"{s.state} (no name)") + (f" · {s.line}" if several else ""), ", ".join(s.components),
              f"{s.area:.0f}", _pct(100 * s.fraction), _pct(None if s.sigma is None else 100 * s.sigma)]
             for group in per_line for s in group],
            columns=REGION_COLUMNS,
        )  # fmt: skip
        shares = [s for group in per_line for s in group]
        notes = []
        if status:
            notes.append(f"This region is {status}." if not shares else f"These shares come from a fit that is {status}: press Fit.")
        if shares and not all(s.named for s in shares):
            notes.append("Give the components a chemical-state name (step ③, Chemical state) to follow them across samples.")
        self.region_note.object = "".join(AMBER.format(html.escape(n)) for n in notes)

        rows = []
        for r in q["lines"]:
            fit = "—" if not r["shares"] else ("current" if r["fit_status"] is None else r["fit_status"])
            if not r["shares"] and r["fit_status"]:
                fit = r["fit_status"]
            area = "—" if r["area"] is None else f"{r['area']:.0f}"
            pe = "—" if r["pass_energy"] is None else f"{r['pass_energy']:g}"
            rows.append([
                bool(r["included"]), r["line"], r["source"], pe, area, "—" if r["rsf"] is None else f"{r['rsf']:g}",
                _pct(r["atomic_pct"]), fit,
            ])  # fmt: skip
        self._filling = True
        try:
            self.sample_table.value = pd.DataFrame(rows, columns=SAMPLE_COLUMNS)
        finally:
            self._filling = False
        notes = []
        if q["atomic_blocked"]:
            notes.append(f"No atomic %: {q['atomic_blocked']}.")
        for r in q["lines"]:
            if r["note"]:
                notes.append(f"{r['line']}: {r['note']}")
        info = []
        several = [r for r in q["lines"] if r.get("copies", 1) > 1]
        if several:  # 2026-11-21 (second round): which copy of a line measured more than once is quantified
            info.append("Copies used: " + "; ".join(f"{r['line']} from {r['copy']} (of {r['copies']})" for r in several)
                        + ". The copy is chosen in This region.")
        if q["atomic_lines"]:
            info.append(f"Relative atomic % over the included lines ({', '.join(q['atomic_lines'])}), normalised to 100 %"
                        + (f"; left out: {', '.join(q['excluded_lines'])}." if q["excluded_lines"] else "."))
            info.append("The RSFs are applied to the stored c/s as they are; whether they expect transmission-corrected data is not "
                        "confirmed yet (open question Q5).")
            info.append("No ± 1σ on a line's atomic % yet: the uncertainty of the integrated area is not estimated.")
        elif q["excluded_lines"]:
            info.append(f"Left out of atomic %: {', '.join(q['excluded_lines'])}.")
        self.sample_note.object = "".join(AMBER.format(html.escape(n)) for n in notes) + "".join(
            MUTED.format(html.escape(n)) for n in info
        )

        self.species_table.value = pd.DataFrame(
            [[sp["line"], sp["state"] if sp["named"] else f"{sp['state']} (no name)", _pct(100 * sp["fraction"]),
              _pct(None if sp["sigma"] is None else 100 * sp["sigma"]), _pct(sp["atomic_pct"], 2),
              _pct(sp["atomic_pct_sigma"], 2)] for sp in q["species"]],
            columns=SPECIES_COLUMNS,
        )  # fmt: skip


__all__ = ["CONTROL_HELP", "QuantStep"]
