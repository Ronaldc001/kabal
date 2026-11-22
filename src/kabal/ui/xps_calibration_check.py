"""XPS "Calibration check" (2026-11-22): a collapsible table, one row per ticked sample (``core.xps.calibration_check``).

Shown in Compare XPS (the ticked samples) and in the sample view's step ① Calibrate (the sample shown and the samples ticked in the
Library). Amber: a method or reference line other than the majority's, a reference FWHM more than 20 % above the median, a reference
line at another pass energy than the majority's.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable

import panel as pn

from kabal.core.xps.calibration_check import FWHM_FLAG_FRACTION, NO_FIT, CheckRow

logger = logging.getLogger(__name__)

MUTED = "#5b5e64"
AMBER = "#b45309"
CELL = "padding:2px 10px 2px 0; white-space:nowrap;"
WARN = f" color:{AMBER}; font-weight:600;"
TITLE = "Calibration check"
HEADERS = ("Sample", "Method", "Reference line", "Shift (eV)", "Position (eV)", "FWHM (eV)", "PE (eV)", "File")


def _num(v: float | None, fmt: str) -> str:
    return "—" if v is None else format(float(v), fmt)


def _cell(text: str, warn: bool = False, title: str = "") -> str:
    t = f" title='{html.escape(title, quote=True)}'" if title else ""
    return f"<td style='{CELL}{WARN if warn else ''}'{t}>{text}</td>"


def check_html(rows: list[CheckRow], summary: dict[str, float | None]) -> str:
    """The table, the spread of the calibrated positions and the median FWHM, and the flags of each sample."""
    if not rows:
        return f"<div style='font-size:12px; color:{MUTED};'>No samples: tick XPS samples in the Library.</div>"
    head = "".join(f"<th style='{CELL} text-align:left; font-weight:600; color:#3f4247;'>{h}</th>" for h in HEADERS)
    body = []
    notes = []
    for r in rows:
        flagged = bool(r.flags)
        cell = _cell
        f_method = any(f.startswith(("method", "no reference")) for f in r.flags)
        f_pe = any(f.startswith("pass energy") for f in r.flags)
        f_fwhm = any(f.startswith("FWHM") for f in r.flags)
        pos = _num(r.position_eV, ".2f") + (f" <span style='color:{MUTED};'>{NO_FIT}</span>" if r.source == NO_FIT else "")
        if r.source.startswith("fit (outdated"):
            pos += f" <span style='color:{AMBER};' title='{html.escape(r.source, quote=True)}'>(fit outdated)</span>"
        file_text = html.escape(r.filename or "—")
        why = "; ".join(r.flags + ([r.problem] if r.problem else []))
        if why:  # under the table (it scrolls sideways in a narrow panel; the notes stay readable)
            notes.append(f"<div class='kabal-xps-calcheck-note' style='font-size:12px; color:{AMBER if flagged else MUTED};'>"
                         f"{'⚠ ' if flagged else ''}<b>{html.escape(r.name)}</b>: {html.escape(why)}</div>")  # fmt: skip
        name = ("⚠ " if flagged else "") + html.escape(r.name)
        shift = "—" if r.shift_eV is None else f"{r.shift_eV:+.2f}"
        body.append(
            f"<tr class='kabal-xps-calcheck-row{' kabal-xps-calcheck-flagged' if flagged else ''}'>"
            + cell(name, flagged) + cell(html.escape(r.method), f_method) + cell(html.escape(r.line or "—"), f_method)
            + cell(shift) + cell(pos) + cell(_num(r.fwhm_eV, ".2f"), f_fwhm) + cell(_num(r.pass_energy_eV, "g"), f_pe)
            + cell(file_text, title=r.filename or "") + "</tr>"
        )  # fmt: skip
    spread, median, line = summary.get("spread_eV"), summary.get("median_fwhm_eV"), summary.get("spread_line")
    on = f" on {html.escape(str(line))}" if line else ""
    foot = (
        f"<div class='kabal-xps-calcheck-summary' style='font-size:12px; color:#1f3a5f; margin-top:6px;'><b>Spread of the calibrated "
        f"positions{on} (max − min): {_num(spread, '.2f')} eV · median FWHM: {_num(median, '.2f')} eV</b></div>"
        f"<div style='font-size:12px; color:{MUTED};'>Position: the reference line's 2p3/2 (or main) peak on the calibrated axis, from "
        f"the region's fit (its largest component); {NO_FIT} = measured on the background-subtracted peak (smoothed maximum and its "
        "width at half height; an unresolved doublet partner widens it). Amber: a method or reference line other than the "
        f"majority's, a FWHM more than {FWHM_FLAG_FRACTION * 100:.0f} % above the median, a pass energy other than the majority's.</div>"
    )
    return (
        "<div style='overflow-x:auto;'><table class='kabal-xps-calcheck-table' style='border-collapse:collapse; font-size:12px; "
        f"color:#3f4247;'><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>" + "".join(notes) + foot
    )


class CalibrationCheck:
    """The "▸ Calibration check" button and its table, built when opened (``rows`` reads the store: ``(rows, summary)``)."""

    def __init__(self, rows: Callable[[], tuple[list[CheckRow], dict[str, float | None]]], css: str = "kabal-xps-calcheck") -> None:
        self._rows = rows
        self.toggle = pn.widgets.Button(name="▸ " + TITLE, button_type="light", margin=(8, 0, 0, 0), css_classes=[f"{css}-btn"])
        self.table = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=[css])
        self.toggle.on_click(lambda _e: self.set_open(not self.table.visible))
        self.panel = pn.Column(self.toggle, self.table, margin=0, sizing_mode="stretch_width", css_classes=[f"{css}-box"])

    @property
    def is_open(self) -> bool:
        return bool(self.table.visible)

    def set_open(self, open_: bool) -> None:
        self.table.visible = open_
        self.toggle.name = ("▾ " if open_ else "▸ ") + TITLE
        if open_:
            self.refresh()

    def refresh(self) -> None:
        """Rebuild the table (only while open: it measures every sample's reference peak)."""
        if not self.table.visible:
            return
        try:
            self.table.object = check_html(*self._rows())
        except Exception as exc:  # never break the view for the table; logged and said
            logger.exception("XPS: the calibration check could not be built")
            self.table.object = f"<div style='font-size:12px; color:{AMBER};'>The calibration check could not be built: {html.escape(str(exc))}</div>"


__all__ = ["CalibrationCheck", "check_html"]
