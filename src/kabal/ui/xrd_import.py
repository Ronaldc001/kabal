"""Import dialog for XRD scans (Phase 11.1/11.2): review what each file contains, then store the scans.

Nothing is guessed: names come from the files, the scan type defaults to ``ex-situ`` for every file and can be changed per file,
and a file without a wavelength stays without one unless the user chooses a radiation for those files (``Radiation for files
without a wavelength``). Files that are already in the project (same sha256) are left out unless the user insists.
"""

from __future__ import annotations

import html
import logging
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import panel as pn

from kabal.core.linking import format_base_experiment_label
from kabal.core.xrd.formats import parse_xrd_file
from kabal.core.xrd.model import RADIATIONS, SCAN_TYPES, ParsedScan, Wavelength, XrdParseError
from kabal.storage.catalog import CatalogManager
from kabal.storage.xrd import XrdStore, XrdStoreError

logger = logging.getLogger(__name__)

UNKNOWN_RADIATION = "Leave unknown (2θ only)"
RADIATION_CHOICES = [UNKNOWN_RADIATION, *[f"{n} Kα" for n in RADIATIONS]]


@dataclass
class _Item:
    path: Path
    parsed: ParsedScan | None = None
    error: str | None = None
    duplicate_of: list[str] = field(default_factory=list)
    name_input: Any = None
    type_select: Any = None
    row: Any = None


class XrdImportDialog:
    """Modal body: ``open_for_files`` (native chooser) or ``open_browser_upload`` (headless), then Review -> Import."""

    def __init__(
        self,
        catalog_getter: Callable[[], CatalogManager | None],
        on_close: Callable[[], None],
        on_imported: Callable[[list[str], str], None],
        notify: Callable[[str, str], None],
    ) -> None:
        self._catalog_getter = catalog_getter
        self._on_close = on_close
        self._on_imported = on_imported
        self._notify = notify
        self._items: list[_Item] = []
        self._build()

    # ------------------------------------------------------------------------------------------------------------ build

    def _build(self) -> None:
        self.title = pn.pane.HTML("<h3 style='margin:0;'>Import XRD scans</h3>", margin=0)
        self.upload = pn.widgets.FileInput(accept=".raw,.xy,.dat,.xye,.txt,.csv,.xrdml", multiple=True, margin=(6, 0), css_classes=["kabal-xrd-import-upload"])
        self.upload.param.watch(self._uploaded, "value")
        self.rows = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-import-rows"])
        self.batch = pn.widgets.TextInput(name="Batch (optional)", value="", width=220, margin=(2, 6), css_classes=["kabal-xrd-import-batch"])
        self.batch_pick = pn.widgets.Select(name="…or an existing batch", options=["—"], value="—", width=220, margin=(2, 6))
        self.batch_pick.param.watch(self._batch_picked, "value")
        self.sample = pn.widgets.TextInput(name="Sample / cell (optional)", value="", width=220, margin=(2, 6), css_classes=["kabal-xrd-import-sample"])
        self.scan_type = pn.widgets.Select(name="Scan type for all files", options=list(SCAN_TYPES), value="ex-situ", width=200, margin=(2, 6), css_classes=["kabal-xrd-import-type"])
        self.scan_type.param.watch(self._type_for_all, "value")
        self.experiment = pn.widgets.Select(name="Link to experiment (optional)", options={"(none)": ""}, width=300, margin=(2, 6), css_classes=["kabal-xrd-import-exp"])
        self.radiation = pn.widgets.Select(name="Radiation for files without a wavelength", options=RADIATION_CHOICES, value=UNKNOWN_RADIATION, width=300, margin=(2, 6), css_classes=["kabal-xrd-import-radiation"])
        self.override = pn.widgets.Checkbox(name="Use this radiation for every file (replace the wavelength found in the file)", value=False, margin=(2, 6))
        self.dupes = pn.widgets.Checkbox(name="Import files that are already in the project", value=False, margin=(2, 6), css_classes=["kabal-xrd-import-dupes"])
        self.message = pn.pane.HTML("", margin=(4, 6), css_classes=["kabal-xrd-import-msg"])
        self.import_btn = pn.widgets.Button(name="Import", button_type="primary", width=140, disabled=True, css_classes=["kabal-xrd-import-go"])
        self.cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100, css_classes=["kabal-xrd-import-cancel"])
        self.import_btn.on_click(lambda _e: self._do_import())
        self.cancel_btn.on_click(lambda _e: self._on_close())
        self.common = pn.Column(
            pn.Row(self.batch, self.batch_pick, self.sample, margin=0), pn.Row(self.scan_type, self.experiment, margin=0),
            self.radiation, self.override, self.dupes, margin=0,
        )  # fmt: skip
        self.body = pn.Column(
            self.title, self.upload, self.rows, self.common, self.message, pn.Row(self.import_btn, self.cancel_btn, margin=(8, 0, 0, 0)),
            width=760, margin=0, css_classes=["kabal-xrd-import-dialog"], styles={"max-height": "80vh", "overflow-y": "auto", "padding": "4px 8px"},
        )  # fmt: skip

    def panel(self) -> pn.Column:
        return self.body

    # ------------------------------------------------------------------------------------------------------- opening

    def open_for_files(self, paths: list[Path]) -> None:
        """Parse and list ``paths`` for review."""
        self.upload.visible = False
        self._items = []
        store = self._store()
        existing = {}
        if store is not None:
            for s in store.list_scans():
                if s.file_hash:
                    existing.setdefault(s.file_hash, []).append(s.scan_id)
            batches = sorted({s.batch for s in store.list_scans() if s.batch})
            self.batch_pick.options = ["—", *batches]
            cat = self._catalog_getter()
            exps = cat.search_experiments() if cat else []
            self.experiment.options = {"(none)": ""} | {f"{format_base_experiment_label(e)} ({e['experiment_id']})": e["experiment_id"] for e in exps}
        for p in paths:
            item = _Item(Path(p))
            try:
                item.parsed = parse_xrd_file(p)
                item.duplicate_of = existing.get(item.parsed.file_hash, [])
            except (XrdParseError, OSError) as exc:
                item.error = str(exc)
            except Exception as exc:
                logger.exception("Could not read %s", p)
                item.error = f"Unexpected error: {exc}"
            self._items.append(item)
        self._render_rows()

    def open_browser_upload(self) -> None:
        """Headless / browser mode: choose files with the browser's file chooser."""
        self._items = []
        self.upload.visible = True
        self.upload.value = []
        self.rows.objects = []
        self.import_btn.disabled = True
        self.message.object = ""

    def _uploaded(self, event: Any) -> None:
        if not event.new:
            return
        names = self.upload.filename if isinstance(self.upload.filename, list) else [self.upload.filename]
        tmp = Path(tempfile.mkdtemp(prefix="kabal_xrd_"))
        paths = []
        for name, data in zip(names, event.new, strict=False):
            target = tmp / Path(str(name)).name
            target.write_bytes(bytes(data))
            paths.append(target)
        self.open_for_files(paths)

    # --------------------------------------------------------------------------------------------------------- review

    def _store(self) -> XrdStore | None:
        cat = self._catalog_getter()
        return XrdStore(cat) if cat is not None else None

    def _batch_picked(self, event: Any) -> None:
        if event.new and event.new != "—":
            self.batch.value = event.new

    def _type_for_all(self, event: Any) -> None:
        for it in self._items:
            if it.type_select is not None:
                it.type_select.value = event.new

    def _render_rows(self) -> None:
        rows = []
        n_ok = 0
        for it in self._items:
            if it.parsed is not None:
                p = it.parsed
                wl = p.wavelength
                rad = f"{wl.radiation} Kα1 {wl.ka1:.4f} Å (from file)" if wl.known and wl.ka1 is not None else "<span style='color:#b91c1c;'>no wavelength in the file</span>"
                info = (
                    f"{p.n_points} points · 2θ {p.two_theta[0]:.2f}–{p.two_theta[-1]:.2f}° · step {p.step:.4f}° · {p.format} · {rad}"
                    + (f" · {html.escape(p.acquired_at.replace('T', ' '))}" if p.acquired_at else "")
                )
                if it.duplicate_of:
                    info += f"<br><span style='color:#9a3412;'>Already in the project as {', '.join(it.duplicate_of)}.</span>"
                it.name_input = pn.widgets.TextInput(name="Name", value=p.name or it.path.stem, width=300, margin=(0, 6), css_classes=["kabal-xrd-import-name"])
                it.type_select = pn.widgets.Select(name="Type", options=list(SCAN_TYPES), value=self.scan_type.value, width=130, margin=(0, 6))
                it.row = pn.Row(
                    pn.Column(pn.pane.HTML(f"<b>{html.escape(it.path.name)}</b>", margin=0), pn.pane.HTML(f"<span style='font-size:12px; color:#475569;'>{info}</span>", margin=0), width=330, margin=0),
                    it.name_input, it.type_select, margin=(2, 0), css_classes=["kabal-xrd-import-row"],
                    styles={"border-bottom": "1px solid #e3e1dc", "padding-bottom": "4px", "align-items": "center"},
                )  # fmt: skip
                n_ok += 1
            else:
                it.row = pn.Row(
                    pn.pane.HTML(f"<b>{html.escape(it.path.name)}</b><br><span style='color:#b91c1c; font-size:12px;'>{html.escape(it.error or '')}</span>", margin=0),
                    margin=(2, 0), css_classes=["kabal-xrd-import-row", "kabal-xrd-import-error"], styles={"border-bottom": "1px solid #e3e1dc"},
                )  # fmt: skip
            rows.append(it.row)
        self.rows.objects = rows
        self.import_btn.disabled = n_ok == 0
        self.import_btn.name = f"Import {n_ok} scan{'s' if n_ok != 1 else ''}" if n_ok else "Import"
        bad = sum(1 for it in self._items if it.parsed is None)
        self.message.object = f"<span style='color:#9a3412;'>{bad} file(s) cannot be read and will be skipped.</span>" if bad else ""

    # ---------------------------------------------------------------------------------------------------------- import

    def _fallback_wavelength(self) -> Wavelength | None:
        choice = self.radiation.value
        if choice == UNKNOWN_RADIATION:
            return None
        return Wavelength.from_radiation(choice.split()[0], "user")

    def _do_import(self) -> None:
        store = self._store()
        if store is None:
            self._notify("warning", "Open or create a project first.")
            return
        fallback = self._fallback_wavelength()
        imported: list[str] = []
        skipped_dupes = 0
        errors: list[str] = []
        for it in self._items:
            if it.parsed is None:
                continue
            if it.duplicate_of and not self.dupes.value:
                skipped_dupes += 1
                continue
            p = it.parsed
            wl = fallback if fallback is not None and (self.override.value or not p.wavelength.known) else None
            try:
                scan = store.add_scan(
                    p, name=it.name_input.value, batch=self.batch.value.strip() or None, sample_name=self.sample.value.strip() or None,
                    scan_type=it.type_select.value, experiment_id=self.experiment.value or None, wavelength=wl,
                )  # fmt: skip
                imported.append(scan.scan_id)
            except XrdStoreError as exc:
                errors.append(f"{it.path.name}: {exc}")
            except Exception as exc:
                logger.exception("Could not store %s", it.path)
                errors.append(f"{it.path.name}: {exc}")
        parts = []
        if imported:
            parts.append(f"Imported {len(imported)} XRD scan{'s' if len(imported) != 1 else ''}.")
        if skipped_dupes:
            parts.append(f"{skipped_dupes} already in the project (skipped).")
        no_wl = [i for i in imported if not store.require_scan(i).has_wavelength]
        if no_wl:
            parts.append(f"{len(no_wl)} without a wavelength (2θ only): set the radiation in the scan's properties.")
        if errors:
            self._notify("error", "\n".join(errors))
        if imported:
            self._notify("warning" if no_wl else "success", " ".join(parts))
        elif not errors:
            self._notify("info", " ".join(parts) or "Nothing to import.")
        self._on_close()
        if imported:
            self._on_imported(imported, self.batch.value.strip())


__all__ = ["XrdImportDialog"]
