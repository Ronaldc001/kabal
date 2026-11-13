"""Library multi-select action bar: with one or more items checked, assign a batch, a reference electrode or a scan state to all of them.

The bar sits above the Library list and is hidden while nothing is checked. Each action opens its editor in an overlay drawer on the
right (an autocomplete for the batch, the reference dropdown, a segmented control for the state; :mod:`kabal.ui.drawer`), so the list
and the plots keep their place, and applies it to every checked experiment and sample-only XRD entry. The state and the counting time
apply to XRD scans only: the checked scans plus the scans linked to the checked experiments.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import panel as pn

from kabal.core.xrd.evolution import STATE_LABELS, STATES
from kabal.storage.catalog import CatalogManager
from kabal.storage.xrd import XrdStore
from kabal.ui.drawer import Drawer
from kabal.ui.reference_picker import ReferencePicker

logger = logging.getLogger(__name__)

STATE_ICONS = {"charged": "▲", "discharged": "▼", "pristine": "■", "unknown": "?"}
STATE_BUTTONS = {f"{STATE_ICONS[s]} {STATE_LABELS[s]}": s for s in STATES}

#: the Actions ▾ menu: item -> editor key
MENU_KEYS = {
    "Assign batch…": "batch",
    "Assign composition…": "composition",
    "Set reference electrode…": "reference",
    "Set state…": "state",
    "Set counting time…": "count_time",
    "Confirm batches from file names": "confirm",
    "Re-read file names": "reread",
}
MENU_CSS = ".bk-btn { font-size: 12px !important; padding: 2px 8px !important; line-height: 1.5 !important; }"

BAR_CSS = """
:host { width: 100%; }
.bk-btn { font-size: 12px !important; padding: 2px 8px !important; line-height: 1.5 !important; }
"""


def apply_batch(catalog: CatalogManager, exp_ids: list[str], scan_ids: list[str], batch: str) -> int:
    """Put every checked experiment and sample-only scan in ``batch`` (blank clears it). Returns how many items changed."""
    value = (batch or "").strip()
    store = XrdStore(catalog)
    for eid in exp_ids:
        catalog.update_experiment(
            eid, batch=value or None, batch_confirmed=bool(value), batch_source="user" if value else "none"
        )
    for sid in scan_ids:
        store.update_scan(sid, batch=value)
    return len(exp_ids) + len(scan_ids)


def apply_composition(catalog: CatalogManager, exp_ids: list[str], scan_ids: list[str], composition: str) -> int:
    """Set the composition of every checked experiment and sample-only scan (blank clears it); an existing spelling of the same
    composition is reused. Returns how many items changed."""
    from kabal.core.filename_tokens import match_composition

    value = " ".join((composition or "").split())
    value = (match_composition(value, catalog.composition_names()) or value) if value else ""
    store = XrdStore(catalog)
    for eid in exp_ids:
        catalog.update_experiment(
            eid, composition=value, composition_confirmed=bool(value), composition_source="user" if value else "none"
        )
    for sid in scan_ids:
        store.update_scan(sid, composition=value)
    return len(exp_ids) + len(scan_ids)


def apply_reread(catalog: CatalogManager, exp_ids: list[str], scan_ids: list[str]) -> int:
    """Re-read the file names of the checked experiments, the checked scans and the scans of the checked experiments with the current
    parser. Values the user typed or confirmed are never replaced; the new ones are stored amber. Returns how many items changed."""
    store = XrdStore(catalog)
    n = catalog.reread_experiment_name_tokens(exp_ids)
    ids = scans_for_state(catalog, exp_ids, scan_ids)
    changes = [c for c in store.filename_changes(ids) if not c.locked]
    touched = {c.scan_id for c in changes}
    store.apply_filename_changes(changes)
    return n + len(touched)


def apply_reference(catalog: CatalogManager, exp_ids: list[str], scan_ids: list[str], reference: str) -> int:
    """Set the reference electrode of every checked experiment and scan (blank: state none, so they inherit the batch default)."""
    value = (reference or "").strip()
    store = XrdStore(catalog)
    for eid in exp_ids:
        catalog.update_experiment(
            eid,
            reference_electrode=value,
            reference_electrode_confirmed=bool(value),
            reference_electrode_source="user" if value else "none",
        )
    for sid in scan_ids:
        store.update_scan(sid, reference_electrode=value)
    return len(exp_ids) + len(scan_ids)


def scans_for_state(catalog: CatalogManager, exp_ids: list[str], scan_ids: list[str]) -> list[str]:
    """The XRD scans a state applies to: the checked sample-only scans plus every scan of the checked experiments."""
    store = XrdStore(catalog)
    out = list(scan_ids)
    for eid in exp_ids:
        out += [s.scan_id for s in store.list_scans(experiment_id=eid) if s.scan_id not in out]
    return out


def apply_count_time(catalog: CatalogManager, exp_ids: list[str], scan_ids: list[str], seconds: float | None) -> int:
    """Set the counting time (s per point) of the XRD scans of the selection (``None`` clears it); returns how many scans changed.
    Validated by the store (a positive number of seconds)."""
    store = XrdStore(catalog)
    ids = scans_for_state(catalog, exp_ids, scan_ids)
    for sid in ids:
        store.update_scan(sid, time_per_step_s=seconds)
    return len(ids)


def apply_state(catalog: CatalogManager, exp_ids: list[str], scan_ids: list[str], state: str) -> int:
    """Set the electrochemical state of the scans of the selection; returns how many scans changed."""
    return XrdStore(catalog).set_scan_state(scans_for_state(catalog, exp_ids, scan_ids), state)


class LibraryActionBar:
    """The compact bar and its editor. ``selection()`` returns ``(experiment ids, sample-only scan ids)`` currently checked."""

    def __init__(
        self,
        get_catalog: Callable[[], CatalogManager | None],
        selection: Callable[[], tuple[list[str], list[str]]],
        on_applied: Callable[[str], None],
    ) -> None:
        self._get_catalog = get_catalog
        self._selection = selection
        self._on_applied = on_applied
        self._open: str | None = None

        self.count = pn.pane.HTML("", margin=(0, 8, 0, 0), align="center", css_classes=["kabal-lib-actionbar-count"])
        #: one compact row: how many are checked and a single Actions ▾ menu (the editors open under it only while one is in use)
        self.menu = pn.widgets.MenuButton(
            name="Actions ▾", items=list(MENU_KEYS), button_type="default", width=190, height=28, margin=0, align="center",
            css_classes=["kabal-lib-actions-menu"], stylesheets=[MENU_CSS],
        )  # fmt: skip
        # onlychanged=False: choosing the same item twice must fire again (it closes the editor it opened)
        self.menu.param.watch(lambda e: self._toggle(MENU_KEYS.get(str(e.new))), "clicked", onlychanged=False)
        self._bar = pn.Row(
            self.count, pn.Spacer(sizing_mode="stretch_width"), self.menu,
            sizing_mode="stretch_width", margin=0, styles={"align-items": "center", "gap": "6px", "flex-wrap": "nowrap"},
        )  # fmt: skip

        self.batch_input = pn.widgets.AutocompleteInput(
            options=[], restrict=False, case_sensitive=False, min_characters=0,
            placeholder="Type or pick a batch (empty clears)", sizing_mode="stretch_width", margin=0,
        )  # fmt: skip
        self._batch_editor = self._editor("Assign batch", self.batch_input, "batch")

        self.composition_input = pn.widgets.AutocompleteInput(
            options=[], restrict=False, case_sensitive=False, min_characters=0,
            placeholder="Type or pick a composition (empty clears)", sizing_mode="stretch_width", margin=0,
        )  # fmt: skip
        self._composition_editor = self._editor("Assign composition", self.composition_input, "composition")

        self.ref_picker = ReferencePicker(self._get_catalog(), none_label="Clear (inherit from batch)")
        self._ref_editor = self._editor("Set reference electrode", self.ref_picker.panel, "reference")

        self.state_group = pn.widgets.RadioButtonGroup(
            options=list(STATE_BUTTONS), value=list(STATE_BUTTONS)[-1], button_type="default", button_style="outline",
            sizing_mode="stretch_width", margin=0, css_classes=["kabal-lib-state-group"],
        )  # fmt: skip
        self.state_note = pn.pane.HTML("", margin=(2, 0, 0, 0))
        self._state_editor = self._editor("Set scan state", pn.Column(self.state_group, self.state_note, margin=0), "state")

        self.count_time_input = pn.widgets.FloatInput(
            name="Counting time (s per point), blank = unknown", value=None, start=0.0, step=1.0,
            sizing_mode="stretch_width", margin=0, css_classes=["kabal-lib-count-time"],
        )  # fmt: skip
        self.count_time_note = pn.pane.HTML("", margin=(2, 0, 0, 0))
        self._count_time_editor = self._editor(
            "Set counting time", pn.Column(self.count_time_input, self.count_time_note, margin=0), "count_time"
        )

        self._editors = {
            "batch": self._batch_editor, "composition": self._composition_editor, "reference": self._ref_editor, "state": self._state_editor,
            "count_time": self._count_time_editor,
        }  # fmt: skip
        for ed in self._editors.values():
            ed.visible = False
        #: the editors open in one NON-modal drawer (the title names the action, the subtitle says "Applies to N selected" and follows
        #: the Library ticks live, which stay editable); closing it (✕, Esc) cancels
        self.drawer = Drawer(
            "Library action", pn.Column(*self._editors.values(), margin=0, sizing_mode="stretch_width"),
            key="library-action", on_close=lambda: self._toggle(None) if self._open else None, modal=False,
        )  # fmt: skip
        self.panel = pn.Column(
            self._bar,
            sizing_mode="stretch_width", visible=False, margin=(0, 0, 8, 0), stylesheets=[BAR_CSS],
            css_classes=["kabal-lib-actionbar"],
            styles={"background": "#f8fafc", "border": "1px solid #e3e1dc", "border-radius": "6px", "padding": "4px 8px"},
        )  # fmt: skip

    # ------------------------------------------------------------------------------------------------------ layout

    def _editor(self, title: str, body: object, key: str) -> pn.Column:
        apply_btn = pn.widgets.Button(
            name="Apply", button_type="primary", width=70, margin=(6, 4, 0, 0), css_classes=[f"kabal-lib-apply-{key}"]
        )
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=70, margin=(6, 0, 0, 0))
        apply_btn.on_click(lambda _e, k=key: self._apply(k))
        cancel_btn.on_click(lambda _e: self._toggle(None))
        self._titles = {**getattr(self, "_titles", {}), key: title}
        return pn.Column(
            body, pn.Row(apply_btn, cancel_btn, margin=(8, 0, 0, 0)),
            sizing_mode="stretch_width", margin=0, css_classes=[f"kabal-lib-editor-{key}"],
        )  # fmt: skip

    def _toggle(self, key: str | None) -> None:
        if key in ("confirm", "reread"):  # no editor: these need no input
            self._apply(key)
            return
        self._open = None if key == self._open else key
        if self._open == "batch":
            cat = self._get_catalog()
            self.batch_input.options = cat.batch_names() if cat else []
            self.batch_input.value = ""
        elif self._open == "composition":
            cat = self._get_catalog()
            self.composition_input.options = cat.composition_names() if cat else []
            self.composition_input.value = ""
        elif self._open == "reference":
            self.ref_picker.catalog = self._get_catalog()
            self.ref_picker.reload()
            self.ref_picker.set("")
        elif self._open == "count_time":
            self.count_time_input.value = None
        for k, ed in self._editors.items():
            ed.visible = k == self._open
        if self._open:
            self.drawer.set_title(self._titles[self._open])
            self._show_applies_to()
            self.drawer.open()
        else:
            self.drawer.close()

    def _show_applies_to(self) -> None:
        """"Applies to N selected" in the drawer header (and the scan count of Set state), from the current Library ticks."""
        exp_ids, scan_ids = self._selection()
        self.drawer.set_subtitle(f"Applies to {len(exp_ids) + len(scan_ids)} selected")
        if self._open in ("state", "count_time"):
            cat = self._get_catalog()
            n = len(scans_for_state(cat, exp_ids, scan_ids)) if cat else 0
            note = f"<div style='font-size:12px;color:#64748b;'>Applies to {n} XRD scan{'s' if n != 1 else ''} of the selection.</div>"
            (self.state_note if self._open == "state" else self.count_time_note).object = note

    def refresh(self) -> None:
        """Show the bar while something is checked (and keep the count current); hide it and its editor otherwise."""
        exp_ids, scan_ids = self._selection()
        n = len(exp_ids) + len(scan_ids)
        self.panel.visible = n > 0
        self.count.object = f"<span style='font-size:12px;font-weight:600;color:#334155;'>{n} selected</span>"
        if n == 0 and self._open:
            self._toggle(None)
        elif self._open:
            self._show_applies_to()  # the drawer is non-modal: ticking or unticking while it is open updates it live

    # -------------------------------------------------------------------------------------------------------- apply

    def _apply(self, key: str) -> None:
        cat = self._get_catalog()
        exp_ids, scan_ids = self._selection()
        if cat is None or not (exp_ids or scan_ids):
            return
        if key == "batch":
            n = apply_batch(cat, exp_ids, scan_ids, self.batch_input.value or "")
            msg = f"Batch set on {n} item{'s' if n != 1 else ''}"
        elif key == "reference":
            if self.ref_picker.incomplete:
                self.ref_picker.other_name.placeholder = "Name it and press Use first"
                return
            n = apply_reference(cat, exp_ids, scan_ids, self.ref_picker.value)
            msg = f"Reference electrode set on {n} item{'s' if n != 1 else ''}"
        elif key == "composition":
            n = apply_composition(cat, exp_ids, scan_ids, self.composition_input.value or "")
            msg = f"Composition set on {n} item{'s' if n != 1 else ''}"
        elif key == "reread":
            n = apply_reread(cat, exp_ids, scan_ids)
            msg = (
                f"File names re-read: {n} item{'s' if n != 1 else ''} updated (amber until confirmed)"
                if n else "File names re-read: nothing to change (confirmed values are never replaced)"
            )
        elif key == "confirm":
            n = apply_confirm_batches(cat, exp_ids, scan_ids)
            msg = f"{n} batch{'es' if n != 1 else ''} confirmed" if n else "No batch read from a file name to confirm in the selection"
        elif key == "count_time":
            try:
                n = apply_count_time(cat, exp_ids, scan_ids, self.count_time_input.value or None)
            except Exception as exc:  # noqa: BLE001 - shown to the user, the drawer stays open
                logger.warning("Set counting time failed: %s", exc)
                self.count_time_note.object = f"<div style='font-size:12px;color:#b91c1c;'>{exc}</div>"
                return
            msg = f"Counting time set on {n} XRD scan{'s' if n != 1 else ''}"
        else:
            n = apply_state(cat, exp_ids, scan_ids, STATE_BUTTONS[self.state_group.value])
            msg = f"State changed on {n} scan{'s' if n != 1 else ''}"
        self._toggle(None)
        self._on_applied(msg)


def apply_confirm_batches(catalog: CatalogManager, exp_ids: list[str], scan_ids: list[str]) -> int:
    """Confirm the amber batches (read from a B<number> token) of the checked scans and of the
    scans of the checked experiments: they become the user's. Returns how many were confirmed."""
    return XrdStore(catalog).confirm_batches(scans_for_state(catalog, exp_ids, scan_ids))
