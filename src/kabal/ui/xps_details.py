"""XPS "Acquisition details" (2026-11-21, third round): a collapsible table per sample, one row per file and region.

File number, region, pass energy, energy step, points, binding-energy range and the file's date (the PHI header has no time of day).
Sweeps and dwell time are not decoded from these files (``docs/phase_14_xps_design.md`` section 1.2): the header field that is
probably the sweep count is shown greyed as unconfirmed, never used. A line whose copies were measured at different pass energies
is flagged, with the advice to fit every sample at the same, highest-resolution (lowest) pass energy.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

logger = logging.getLogger(__name__)

ADVICE = "Use the same, highest-resolution pass energy for fitting across samples."
MUTED = "#5b5e64"
AMBER = "#b45309"
CELL = "padding:2px 10px 2px 0; white-space:nowrap;"


def _num(v: Any, fmt: str) -> str:
    return "—" if v is None else format(float(v), fmt)


def details_html(rows: list[dict[str, Any]]) -> str:
    """The table of :meth:`XpsStore.acquisition_details` rows, the advice and the notes (mixed pass energies, what is not decoded)."""
    if not rows:
        return f"<div style='font-size:12px; color:{MUTED};'>No regions.</div>"
    pes: dict[str, set[float]] = {}
    for r in rows:
        if r["pass_energy"] is not None and r["line"] != "Survey":
            pes.setdefault(r["line"], set()).add(float(r["pass_energy"]))
    mixed = {line for line, v in pes.items() if len(v) > 1}
    head = "".join(
        f"<th style='{CELL} text-align:left; font-weight:600; color:#3f4247;'>{h}</th>"
        for h in ("File", "Region", "PE (eV)", "Step (eV)", "Points", "BE range (eV)", "Sweeps", "Date", "")
    )
    body = []
    for r in rows:
        pe_style = f" color:{AMBER}; font-weight:600;" if r["line"] in mixed else ""
        sweeps = (
            f"<span style='color:#9aa0a6;' title='Header field SpectralRegDef2 3, probably the sweep count: not confirmed, not used'>"
            f"{html.escape(r['sweeps_raw'])}?</span>"
            if r["sweeps_raw"]
            else "<span style='color:#9aa0a6;'>not decoded</span>"
        )
        use = f"<span style='color:{MUTED};'>in use</span>" if r["in_use"] else ""
        body.append(
            f"<tr class='kabal-xps-details-row'><td style='{CELL}' title='{html.escape(r['filename'], quote=True)}'>"
            f"{html.escape(str(r['file']))}{' (profile)' if r['profile'] else ''}</td>"
            f"<td style='{CELL}'>{html.escape(r['region'])}</td><td style='{CELL}{pe_style}'>{_num(r['pass_energy'], 'g')}</td>"
            f"<td style='{CELL}'>{_num(r['step'], '.3g')}</td><td style='{CELL}'>{r['points']}</td>"
            f"<td style='{CELL}'>{_num(r['be_hi'], '.1f')} → {_num(r['be_lo'], '.1f')}</td><td style='{CELL}'>{sweeps}</td>"
            f"<td style='{CELL}'>{html.escape(r['date'] or '—')}</td><td style='{CELL}'>{use}</td></tr>"
        )
    notes = [f"<div style='font-size:12px; color:#1f3a5f; margin-top:6px;'><b>{html.escape(ADVICE)}</b></div>"]
    if mixed:
        notes.append(
            f"<div style='font-size:12px; color:{AMBER};'>Measured at more than one pass energy: "
            + html.escape(", ".join(f"{line} ({' / '.join(f'{v:g}' for v in sorted(pes[line]))} eV)" for line in sorted(mixed)))
            + ". Choose the copy at the lowest pass energy in This region.</div>"
        )
    notes.append(
        f"<div style='font-size:12px; color:{MUTED};'>Sweeps and dwell time are not decoded from these files (a greyed “?” value is "
        "the header field that is probably the sweep count: not confirmed, not used). The header has a date only, no time of day."
        "</div>"
    )
    return (
        "<div style='overflow-x:auto;'><table class='kabal-xps-details-table' style='border-collapse:collapse; font-size:12px; "
        f"color:#3f4247;'><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>" + "".join(notes)
    )


class AcquisitionDetails:
    """The collapsible part: a "▸ Acquisition details" button and the table, built when opened (``rows`` reads the store)."""

    def __init__(self, rows: Callable[[], list[dict[str, Any]]]) -> None:
        self._rows = rows
        self.toggle = pn.widgets.Button(
            name="▸ Acquisition details", button_type="light", margin=(8, 0, 0, 0), css_classes=["kabal-xps-details-btn"]
        )
        self.table = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-details"])
        self.toggle.on_click(lambda _e: self.set_open(not self.table.visible))
        self.panel = pn.Column(self.toggle, self.table, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-details-box"])

    @property
    def is_open(self) -> bool:
        return bool(self.table.visible)

    def set_open(self, open_: bool) -> None:
        self.table.visible = open_
        self.toggle.name = ("▾ " if open_ else "▸ ") + "Acquisition details"
        if open_:
            self.refresh()

    def refresh(self) -> None:
        """Rebuild the table (only while open: it reads every region of the sample)."""
        if not self.table.visible:
            return
        try:
            self.table.object = details_html(self._rows())
        except Exception as exc:  # never break the card for the table; logged and said
            logger.exception("XPS: the acquisition details could not be read")
            self.table.object = f"<div style='font-size:12px; color:{AMBER};'>The acquisition details could not be read: {html.escape(str(exc))}</div>"


__all__ = ["ADVICE", "AcquisitionDetails", "details_html"]
