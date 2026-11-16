"""The XPS part of the one Import dialog (Phase 14a).

``ImportDialog`` classifies each chosen file by CONTENT (``core.xps.detect``); PHI files come here. Each acquisition gets a name, an
optional experiment link (default: a sample entry under its batch, design section 0 item 4) and the values read from its stage-position
name (batch, composition, state, potential in the XPS convention ``035V`` = 0.35 V), **amber until the user confirms them**. The
potential field has a ± button (a name may lack its minus: ``013V`` for −0.13 V) and a discharged sample with a small positive potential
gets an amber "check sign" hint. Depth profiles (``.pro``) are recognised and listed but stored only from step 14e. Nothing is stored
before the dialog's confirm button; ``ingest`` then stores the acquisitions. Files of the same sample (same batch and position name,
``core.xps.samples``) become ONE sample entry: each row says which entry or which other file of the import it joins.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import panel as pn

from kabal.core.filename_tokens import match_composition
from kabal.core.linking import format_base_experiment_label
from kabal.core.xps.filename import (
    CHECK_SIGN_BELOW_V,
    CHECK_SIGN_MAX_V,
    XpsFilenameTokens,
    check_sign_hint,
    tokens_for_file,
)
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.lines import region_labels
from kabal.core.xps.model import PHI_DEPTH_PROFILE, STATE_LABELS, ParsedXps, XpsParseError
from kabal.core.xps.profile import (
    KIND_LABELS,
    SPUTTER_CYCLE_TITLE,
    cycle_tick_labels,
    cycle_times,
    profile_note,
    sample_kind,
    sputter_info,
)
from kabal.core.xps.samples import group_key
from kabal.storage.catalog import CatalogManager
from kabal.storage.xps import XpsStore, XpsStoreError

logger = logging.getLogger(__name__)

TARGET_SAMPLE = "sample"
AMBER_CSS = ":host input, :host select { background-color: #fef3c7 !important; border-color: #f59e0b !important; }"
PROFILE_NOTE = "Depth profile: recognised, imported from step 14e on (not stored now)."
CHECK_SIGN_HTML = (
    "<span class='kabal-status-badge kabal-badge-amber kabal-xps-check-sign' title='A discharged sample with a positive potential near 0 V: "
    "the minus may be missing from the name (013V for −0.13 V). Use ± to flip the sign.'>check sign</span>"
)


@dataclass
class XpsCandidate:
    """One XPS file of the import: what it contains and the widgets that review it."""

    path: Path
    data: bytes | None = None
    parsed: ParsedXps | None = None
    error: str | None = None
    tokens: XpsFilenameTokens = field(default_factory=XpsFilenameTokens)
    duplicate_of: list[str] = field(default_factory=list)
    name_input: Any = None
    target_select: Any = None
    batch_input: Any = None
    composition_input: Any = None
    state_select: Any = None
    pot_input: Any = None
    sign_btn: Any = None
    sign_hint: Any = None
    confirm_chk: Any = None
    row: Any = None

    @property
    def importable(self) -> bool:
        return self.parsed is not None and not self.parsed.is_depth_profile


class XpsImportSection:
    """XPS candidates of one import: ``add`` while classifying, ``card`` to review, ``ingest`` to store."""

    def __init__(self, catalog_getter: Callable[[], CatalogManager | None]) -> None:
        self._catalog_getter = catalog_getter
        self.items: list[XpsCandidate] = []
        self._experiments: list[dict[str, Any]] = []
        self._composition_names: list[str] = []
        self.dupes = pn.widgets.Checkbox(
            name="Import XPS files that are already in the project", value=False, margin=(2, 6), css_classes=["kabal-xps-import-dupes"]
        )
        #: the project's "check sign" threshold (user's answer 14: 0.2 V by default, editable); stored in the project when changed
        self.check_sign_below = pn.widgets.FloatInput(
            name="“check sign” below (V)", value=CHECK_SIGN_BELOW_V, start=0.01, end=CHECK_SIGN_MAX_V, step=0.05, width=150,
            margin=(2, 6), css_classes=["kabal-xps-import-threshold"],
            description="A discharged sample with 0 < E < this value is marked 'check sign' (project setting)",
        )  # fmt: skip
        self.check_sign_below.param.watch(self._on_threshold, "value")
        self._loading_threshold = False

    # ------------------------------------------------------------------------------------------------------ classifying

    def reset(self) -> None:
        self.items = []
        cat = self._catalog_getter()
        self._experiments = cat.search_experiments() if cat is not None else []
        self._composition_names = cat.composition_names() if cat is not None else []
        store = self._store()
        self._loading_threshold = True
        try:
            self.check_sign_below.value = store.check_sign_threshold() if store is not None else CHECK_SIGN_BELOW_V
        finally:
            self._loading_threshold = False

    @property
    def threshold(self) -> float:
        v = self.check_sign_below.value
        return float(v) if v is not None and 0 < v <= CHECK_SIGN_MAX_V else CHECK_SIGN_BELOW_V

    def _on_threshold(self, event: Any) -> None:
        if self._loading_threshold:
            return
        store = self._store()
        if store is not None and event.new is not None:
            try:
                store.set_check_sign_threshold(event.new)
            except XpsStoreError as exc:
                logger.warning("Check-sign threshold not stored: %s", exc)
        for it in self.items:  # repaint the hints with the new threshold
            if it.sign_hint is not None:
                it.sign_hint.object = CHECK_SIGN_HTML if self.needs_sign_check(it) else ""

    def _store(self) -> XpsStore | None:
        cat = self._catalog_getter()
        return XpsStore(cat) if cat is not None else None

    def add(self, path: Path) -> XpsCandidate:
        """Read ``path`` (already recognised as XPS by content) into a candidate; a read error is kept on the candidate."""
        item = XpsCandidate(Path(path))
        try:
            item.data = item.path.read_bytes()
            item.parsed = parse_phi_bytes(item.data, item.path.name)
            item.tokens = tokens_for_file(item.path.name, item.parsed.position_name)
            if item.tokens.composition:
                comp = match_composition(item.tokens.composition, self._composition_names) or item.tokens.composition
                item.tokens = XpsFilenameTokens(
                    item.tokens.batch, item.tokens.potential_V, item.tokens.potential_token, item.tokens.state, comp, item.tokens.source
                )
            store = self._store()
            if store is not None:
                item.duplicate_of = [a.acq_id for a in store.find_by_hash(item.parsed.file_hash)]
        except (XpsParseError, OSError) as exc:
            item.error = str(exc)
        except Exception as exc:
            logger.exception("Could not read %s", path)
            item.error = f"Unexpected error: {exc}"
        self.items.append(item)
        return item

    @property
    def n_ok(self) -> int:
        return sum(1 for it in self.items if it.importable)

    # ---------------------------------------------------------------------------------------------------------- review

    def _target_options(self) -> dict[str, str]:
        opts = {"Sample entry under its batch (no experiment)": TARGET_SAMPLE}
        for e in self._experiments:
            opts[f"{format_base_experiment_label(e)} ({e['experiment_id']})"] = str(e["experiment_id"])
        return opts

    def _info(self, it: XpsCandidate) -> str:
        p = it.parsed
        assert p is not None
        labels = region_labels([r.name for r in p.regions], [r.atomic_number for r in p.regions])
        bits = [
            ("depth profile, " + f"{p.n_cycles} cycles") if p.is_depth_profile else "spectrum",
            f"{len(p.regions)} regions: " + ", ".join(labels),
            p.source_label or "",
            p.acquired_date or "",
            f"position {p.position_id} “{html.escape(p.position_name or '')}”" if p.position_id is not None else "",
        ]
        info = " · ".join(html.escape(b) if not b.startswith("position") else b for b in bits if b)
        sample = self.sample_note(it)
        if sample:
            info += f"<br><span class='kabal-xps-import-sample' style='color:#1f3a5f;'>{html.escape(sample)}</span>"
        if it.duplicate_of:
            info += (
                f"<br><span style='color:#9a3412;'>Already in the project as {', '.join(it.duplicate_of)} "
                "(skipped unless you tick the box below).</span>"
            )
        return info

    def _key(self, it: XpsCandidate) -> tuple[str, str]:
        assert it.parsed is not None
        return group_key(it.tokens.batch, it.parsed.position_name or it.path.stem)

    def sample_note(self, it: XpsCandidate) -> str:
        """Which sample entry the file will join (an existing one, or an earlier file of this import), or ``""`` for a new one. Uses the
        batch and name read from the file; the Name / Batch typed in the row before importing decide in the end."""
        if not it.importable:
            return ""
        store = self._store()
        name = it.parsed.position_name or it.path.stem if it.parsed else ""
        entry = store.find_entry(it.tokens.batch, name) if store is not None else None
        if entry is not None:
            n = len(store.members(entry.acq_id)) if store is not None else 1
            return f"Joins the sample entry {entry.name} ({entry.acq_id}, {n} file{'s' if n != 1 else ''} so far)."
        key = self._key(it)
        first = next((o for o in self.items if o is not it and o.importable and self._key(o) == key), None)
        if first is not None and self.items.index(first) < self.items.index(it):
            return f"Same sample as {first.path.name}: imported as one entry."
        return ""

    def _row(self, it: XpsCandidate) -> pn.viewable.Viewable:
        if it.parsed is None:
            return pn.Row(
                pn.pane.HTML(f"<b>{html.escape(it.path.name)}</b><br><span style='color:#b91c1c; font-size:12px;'>{html.escape(it.error or '')}</span>", margin=0),
                margin=(2, 0), css_classes=["kabal-xps-import-row", "kabal-xps-import-error"], styles={"border-bottom": "1px solid #e3e1dc"},
            )  # fmt: skip
        if it.parsed.file_type == PHI_DEPTH_PROFILE:
            return pn.pane.HTML(
                f"<b>{html.escape(it.path.name)}</b><br><span style='font-size:12px; color:#475569;'>{self._info(it)}</span>"
                f"<br><span style='font-size:12px; color:#475569;'>{self.profile_summary(it.parsed)}</span>"
                f"<br><span style='font-size:12px; color:#9a3412;'>{PROFILE_NOTE}</span>",
                margin=(2, 0), css_classes=["kabal-xps-import-row", "kabal-xps-import-profile"],
                styles={"border-bottom": "1px solid #e3e1dc", "padding-bottom": "6px"},
            )  # fmt: skip
        t = it.tokens
        w = {"margin": (0, 6)}
        it.name_input = pn.widgets.TextInput(
            name="Name", value=it.parsed.position_name or it.path.stem, width=230, css_classes=["kabal-xps-import-name"], **w
        )
        it.target_select = pn.widgets.Select(
            name="Attach to", options=self._target_options(), value=TARGET_SAMPLE, width=330, css_classes=["kabal-xps-import-target"], **w
        )
        it.batch_input = pn.widgets.TextInput(name="Batch", value=t.batch or "", width=90, css_classes=["kabal-xps-import-batch"], **w)
        it.composition_input = pn.widgets.AutocompleteInput(
            name="Composition", value=t.composition or "", placeholder="not detected: type it", options=list(self._composition_names),
            restrict=False, min_characters=1, case_sensitive=False, width=200, css_classes=["kabal-xps-import-composition"], **w,
        )  # fmt: skip
        it.state_select = pn.widgets.Select(
            name="State", options={**{lbl: s for s, lbl in STATE_LABELS.items() if s != "unknown"}, "Unknown": "unknown"},
            value=t.state or "unknown", width=120, css_classes=["kabal-xps-import-state"], **w,
        )  # fmt: skip
        it.pot_input = pn.widgets.FloatInput(
            name="Potential E (V)", value=t.potential_V, step=0.01, width=110, css_classes=["kabal-xps-import-pot"], **w
        )
        it.sign_btn = pn.widgets.Button(
            name="±", width=34, margin=(22, 2, 0, 0), css_classes=["kabal-xps-import-flip"],
            description="Flip the sign of the potential (a name may lack its minus: 013V for −0.13 V)",
        )  # fmt: skip
        it.sign_hint = pn.pane.HTML("", margin=(22, 6, 0, 6), css_classes=["kabal-xps-import-sign-hint"])
        it.confirm_chk = pn.widgets.Checkbox(
            name="Confirm values", value=not t.has_tokens, margin=(22, 6, 0, 6), css_classes=["kabal-xps-import-confirm"]
        )
        note = pn.pane.HTML(
            "<span class='kabal-status-badge kabal-badge-amber' title='Read from the position / file name (unconfirmed)'>"
            "from name, unconfirmed</span>" if t.has_tokens else "",
            margin=(22, 6, 0, 6), css_classes=["kabal-xps-import-amber-note"],
        )  # fmt: skip
        amber = [
            wd
            for wd, tok in (
                (it.batch_input, t.batch), (it.composition_input, t.composition), (it.state_select, t.state), (it.pot_input, t.potential_V),
            )
            if tok is not None
        ]  # fmt: skip

        def _paint(confirmed: bool) -> None:
            for wd in amber:
                wd.stylesheets = [] if confirmed else [AMBER_CSS]
            note.visible = not confirmed and t.has_tokens
            it.sign_hint.object = CHECK_SIGN_HTML if self.needs_sign_check(it) else ""

        def _on_edit(_e: Any) -> None:
            if not it.confirm_chk.value:
                it.confirm_chk.value = True  # typing a value is confirming it
            _paint(True)

        def _flip(_e: Any) -> None:
            if it.pot_input.value is not None:
                it.pot_input.value = -float(it.pot_input.value)

        it.confirm_chk.param.watch(lambda e: _paint(bool(e.new)), "value")
        for wd in (it.batch_input, it.composition_input, it.state_select, it.pot_input):
            wd.param.watch(_on_edit, "value")
        it.sign_btn.on_click(_flip)
        _paint(bool(it.confirm_chk.value))
        return pn.Column(
            pn.pane.HTML(f"<b>{html.escape(it.path.name)}</b><br><span style='font-size:12px; color:#475569;'>{self._info(it)}</span>", margin=(0, 0, 2, 0)),
            pn.FlexBox(it.name_input, it.target_select, margin=0, align_items="flex-end"),
            pn.FlexBox(
                it.batch_input, it.composition_input, it.state_select, it.pot_input, it.sign_btn, it.sign_hint, it.confirm_chk, note,
                margin=0, align_items="flex-end",
            ),
            margin=(2, 0), css_classes=["kabal-xps-import-row"], styles={"border-bottom": "1px solid #e3e1dc", "padding-bottom": "6px"},
        )  # fmt: skip

    def needs_sign_check(self, it: XpsCandidate) -> bool:
        if it.state_select is None or it.pot_input is None:
            return False
        return check_sign_hint(it.state_select.value, it.pot_input.value, self.threshold)

    @staticmethod
    def profile_summary(parsed: ParsedXps) -> str:
        """Sputtered / surface-only, the ion source as the header gives it, the cycles with their decoded times marked unverified,
        and the monatomic Ar+ caution (HTML)."""
        info = sputter_info(parsed.header)
        kind = KIND_LABELS[sample_kind(parsed.file_type, info.mode)]
        ticks = cycle_tick_labels(parsed.n_cycles, cycle_times(parsed.tables, info.mode))
        bits = [f"<b>{kind}</b>", f"SputterMode {html.escape(info.mode or '(not stated)')}"]
        if info.source_text:
            bits.append(f"ion source (as in the header): <code>{html.escape(info.source_text, quote=False)}</code>")
        bits.append(f"{SPUTTER_CYCLE_TITLE}s: " + ", ".join(html.escape(t) for t in ticks))
        out = " · ".join(bits)
        note = profile_note(info) if kind == KIND_LABELS["sputtered"] else None
        if note:
            out += f"<br><span class='kabal-xps-sputter-note' style='color:#92400e;'>{html.escape(note)}</span>"
        return out

    def card(self) -> pn.Card | None:
        """The "XPS acquisitions" card of the dialog (``None`` when the import has no XPS file)."""
        if not self.items:
            return None
        for it in self.items:
            it.row = self._row(it)
        bad = [it for it in self.items if it.parsed is None]
        profiles = [it for it in self.items if it.parsed is not None and it.parsed.is_depth_profile]
        msgs = []
        if bad:
            msgs.append(f"{len(bad)} XPS file(s) cannot be read and will be skipped.")
        if profiles:
            msgs.append(f"{len(profiles)} depth profile(s): imported from step 14e on, skipped now.")
        return pn.Card(
            pn.Column(
                pn.pane.HTML(
                    "<div style='font-size:12px; color:#475569;'>Values read from the stage-position name are "
                    "<span style='background:#fef3c7; padding:0 4px;'>amber</span> until you confirm them (tick <b>Confirm values</b> or edit them). "
                    "<b>Potential</b> (XPS names): implicit decimal after the first digit, <code>035V</code> = 0.35 V, <code>21V</code> = 2.1 V, "
                    "<code>-013V</code> = −0.13 V; <b>±</b> flips the sign. A discharged sample with 0 &lt; E &lt; the "
                    "<i>check sign</i> threshold below (0.2 V by default, a project setting) is marked <i>check sign</i>. "
                    "<b>State</b>: <code>prist</code> = pristine, <code>Dch</code> = discharged, <code>Ch</code> = charged. "
                    "<b>Batch</b>: a <code>B&lt;number&gt;</code> token. Each acquisition is a sample entry under its batch unless you link an experiment.</div>",
                    margin=(0, 0, 6, 0),
                ),
                pn.FlexBox(self.dupes, self.check_sign_below, margin=0, align_items="flex-end"),
                pn.pane.HTML(f"<span style='color:#9a3412;'>{' '.join(msgs)}</span>" if msgs else "", margin=0),
                *[it.row for it in self.items],
                margin=0, sizing_mode="stretch_width",
            ),
            title=f"XPS acquisitions ({self.n_ok})", collapsed=False, header_background="#ecfeff", header_color="#155e75",
            sizing_mode="stretch_width", margin=(0, 0, 10, 0), css_classes=["kabal-import-xps-card"],
        )  # fmt: skip

    # ---------------------------------------------------------------------------------------------------------- storing

    def ingest(self) -> tuple[list[str], list[str], list[str]]:
        """Store the acquisitions. Returns ``(imported ids, errors, notes)``; the caller reports them."""
        store = self._store()
        if store is None:
            return [], ["Open or create a project first."], []
        imported: list[str] = []
        errors: list[str] = []
        notes: list[str] = []
        skipped = profiles = 0
        for it in self.items:
            if it.parsed is None:
                continue
            if it.parsed.is_depth_profile:
                profiles += 1
                continue
            if it.duplicate_of and not self.dupes.value:
                skipped += 1
                continue
            t = it.tokens
            confirmed = bool(it.confirm_chk.value)
            batch = it.batch_input.value.strip() or None
            comp = it.composition_input.value.strip() or None
            state = it.state_select.value
            pot = it.pot_input.value
            flags: dict[str, dict[str, Any]] = {}
            for key, parsed_value, now in (
                ("batch", t.batch, batch), ("composition", t.composition, comp),
                ("state", t.state, state if state != "unknown" else None), ("potential", t.potential_V, pot),
            ):  # fmt: skip
                if parsed_value is not None and parsed_value == now:
                    flags[key] = {"value": parsed_value, "confirmed": confirmed}
            target = it.target_select.value
            try:
                acq = store.add_acquisition(
                    it.parsed, it.data, name=it.name_input.value, batch=batch, composition=comp,
                    experiment_id=None if target == TARGET_SAMPLE else target, state=state, potential_V=pot,
                    potential_from_filename=bool(flags.get("potential")) and not confirmed, filename_tokens=flags or None,
                )  # fmt: skip
                imported.append(acq.acq_id)
                if not acq.is_entry:
                    entry = store.require(acq.entry_id)
                    notes.append(f"{it.path.name} joined the sample {entry.name} ({entry.acq_id}).")
                if acq.is_entry and check_sign_hint(acq.state, acq.potential_V, self.threshold):
                    notes.append(f"{acq.name}: discharged with E = {acq.potential_V:+.2f} V, check the sign.")
            except XpsStoreError as exc:
                errors.append(f"{it.path.name}: {exc}")
            except Exception as exc:
                logger.exception("Could not store %s", it.path)
                errors.append(f"{it.path.name}: {exc}")
        if skipped:
            notes.append(f"{skipped} XPS file(s) already in the project (skipped).")
        if profiles:
            notes.append(f"{profiles} XPS depth profile(s) not imported (step 14e).")
        return imported, errors, notes


__all__ = ["TARGET_SAMPLE", "XpsCandidate", "XpsImportSection"]
