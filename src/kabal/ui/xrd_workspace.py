"""The XRD mode of the app: one workspace with the sections Scan | Compare | Operando (Phase 11.6-11.8)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.storage.catalog import CatalogManager
from kabal.storage.xrd_service import XrdService
from kabal.ui.add_to_dashboard import DashboardHooks
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.xrd_series_views import XrdCompareView, XrdOperandoView
from kabal.ui.xrd_view import XrdContext, XrdScanView

logger = logging.getLogger(__name__)

SECTIONS = ["Scan", "Compare", "Operando"]


class XrdWorkspace:
    """Composes the single-scan view, the comparison and the operando view behind a section switch."""

    def __init__(
        self,
        get_hooks: Callable[[], DashboardHooks | None],
        notify: Callable[[str, str], None],
        library_changed: Callable[[], None],
        scan_deleted: Callable[[str], None],
        import_requested: Callable[[], None],
    ) -> None:
        self.service: XrdService | None = None
        self._import_requested = import_requested
        self._scan_deleted = scan_deleted
        self.ctx = XrdContext(
            get_service=lambda: self.service, get_hooks=get_hooks, notify=notify, library_changed=library_changed, scan_deleted=self._on_scan_deleted
        )
        self.scan_view = XrdScanView(self.ctx)
        self.compare_view = XrdCompareView(self.ctx)
        self.operando_view = XrdOperandoView(self.ctx)
        self.section = pn.widgets.RadioButtonGroup(
            name="XRD section", options=SECTIONS, value="Scan", button_type="default", width=270,
            css_classes=["kabal-xrd-section"], stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )  # fmt: skip
        self.section.param.watch(lambda _e: self._section_changed(), "value")
        self.import_btn = pn.widgets.Button(name="Import XRD scans…", button_type="primary", width=170, css_classes=["kabal-xrd-import-btn"])
        self.import_btn.on_click(lambda _e: self._import_requested())
        self.empty = pn.pane.HTML(
            "<div class='kabal-xrd-empty' style='padding:40px 24px; color:#475569; font-size:14px;'><div style='font-size:16px; font-weight:600; "
            "color:#1f3a5f; margin-bottom:6px;'>No XRD scans in this project yet</div>Import STOE .raw files, ASCII patterns (.xy, .dat, .xye) or "
            "PANalytical .xrdml files with <b>Import XRD scans…</b>. Reference scans (precursors, pristine material) need no electrochemistry.</div>",
            visible=False, margin=0,
        )  # fmt: skip
        self.body = pn.Column(self.scan_view.panel(), sizing_mode="stretch_width", margin=0)
        self._panel = pn.Column(
            pn.Row(self.section, pn.Spacer(), self.import_btn, sizing_mode="stretch_width", margin=(8, 12, 0, 12), styles={"align-items": "center"}),
            self.empty, self.body, sizing_mode="stretch_both", margin=0, css_classes=["kabal-xrd-workspace"],
            styles={"overflow-y": "auto", "overflow-x": "hidden", "min-width": "0"},
        )  # fmt: skip

    def panel(self) -> pn.Column:
        return self._panel

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        self.service = XrdService(catalog) if catalog is not None else None
        self.scan_view.show_scan(None)
        self.activate()

    def _has_scans(self) -> bool:
        return bool(self.service and self.service.store.list_scans())

    def activate(self) -> None:
        """Called when the XRD mode is shown (or the project changed): refresh the visible section."""
        has = self._has_scans()
        self.empty.visible = not has
        self.body.visible = has
        self.section.visible = has
        if not has:
            return
        self._section_changed()

    def show_scan(self, scan_id: str) -> None:
        """Open a scan in the Scan section."""
        if self.section.value != "Scan":
            self.section.value = "Scan"  # its watcher swaps the body; the scan is loaded below
        self.empty.visible = False
        self.body.visible = True
        self.section.visible = True
        self.body.objects = [self.scan_view.panel()]
        self.scan_view.show_scan(scan_id)

    def select_for_series(self, scan_ids: list[str], section: str) -> None:
        """Open the Compare or Operando section with these scans selected."""
        self.section.value = section
        (self.compare_view if section == "Compare" else self.operando_view).select(scan_ids)

    def _section_changed(self) -> None:
        sec = self.section.value
        if sec == "Scan":
            self.body.objects = [self.scan_view.panel()]
            self.scan_view.refresh() if self.scan_view.scan_id else self.scan_view.show_scan(self._default_scan())
        elif sec == "Compare":
            self.body.objects = [self.compare_view.panel()]
            self.compare_view.refresh()
        else:
            self.body.objects = [self.operando_view.panel()]
            self.operando_view.refresh()

    def _default_scan(self) -> str | None:
        if self.service is None:
            return None
        scans = self.service.store.list_scans()
        return scans[0].scan_id if scans else None

    def refresh(self) -> None:
        self.activate()

    def _on_scan_deleted(self, scan_id: str) -> None:
        self._scan_deleted(scan_id)
        self.scan_view.show_scan(None)
        self.activate()

    def state(self) -> dict[str, Any]:
        return {"section": self.section.value, "scan_id": self.scan_view.scan_id}


__all__ = ["SECTIONS", "XrdWorkspace"]
