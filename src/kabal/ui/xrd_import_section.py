"""The XRD part of the one Import dialog (Phase 11b).

``ImportDialog`` classifies each chosen file by CONTENT (``core.xrd.detect``); the XRD files come here. Every scan gets: a name, a
scan type, the experiment it is attached to (or a *sample-only* entry: precursor, pristine, reference), and the values read from
its filename (batch, cell, composition, state, cycle, potential with the "p" decimal convention, date), shown **amber until the user confirms them** (the same
rule as the active mass). A file without a wavelength is asked for here (nothing is guessed). Nothing is stored until the dialog's
confirm button; ``ingest`` then stores the scans.
"""

from __future__ import annotations

import dataclasses
import html
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import panel as pn

from kabal.core.filename_tokens import match_composition
from kabal.core.linking import format_base_experiment_label
from kabal.core.xrd.evolution import STATE_LABELS
from kabal.core.xrd.filename import XrdFilenameTokens, match_experiments, parse_xrd_filename
from kabal.core.xrd.formats import parse_xrd_file
from kabal.core.xrd.model import (
    RADIATIONS,
    SCAN_TYPE_LABELS,
    SCAN_TYPES,
    ParsedScan,
    Wavelength,
    XrdParseError,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.xrd import XrdStore, XrdStoreError

logger = logging.getLogger(__name__)


def replace_tokens(tokens: XrdFilenameTokens, **changes: Any) -> XrdFilenameTokens:
    """A copy of ``tokens`` with some fields replaced (the dataclass is frozen)."""
    return dataclasses.replace(tokens, **changes)

UNKNOWN_RADIATION = "Leave unknown (2θ only)"
RADIATION_CHOICES = [UNKNOWN_RADIATION, *[f"{n} Kα" for n in RADIATIONS]]
TARGET_AUTO = "auto"
TARGET_SAMPLE = "sample"
AMBER_CSS = ":host input, :host select { background-color: #fef3c7 !important; border-color: #f59e0b !important; }"


@dataclass
class XrdCandidate:
    """One XRD file of the import: what it contains and the widgets that review it."""

    path: Path
    parsed: ParsedScan | None = None
    error: str | None = None
    tokens: XrdFilenameTokens = field(default_factory=XrdFilenameTokens)
    #: where the batch in ``tokens`` comes from: always a B<number> token (``filename``); the composition text is never a batch
    batch_kind: str = "filename"
    duplicate_of: list[str] = field(default_factory=list)
    name_input: Any = None
    type_select: Any = None
    target_select: Any = None
    batch_input: Any = None
    cell_input: Any = None
    pot_input: Any = None
    composition_input: Any = None
    state_select: Any = None
    cycle_input: Any = None
    confirm_chk: Any = None
    row: Any = None

    @property
    def has_tokens(self) -> bool:
        t = self.tokens
        return any(v is not None for v in (t.batch, t.cell_id, t.potential_V, t.composition, t.state, t.cycle))


class XrdImportSection:
    """XRD candidates of one import: ``add`` while classifying, ``card`` to review, ``ingest`` to store."""

    def __init__(self, catalog_getter: Callable[[], CatalogManager | None]) -> None:
        self._catalog_getter = catalog_getter
        self.items: list[XrdCandidate] = []
        self._experiments: list[dict[str, Any]] = []
        self.type_all = pn.widgets.Select(
            name="Scan type for all XRD files",
            options={SCAN_TYPE_LABELS.get(t, t): t for t in SCAN_TYPES},
            value="ex-situ",
            width=210,
            margin=(2, 6),
            css_classes=["kabal-xrd-import-type"],
        )
        self.type_all.param.watch(self._type_for_all, "value")
        self.radiation = pn.widgets.Select(
            name="Radiation for files without a wavelength", options=RADIATION_CHOICES, value=UNKNOWN_RADIATION, width=300, margin=(2, 6),
            css_classes=["kabal-xrd-import-radiation"],
        )  # fmt: skip
        self.override = pn.widgets.Checkbox(
            name="Use this radiation for every XRD file (replace the wavelength found in the file)",
            value=False,
            margin=(2, 6),
        )
        self.dupes = pn.widgets.Checkbox(
            name="Import XRD files that are already in the project",
            value=False,
            margin=(2, 6),
            css_classes=["kabal-xrd-import-dupes"],
        )

    # ------------------------------------------------------------------------------------------------------ classifying

    def reset(self) -> None:
        self.items = []
        cat = self._catalog_getter()
        self._experiments = cat.search_experiments() if cat is not None else []
        self._batch_names = cat.batch_names() if cat is not None else []
        self._composition_names = XrdStore(cat).composition_names() if cat is not None else []

    def add(self, path: Path) -> XrdCandidate:
        """Read ``path`` (already recognised as XRD by content) into a candidate; a read error is kept on the candidate."""
        item = XrdCandidate(Path(path))
        try:
            item.parsed = parse_xrd_file(path)
            item.tokens = parse_xrd_filename(item.path.name)
            comp = item.tokens.composition
            if comp:  # an existing spelling of the same composition is reused instead of making a second one
                known = getattr(self, "_composition_names", [])
                comp = match_composition(comp, known) or comp
                if comp not in known:
                    known.append(comp)
                item.tokens = replace_tokens(item.tokens, composition=comp)
            store = self._store()
            if store is not None:
                item.duplicate_of = [s.scan_id for s in store.find_by_hash(item.parsed.file_hash)]
        except (XrdParseError, OSError) as exc:
            item.error = str(exc)
        except Exception as exc:
            logger.exception("Could not read %s", path)
            item.error = f"Unexpected error: {exc}"
        self.items.append(item)
        return item

    @property
    def n_ok(self) -> int:
        return sum(1 for it in self.items if it.parsed is not None)

    def _store(self) -> XrdStore | None:
        cat = self._catalog_getter()
        return XrdStore(cat) if cat is not None else None

    def _type_for_all(self, event: Any) -> None:
        for it in self.items:
            if it.type_select is not None:
                it.type_select.value = event.new

    # ---------------------------------------------------------------------------------------------------------- review

    def _target_options(self) -> dict[str, str]:
        opts = {
            "Auto: the experiment with the same batch and cell": TARGET_AUTO,
            "Sample-only entry (no electrochemistry)": TARGET_SAMPLE,
        }
        for e in self._experiments:
            opts[f"{format_base_experiment_label(e)} ({e['experiment_id']})"] = str(e["experiment_id"])
        return opts

    def _auto_hint(self, batch: str, cell: str) -> str:
        t = XrdFilenameTokens(batch=batch or None, cell_id=cell or None)
        ids = match_experiments(t, self._experiments)
        if len(ids) == 1:
            exp = next(e for e in self._experiments if str(e["experiment_id"]) == ids[0])
            return f"<span style='color:#15803d;'>→ {html.escape(format_base_experiment_label(exp))}</span>"
        if len(ids) > 1:
            return "<span style='color:#b45309;'>several experiments share this batch and cell: choose one (otherwise it becomes a sample-only entry)</span>"
        return "<span style='color:#64748b;'>no experiment with this batch and cell yet: sample-only entry unless the experiment is in this import</span>"

    def _row(self, it: XrdCandidate) -> pn.viewable.Viewable:
        if it.parsed is None:
            return pn.Row(
                pn.pane.HTML(f"<b>{html.escape(it.path.name)}</b><br><span style='color:#b91c1c; font-size:12px;'>{html.escape(it.error or '')}</span>", margin=0),
                margin=(2, 0), css_classes=["kabal-xrd-import-row", "kabal-xrd-import-error"], styles={"border-bottom": "1px solid #e3e1dc"},
            )  # fmt: skip
        p, t = it.parsed, it.tokens
        wl = p.wavelength
        rad = (
            f"{wl.radiation} Kα1 {wl.ka1:.4f} Å (from file)" if wl.known and wl.ka1 is not None
            else "<span class='kabal-xrd-nowl-flag' style='color:#b91c1c;'>no wavelength in the file: choose the radiation below</span>"
        )  # fmt: skip
        info = f"{p.n_points} points · 2θ {p.two_theta[0]:.2f}–{p.two_theta[-1]:.2f}° · {p.format} · {rad}" + (
            f" · {html.escape(p.acquired_at.replace('T', ' '))}" if p.acquired_at else ""
        )
        if it.duplicate_of:
            info += f"<br><span style='color:#9a3412;'>Already in the project as {', '.join(it.duplicate_of)} (skipped unless you tick the box below).</span>"
        w = {"margin": (0, 6)}
        it.name_input = pn.widgets.TextInput(
            name="Name", value=p.name or it.path.stem, width=260, css_classes=["kabal-xrd-import-name"], **w
        )
        it.type_select = pn.widgets.Select(
            name="Type",
            options={SCAN_TYPE_LABELS.get(t, t): t for t in SCAN_TYPES},
            value=self.type_all.value,
            width=200,
            **w,
        )
        it.target_select = pn.widgets.Select(
            name="Attach to",
            options=self._target_options(),
            value=TARGET_AUTO,
            width=330,
            css_classes=["kabal-xrd-import-target"],
            **w,
        )
        it.batch_input = pn.widgets.TextInput(
            name="Batch", value=t.batch or "", width=90, css_classes=["kabal-xrd-import-batch"], **w
        )
        it.cell_input = pn.widgets.TextInput(
            name="Cell", value=t.cell_id or "", width=90, css_classes=["kabal-xrd-import-cell"], **w
        )
        it.pot_input = pn.widgets.FloatInput(
            name="Potential E (V)", value=t.potential_V, step=0.01, width=120, css_classes=["kabal-xrd-import-pot"], **w
        )
        it.composition_input = pn.widgets.AutocompleteInput(
            name="Composition", value=t.composition or "", placeholder="not detected: type it", options=list(getattr(self, "_composition_names", [])), restrict=False,
            min_characters=1, case_sensitive=False, width=210, css_classes=["kabal-xrd-import-composition"], **w,
        )  # fmt: skip
        it.state_select = pn.widgets.Select(
            name="State", options={**{lbl: s for s, lbl in STATE_LABELS.items() if s != "unknown"}, "Unknown": "unknown"},
            value=t.state or "unknown", width=120, css_classes=["kabal-xrd-import-state"], **w,
        )  # fmt: skip
        it.cycle_input = pn.widgets.IntInput(
            name="Cycle", value=t.cycle or 1, start=1, step=1, width=70, css_classes=["kabal-xrd-import-cycle"], **w
        )
        it.confirm_chk = pn.widgets.Checkbox(
            name="Confirm values",
            value=not it.has_tokens,
            margin=(22, 6, 0, 6),
            css_classes=["kabal-xrd-import-confirm"],
        )
        hint = pn.pane.HTML(
            self._auto_hint(t.batch or "", t.cell_id or ""), margin=(0, 6), css_classes=["kabal-xrd-import-hint"]
        )
        note = pn.pane.HTML(
            "<span class='kabal-status-badge kabal-badge-amber' title='Read from the file name (unconfirmed)'>from filename, unconfirmed</span>" if it.has_tokens else "",
            margin=(22, 6, 0, 6), css_classes=["kabal-xrd-import-amber-note"],
        )  # fmt: skip
        amber_inputs = [
            wd
            for wd, tok in (
                (it.batch_input, t.batch), (it.cell_input, t.cell_id), (it.pot_input, t.potential_V),
                (it.composition_input, t.composition), (it.state_select, t.state), (it.cycle_input, t.cycle),
            )
            if tok is not None
        ]
        def _paint(confirmed: bool) -> None:
            for wd in amber_inputs:
                wd.stylesheets = [] if confirmed else [AMBER_CSS]
            if t.composition is None:  # "not detected": amber until the user types a composition, whatever the Confirm box says
                it.composition_input.stylesheets = [] if (it.composition_input.value or "").strip() else [AMBER_CSS]
            note.visible = not confirmed and it.has_tokens

        def _on_confirm(e: Any) -> None:
            _paint(bool(e.new))

        def _on_edit(_e: Any) -> None:
            if not it.confirm_chk.value:
                it.confirm_chk.value = True  # typing a value is confirming it
            hint.object = self._auto_hint(it.batch_input.value.strip(), it.cell_input.value.strip())
            _paint(bool(it.confirm_chk.value))

        it.confirm_chk.param.watch(_on_confirm, "value")
        for wd in (it.batch_input, it.cell_input, it.pot_input, it.composition_input, it.state_select, it.cycle_input):
            wd.param.watch(_on_edit, "value")
        _paint(bool(it.confirm_chk.value))
        return pn.Column(
            pn.pane.HTML(f"<b>{html.escape(it.path.name)}</b><br><span style='font-size:12px; color:#475569;'>{info}</span>", margin=(0, 0, 2, 0)),
            pn.FlexBox(it.name_input, it.type_select, it.target_select, margin=0, align_items="flex-end"),
            pn.FlexBox(it.batch_input, it.cell_input, it.composition_input, it.state_select, it.cycle_input, it.pot_input, it.confirm_chk, note, hint, margin=0, align_items="flex-end"),
            margin=(2, 0), css_classes=["kabal-xrd-import-row"], styles={"border-bottom": "1px solid #e3e1dc", "padding-bottom": "6px"},
        )  # fmt: skip

    def card(self) -> pn.Card | None:
        """The "XRD scans" card of the dialog (``None`` when the import has no XRD file)."""
        if not self.items:
            return None
        for it in self.items:
            it.row = self._row(it)
        bad = [it for it in self.items if it.parsed is None]
        msg = (
            f"<span style='color:#9a3412;'>{len(bad)} XRD file(s) cannot be read and will be skipped.</span>"
            if bad
            else ""
        )
        n = self.n_ok
        return pn.Card(
            pn.Column(
                pn.pane.HTML(
                    "<div style='font-size:12px; color:#475569;'>Values read from the file name are <span style='background:#fef3c7; padding:0 4px;'>amber</span> "
                    "until you confirm them (tick <b>Confirm values</b> or edit them). The potential uses the “p” decimal: 2p4V = 2.4 V.<br>"
                    "<b>Batch</b>: one you type or assign always wins and is never overwritten; otherwise a <b>B&lt;number&gt;</b> token in the file name "
                    "(<code>B21</code>) is the batch. The batch is never guessed from the material text.<br>"
                    "<b>Composition</b> is the text after the batch up to the state, potential or C-rate "
                    "(<code>2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V</code> → <code>V2S3Li2S_1-1M</code>). Upper / lower case and “-” / “_” do not matter when "
                    "matching, so a composition reuses the existing spelling it equals. "
                    "<b>State</b> comes from a Charge / Discharge / Pristine / OCV word (<code>Dischargeat</code>, <code>charged</code>); <b>Cycle</b> from a token such as "
                    "<code>C2</code> or <code>cycle2</code> (otherwise 1). Without a state word the state stays unknown.</div>", margin=(0, 0, 6, 0)),
                pn.FlexBox(self.type_all, self.radiation, margin=0, align_items="flex-end"), self.override, self.dupes,
                pn.pane.HTML(msg, margin=0), *[it.row for it in self.items], margin=0, sizing_mode="stretch_width",
            ),
            title=f"XRD scans ({n})", collapsed=False, header_background="#f5f3ff", header_color="#4c1d95", sizing_mode="stretch_width",
            margin=(0, 0, 10, 0), css_classes=["kabal-import-xrd-card"],
        )  # fmt: skip

    # ---------------------------------------------------------------------------------------------------------- storing

    def _fallback_wavelength(self) -> Wavelength | None:
        choice = self.radiation.value
        return None if choice == UNKNOWN_RADIATION else Wavelength.from_radiation(choice.split()[0], "user")

    def _resolve_target(self, it: XrdCandidate, experiments: list[dict[str, Any]]) -> tuple[str | None, str | None]:
        """``(experiment id or None, warning)``."""
        choice = it.target_select.value
        if choice == TARGET_SAMPLE:
            return None, None
        if choice != TARGET_AUTO:
            return choice, None
        ids = match_experiments(
            XrdFilenameTokens(batch=it.batch_input.value.strip() or None, cell_id=it.cell_input.value.strip() or None),
            experiments,
        )
        if len(ids) == 1:
            return ids[0], None
        if len(ids) > 1:
            return (
                None,
                f"{it.path.name}: several experiments share this batch and cell, stored as a sample-only entry (attach it in the scan's properties).",
            )
        return None, None

    def ingest(self) -> tuple[list[str], list[str], list[str]]:
        """Store the scans. Returns ``(imported scan ids, errors, notes)``; the caller reports them."""
        store = self._store()
        cat = self._catalog_getter()
        if store is None or cat is None:
            return [], ["Open or create a project first."], []
        experiments = (
            cat.search_experiments()
        )  # after the electrochemistry import: its new experiments can be matched too
        fallback = self._fallback_wavelength()
        imported: list[str] = []
        errors: list[str] = []
        notes: list[str] = []
        skipped = 0
        for it in self.items:
            if it.parsed is None:
                continue
            if it.duplicate_of and not self.dupes.value:
                skipped += 1
                continue
            p = it.parsed
            exp_id, warn = self._resolve_target(it, experiments)
            if warn:
                notes.append(warn)
            exp = next((e for e in experiments if str(e["experiment_id"]) == exp_id), None) if exp_id else None
            batch = it.batch_input.value.strip() or (exp.get("batch") if exp else None) or None
            cell = it.cell_input.value.strip() or (exp.get("cell_id") if exp else None) or None
            confirmed = bool(it.confirm_chk.value)
            pot = it.pot_input.value
            t = it.tokens
            flags = {}
            for key, parsed_value, now in (
                ("batch", t.batch, batch),
                ("cell", t.cell_id, cell),
                ("potential", t.potential_V, pot),
                ("date", t.date, t.date),
                ("composition", t.composition, it.composition_input.value.strip() or None),
                ("state", t.state, it.state_select.value if it.state_select.value != "unknown" else None),
                ("cycle", t.cycle, int(it.cycle_input.value) if it.cycle_input.value else None),
            ):
                if parsed_value is not None and parsed_value == now:
                    flags[key] = {"value": parsed_value, "confirmed": confirmed}
                    if key == "batch":
                        flags[key]["kind"] = it.batch_kind
            if flags:
                p.meta["filename_tokens"] = flags
            wl = fallback if fallback is not None and (self.override.value or not p.wavelength.known) else None
            try:
                scan = store.add_scan(
                    p, name=it.name_input.value, batch=batch, sample_name=cell, scan_type=it.type_select.value, experiment_id=exp_id,
                    potential_V=pot, wavelength=wl, composition=it.composition_input.value.strip() or None,
                    state=it.state_select.value, cycle=int(it.cycle_input.value) if it.cycle_input.value else None,
                )  # fmt: skip
                if pot is not None and not confirmed and flags.get("potential"):
                    store.update_scan(scan.scan_id, potential_source="filename")
                imported.append(scan.scan_id)
            except XrdStoreError as exc:
                errors.append(f"{it.path.name}: {exc}")
            except Exception as exc:
                logger.exception("Could not store %s", it.path)
                errors.append(f"{it.path.name}: {exc}")
        if skipped:
            notes.append(f"{skipped} XRD file(s) already in the project (skipped).")
        no_wl = [i for i in imported if not store.require_scan(i).has_wavelength]
        if no_wl:
            notes.append(
                f"{len(no_wl)} XRD scan(s) without a wavelength (2θ only): set the radiation in the scan's properties."
            )
        return imported, errors, notes


__all__ = ["TARGET_AUTO", "TARGET_SAMPLE", "XrdCandidate", "XrdImportSection"]
