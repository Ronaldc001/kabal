"""The "Analysis" bar of the XPS card header (the user's request of 2026-11-21; ``core.xps.analyses``).

``Analysis [name ▾]`` chooses which named analysis of the sample the card shows and edits (its calibration, backgrounds, fits with their
chemical-state names and quantification choices are restored at once). Beside it: **+ New** (an empty analysis), **⧉ Duplicate** (an
independent copy of the one shown), **✎ Rename**, **★ Primary** (the analysis Compare and the Dashboard use for this sample), **🗑 Delete**
(asks to type "yes") and **⤓ Export analysis** (a .zip with the parameters as JSON and the results as CSV).
"""

from __future__ import annotations

import csv
import html
import io
import json
import logging
import re
import zipfile
from typing import TYPE_CHECKING, Any

import panel as pn

from kabal.core import tabular as tb
from kabal.storage.xps import XpsStoreError

if TYPE_CHECKING:
    from kabal.ui.xps_section import XpsSection

logger = logging.getLogger(__name__)

DELETE_WORD = "yes"
PRIMARY_MARK = "★ "
SMALL_BTN = """
.bk-btn { height: 30px !important; padding: 0 10px !important; font-size: 12.5px !important; font-weight: 600 !important; background: #ffffff !important;
  color: #1f3a5f !important; border: 1px solid #c9ccd1 !important; border-radius: 6px !important; box-shadow: none !important; white-space: nowrap; }
.bk-btn:hover { background: #f1f5f9 !important; }
.bk-btn:disabled { color: #9aa0a6 !important; }
"""
DANGER_BTN = SMALL_BTN + ".bk-btn { color: #b91c1c !important; }"
HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64;'>{}</div>"


def option_label(name: str, primary: bool) -> str:
    return f"{PRIMARY_MARK}{name}" if primary else name


def _csv(rows: list[dict[str, Any]]) -> str:
    cols: list[str] = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=cols or ["(empty)"], lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: tb.cell(v) for k, v in r.items()})
    return buf.getvalue()


def export_zip(payload: dict[str, Any]) -> bytes:
    """``analysis.json`` (parameters + summary) and one CSV per result table (components, lines, chemical states)."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("analysis.json", json.dumps(payload["json"], indent=2, ensure_ascii=False, default=str))
        z.writestr("components.csv", _csv(payload["components"]))
        z.writestr("quantification_lines.csv", _csv(payload["quantification"]))
        z.writestr("chemical_states.csv", _csv(payload["species"]))
    return out.getvalue()


def _safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text).strip("_") or "analysis"


class AnalysisBar:
    """The widgets; ``section`` gives the store, the sample shown and reloads the card after a switch."""

    def __init__(self, section: XpsSection) -> None:
        self.s = section
        self._loading = False
        self._mode: str | None = None  # "new" | "rename" while the name box is open
        btn = {"margin": (0, 6, 0, 0), "stylesheets": [SMALL_BTN]}
        self.select = pn.widgets.Select(name="", options={}, width=220, margin=(0, 8, 0, 0), css_classes=["kabal-xps-analysis"],
                                        description="Which analysis of this sample the card shows and edits")  # fmt: skip
        self.label = pn.pane.HTML("<span style='font-size:13px; font-weight:700; color:#1f3a5f; line-height:30px;'>Analysis</span>",
                                  margin=(0, 8, 0, 0))  # fmt: skip
        self.new_btn = pn.widgets.Button(name="+ New", css_classes=["kabal-xps-an-new"], description="A new, empty analysis of this sample", **btn)
        self.dup_btn = pn.widgets.Button(name="⧉ Duplicate", css_classes=["kabal-xps-an-dup"],
                                         description="An independent copy of the analysis shown", **btn)  # fmt: skip
        self.rename_btn = pn.widgets.Button(name="✎ Rename", css_classes=["kabal-xps-an-rename"], **btn)
        self.primary_btn = pn.widgets.Button(name="★ Primary", css_classes=["kabal-xps-an-primary"],
                                             description="Compare and the Dashboard use the primary analysis of each sample", **btn)  # fmt: skip
        self.delete_btn = pn.widgets.Button(name="🗑 Delete", css_classes=["kabal-xps-an-delete"], margin=(0, 6, 0, 0), stylesheets=[DANGER_BTN])
        self.export_btn = pn.widgets.FileDownload(
            label="⤓ Export analysis", filename="analysis.zip", callback=self._export_payload, button_type="default", margin=(0, 0, 0, 0),
            css_classes=["kabal-xps-an-export"], stylesheets=[SMALL_BTN], embed=False,
            description="The analysis shown: its parameters (JSON) and results (CSV), in one .zip",
        )  # fmt: skip
        self.name_input = pn.widgets.TextInput(name="", placeholder="Name of the analysis", width=220, margin=(0, 6, 0, 0),
                                               css_classes=["kabal-xps-an-name"])  # fmt: skip
        self.name_ok = pn.widgets.Button(name="OK", css_classes=["kabal-xps-an-name-ok"], **btn)
        self.name_cancel = pn.widgets.Button(name="Cancel", **btn)
        self.name_box = pn.Row(self.name_input, self.name_ok, self.name_cancel, margin=(6, 0, 0, 0), visible=False,
                               css_classes=["kabal-xps-an-name-box"], styles={"align-items": "center", "flex-wrap": "wrap"})  # fmt: skip
        self.delete_note = pn.pane.HTML("", margin=(0, 8, 0, 0), css_classes=["kabal-xps-an-delete-note"])
        self.delete_confirm = pn.widgets.TextInput(name="", placeholder=f"type {DELETE_WORD}", width=90, margin=(0, 6, 0, 0),
                                                   css_classes=["kabal-xps-an-delete-confirm"])  # fmt: skip
        self.delete_ok = pn.widgets.Button(name="Delete", css_classes=["kabal-xps-an-delete-ok"], margin=(0, 6, 0, 0), stylesheets=[DANGER_BTN])
        self.delete_cancel = pn.widgets.Button(name="Cancel", **btn)
        self.delete_box = pn.Row(self.delete_note, self.delete_confirm, self.delete_ok, self.delete_cancel, margin=(6, 0, 0, 0), visible=False,
                                 css_classes=["kabal-xps-an-delete-box"], styles={"align-items": "center", "flex-wrap": "wrap"})  # fmt: skip
        self.row = pn.Row(
            self.label, self.select, self.new_btn, self.dup_btn, self.rename_btn, self.primary_btn, self.delete_btn, self.export_btn,
            margin=0, sizing_mode="stretch_width", styles={"align-items": "center", "flex-wrap": "wrap", "row-gap": "6px"},
        )  # fmt: skip
        self.panel = pn.Column(self.row, self.name_box, self.delete_box, margin=(10, 0, 0, 0), sizing_mode="stretch_width",
                               css_classes=["kabal-xps-analysis-bar"], styles={"flex-shrink": "0", "max-height": "none"})  # fmt: skip

        self.select.param.watch(self._on_select, "value")
        self.new_btn.on_click(lambda _e: self._open_name("new"))
        self.rename_btn.on_click(lambda _e: self._open_name("rename"))
        self.name_cancel.on_click(lambda _e: self._close_boxes())
        self.name_ok.on_click(lambda _e: self.s._safe(self._name_ok))
        self.name_input.param.watch(lambda _e: self.s._safe(self._name_ok) if self._mode else None, "enter_pressed")
        self.dup_btn.on_click(lambda _e: self.s._safe(self.duplicate))
        self.primary_btn.on_click(lambda _e: self.s._safe(self.make_primary))
        self.delete_btn.on_click(lambda _e: self._ask_delete())
        self.delete_cancel.on_click(lambda _e: self._close_boxes())
        self.delete_ok.on_click(lambda _e: self.s._safe(self.delete))

    # ---------------------------------------------------------------------------------------------------------- state

    @property
    def _ctx(self) -> tuple[Any, str]:
        store, acq = self.s.store, self.s.acquisition
        if store is None or acq is None:
            raise XpsStoreError("No XPS sample shown.")
        return store, acq.acq_id

    def refresh(self) -> None:
        """Fill the selector from the sample shown (the active analysis selected, ★ on the primary)."""
        try:
            store, aid = self._ctx
            infos = store.list_analyses(aid)
        except XpsStoreError:
            infos = []
        self._loading = True
        try:
            self.select.options = {option_label(i.name, i.primary): i.analysis_id for i in infos}
            active = next((i for i in infos if i.active), None)
            self.select.value = active.analysis_id if active else None
        finally:
            self._loading = False
        self.primary_btn.disabled = active is None or active.primary
        self.primary_btn.name = "★ Primary" if (active and active.primary) else "☆ Make primary"
        self.delete_btn.disabled = len(infos) <= 1
        if active is not None:
            acq = self.s.acquisition
            self.export_btn.filename = f"{_safe_name(acq.name if acq else 'xps')}_{_safe_name(active.name)}_analysis.zip"

    def _reload_card(self, message: str) -> None:
        self.s._refresh_record()
        self.s._load_acquisition()
        self.s.refresh_guide()
        self.refresh()
        self.s._library_changed()
        self.s._notify("success", message)

    def _on_select(self, event: Any) -> None:
        if self._loading or not event.new:
            return
        self.s._safe(lambda: self.switch(event.new))

    def switch(self, analysis_id: str) -> None:
        store, aid = self._ctx
        if store.active_analysis(aid).analysis_id == analysis_id:
            return
        store.switch_analysis(aid, analysis_id)
        name = next(i.name for i in store.list_analyses(aid) if i.analysis_id == analysis_id)
        self._close_boxes()
        self._reload_card(f"Analysis “{name}” opened: its calibration, backgrounds, fits and quantification.")

    # ---------------------------------------------------------------------------------------------------------- actions

    def _open_name(self, mode: str) -> None:
        self.delete_box.visible = False
        self._mode = mode
        if mode == "rename":
            try:
                store, aid = self._ctx
                self.name_input.value = store.active_analysis(aid).name
            except XpsStoreError:
                return
        else:
            self.name_input.value = ""
        self.name_input.placeholder = "Name of the new analysis" if mode == "new" else "New name"
        self.name_box.visible = True

    def _close_boxes(self) -> None:
        self._mode = None
        self.name_box.visible = self.delete_box.visible = False
        self.delete_confirm.value = ""

    def _name_ok(self) -> None:
        store, aid = self._ctx
        name = self.name_input.value or ""
        if self._mode == "new":
            store.new_analysis(aid, name)
            self._close_boxes()
            self._reload_card(f"New analysis “{' '.join(name.split())}”: as measured, default backgrounds, no fits.")
        elif self._mode == "rename":
            store.rename_analysis(aid, store.active_analysis(aid).analysis_id, name)
            self._close_boxes()
            self.refresh()
            self.s._notify("success", f"Analysis renamed “{' '.join(name.split())}”.")

    def duplicate(self) -> None:
        store, aid = self._ctx
        src = store.active_analysis(aid).name
        store.duplicate_analysis(aid)
        self._close_boxes()
        self._reload_card(f"“{src}” duplicated: the copy is shown; changing it never changes “{src}”.")

    def make_primary(self) -> None:
        store, aid = self._ctx
        active = store.active_analysis(aid)
        store.set_primary_analysis(aid, active.analysis_id)
        self.refresh()
        self.s._library_changed()
        self.s._notify("success", f"“{active.name}” is now the ★ primary analysis: Compare and the Dashboard use it for this sample.")

    def _ask_delete(self) -> None:
        try:
            store, aid = self._ctx
            active = store.active_analysis(aid)
        except XpsStoreError:
            return
        self.name_box.visible = False
        self._mode = None
        self.delete_note.object = HELP.format(f"Delete the analysis <b>{html.escape(active.name)}</b> (its calibration, backgrounds, fits "
                                              f"and quantification)? Type <b>{DELETE_WORD}</b>:")  # fmt: skip
        self.delete_confirm.value = ""
        self.delete_box.visible = True

    def delete(self) -> None:
        if (self.delete_confirm.value or "").strip().casefold() != DELETE_WORD:
            self.s._notify("warning", f"Type '{DELETE_WORD}' to delete the analysis.")
            return
        store, aid = self._ctx
        active = store.active_analysis(aid)
        store.delete_analysis(aid, active.analysis_id)
        self._close_boxes()
        self._reload_card(f"Analysis “{active.name}” deleted; “{store.active_analysis(aid).name}” is shown.")

    def _export_payload(self) -> io.BytesIO | None:
        try:
            store, aid = self._ctx
            data = export_zip(store.export_analysis(aid))
        except Exception as exc:  # never silent: said and logged
            logger.exception("XPS analysis export failed")
            self.s._notify("error", f"The analysis could not be exported: {exc}")
            return None
        return io.BytesIO(data)


__all__ = ["DELETE_WORD", "PRIMARY_MARK", "AnalysisBar", "export_zip", "option_label"]
