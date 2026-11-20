"""The one confirmation dialog used by every delete in the Library (Phase 10f).

Every delete (one experiment, a batch, the experiments ticked in the Library selection mode, a dataset) lists what will be deleted, says it cannot
be undone and that the original raw files on disk are NOT deleted, and enables its Delete button only once the user typed "yes".
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, ClassVar

import panel as pn
import param

from kabal.core.techniques import tag_labels

#: the word the user types to enable Delete (compared without case and surrounding spaces)
CONFIRM_WORD = "yes"

#: Lucide "trash-2" (ISC licence), drawn in ``currentColor`` so the button's CSS colours it (grey, red on hover)
TRASH_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/>'
    '<path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>'
    '<line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/></svg>'
)

#: the trash button: no frame, neutral grey, red on hover / focus
TRASH_BTN_CSS = """
:host { --kabal-trash: #8a8d93; }
.bk-btn {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 2px 4px !important;
    color: var(--kabal-trash) !important;
    cursor: pointer !important;
    min-height: 0 !important;
}
.bk-btn:hover, .bk-btn:focus-visible { color: #dc2626 !important; background: #fee2e2 !important; border-radius: 4px !important; }
.bk-btn svg { display: block; }
"""


def trash_button(tooltip: str, css_class: str) -> pn.widgets.Button:
    """A frameless trash-can button (Lucide "trash-2"), grey with a red hover, with ``tooltip`` as its title."""
    return pn.widgets.Button(
        name="",
        icon=TRASH_ICON_SVG,
        description=tooltip,
        button_type="light",
        width=28,
        height=28,
        margin=(0, 0, 0, 4),
        stylesheets=[TRASH_BTN_CSS],
        css_classes=["kabal-trash-btn", css_class],
        align="center",
    )


def is_confirmed(text: str | None) -> bool:
    """True when the typed confirmation is "yes" (any case, surrounding spaces ignored)."""
    return (text or "").strip().casefold() == CONFIRM_WORD


@dataclass
class DeleteSummary:
    """What a delete of some experiments removes from the project (shown in the dialog)."""

    names: list[str] = field(default_factory=list)
    techniques: list[str] = field(default_factory=list)
    n_files: int = 0
    n_xrd_scans: int = 0

    @property
    def count(self) -> int:
        return len(self.names)


def summarize_experiments(catalog: Any, experiment_ids: Iterable[str]) -> DeleteSummary:
    """Names, techniques (all of them, in the Library's tag spelling), imported files and linked XRD scans of ``experiment_ids``."""
    from kabal.core.linking import disambiguate_experiment_labels
    from kabal.storage.xrd import XrdStore

    ids = list(dict.fromkeys(experiment_ids))
    exps = [e for e in (catalog.get_experiment(i) for i in ids) if e]
    labels = disambiguate_experiment_labels(exps)
    try:
        tech_keys = catalog.experiment_technique_keys()
    except Exception:  # noqa: BLE001 - the list still shows names and files
        tech_keys = {}
    techniques: list[str] = []
    n_files = 0
    for e in exps:
        eid = e["experiment_id"]
        for t in tag_labels(tech_keys.get(eid, [])):
            if t not in techniques:
                techniques.append(t)
        n_files += sum(1 for m in catalog.get_experiment_members(eid) if not m.get("is_duplicate"))
    try:
        store = XrdStore(catalog)
        n_xrd = sum(1 for s in store.list_scans() if s.experiment_id in {e["experiment_id"] for e in exps})
    except Exception:  # noqa: BLE001
        n_xrd = 0
    names = [labels.get(e["experiment_id"]) or e.get("name") or e["experiment_id"] for e in exps]
    return DeleteSummary(names=names, techniques=techniques, n_files=n_files, n_xrd_scans=n_xrd)


def summary_html(summary: DeleteSummary, *, extra: str = "") -> str:
    """The body of the dialog for a delete of experiments: count, names, techniques, number of files, the two warnings."""
    n = summary.count
    shown = summary.names[:12]
    more = n - len(shown)
    items = "".join(f"<li>{html.escape(nm)}</li>" for nm in shown)
    if more > 0:
        items += f"<li><i>… and {more} more</i></li>"
    tech = ", ".join(summary.techniques) if summary.techniques else "none recorded"
    xrd = (
        f"<p style='margin:6px 0;'>{summary.n_xrd_scans} linked XRD scan{'s' if summary.n_xrd_scans != 1 else ''} "
        "stay in the project, unlinked from the experiment.</p>"
        if summary.n_xrd_scans
        else ""
    )
    return (
        f"{extra}"
        f"<p style='margin:0 0 6px 0;'><b>{n} experiment{'s' if n != 1 else ''}</b> will be deleted from this Kabal project:</p>"
        f"<ul class='kabal-delete-names' style='margin:0 0 6px 18px; padding:0; max-height:180px; overflow-y:auto;'>{items}</ul>"
        f"<p style='margin:6px 0;'>Techniques: {html.escape(tech)}<br>"
        f"Imported files: {summary.n_files}</p>{xrd}"
    )


def _names_list(names: list[str], css: str) -> str:
    shown = names[:12]
    items = "".join(f"<li>{html.escape(nm)}</li>" for nm in shown)
    if len(names) > len(shown):
        items += f"<li><i>… and {len(names) - len(shown)} more</i></li>"
    return f"<ul class='{css}' style='margin:0 0 6px 18px; padding:0; max-height:140px; overflow-y:auto;'>{items}</ul>"


def items_html(summary: DeleteSummary | None, scan_names: list[str], xps_names: list[str], n_xps_files: int) -> str:
    """The body of the selection-mode dialog when it holds XRD scans or XPS sample entries (2026-11-20): every kind listed by name."""
    parts: list[str] = []
    if summary is not None and summary.count:
        parts.append(summary_html(summary))
    if scan_names:
        n = len(scan_names)
        parts.append(f"<p style='margin:6px 0 4px 0;'><b>{n} XRD scan{'s' if n != 1 else ''}</b> (sample entries, with their saved "
                     f"processed patterns):</p>" + _names_list(scan_names, "kabal-delete-scans"))  # fmt: skip
    if xps_names:
        n = len(xps_names)
        parts.append(f"<p style='margin:6px 0 4px 0;'><b>{n} XPS sample{'s' if n != 1 else ''}</b> ({n_xps_files} imported file"
                     f"{'s' if n_xps_files != 1 else ''}, with their fits):</p>" + _names_list(xps_names, "kabal-delete-xps"))  # fmt: skip
    return "".join(parts)


class CompactModal(pn.reactive.ReactiveHTML):
    """Invisible; while it is on the page, ``body.kabal-modal-compact`` turns the app's large modal surface into a small centered
    card (``kabal.css``), the size of a confirmation. It is part of the dialog, so the class goes when the dialog is removed."""

    on = param.Boolean(default=True)

    _template = """<div id="kabal-compact-modal" style="display:none;"></div>"""

    _scripts: ClassVar[dict[str, str]] = {
        "render": "document.body.classList.toggle('kabal-modal-compact', !!data.on);",
        "on": "document.body.classList.toggle('kabal-modal-compact', !!data.on);",
        "remove": "document.body.classList.remove('kabal-modal-compact');",
    }


#: the dialog's controls: a 32 px "yes" box with a 12 px muted label, Cancel quiet, Delete the one red (filled) action, 40 px (size L)
CONFIRM_INPUT_CSS = """
.bk-input-group > label, label.bk-input-label { font-size: 12px !important; font-weight: 500 !important; color: #5b5e64 !important;
    margin: 0 0 4px 0 !important; }
input.bk-input { height: 32px !important; font-size: 14px !important; border: 1px solid #c9ccd1 !important; border-radius: 6px !important;
    padding: 0 10px !important; box-sizing: border-box !important; }
input.bk-input:focus { border-color: #1f3a5f !important; outline: none !important; box-shadow: 0 0 0 3px rgba(31, 58, 95, 0.12) !important; }
"""
DIALOG_DELETE_CSS = """
.bk-btn { height: 40px !important; padding: 0 18px !important; font-size: 14px !important; font-weight: 600 !important;
          background: #dc2626 !important; color: #ffffff !important; border: 1px solid #dc2626 !important; border-radius: 6px !important;
          box-shadow: none !important; }
.bk-btn:hover:not(:disabled) { background: #b91c1c !important; border-color: #b91c1c !important; }
.bk-btn:focus-visible { outline: 2px solid #b91c1c !important; outline-offset: 2px !important; }
.bk-btn:disabled { background: #f3d1d1 !important; border-color: #f3d1d1 !important; color: #ffffff !important; opacity: 1 !important;
                   cursor: not-allowed !important; }
"""
DIALOG_CANCEL_CSS = """
.bk-btn { height: 40px !important; padding: 0 18px !important; font-size: 14px !important; font-weight: 500 !important;
          background: #ffffff !important; color: #1c1d1f !important; border: 1px solid #8a8f98 !important; border-radius: 6px !important;
          box-shadow: none !important; }
.bk-btn:hover { background: #f6f5f2 !important; }
.bk-btn:focus-visible { outline: 2px solid #1f3a5f !important; outline-offset: 2px !important; }
"""


def build_delete_dialog(
    title: str,
    body_html: str,
    on_delete: Callable[[], None],
    on_cancel: Callable[[], None],
    *,
    delete_label: str = "Delete",
) -> pn.Column:
    """The dialog: what will be deleted, "cannot be undone", "raw files on disk are NOT deleted", a "yes" box, Cancel and Delete.

    Delete stays disabled until the box holds "yes" (checked on every keystroke). The column carries the widgets as attributes
    ``confirm_input`` and ``delete_button`` for the tests. It is drawn as a small centered card (:class:`CompactModal`)."""
    confirm = pn.widgets.TextInput(
        name='Type "yes" to confirm', placeholder="yes", sizing_mode="stretch_width", margin=(16, 0, 0, 0),
        css_classes=["kabal-delete-confirm"], stylesheets=[CONFIRM_INPUT_CSS],
    )  # fmt: skip
    delete_btn = pn.widgets.Button(
        name=delete_label, button_type="light", disabled=True, height=40, margin=0, css_classes=["kabal-delete-go"],
        stylesheets=[DIALOG_DELETE_CSS],
    )  # fmt: skip
    cancel_btn = pn.widgets.Button(
        name="Cancel", button_type="light", height=40, margin=0, css_classes=["kabal-delete-cancel"], stylesheets=[DIALOG_CANCEL_CSS]
    )

    def _typed(event: Any) -> None:
        delete_btn.disabled = not is_confirmed(event.new)

    confirm.param.watch(_typed, ["value_input", "value"])

    def _go(_e: Any) -> None:
        if is_confirmed(confirm.value_input) or is_confirmed(confirm.value):
            on_delete()

    delete_btn.on_click(_go)
    cancel_btn.on_click(lambda _e: on_cancel())

    warning = (
        "<div class='kabal-delete-warning' style='background:#fef2f2; border:1px solid #fecaca; border-radius:8px; "
        "padding:10px 12px; margin:12px 0 0 0; color:#7f1d1d; font-size:13px; line-height:1.45;'>"
        "<b>This cannot be undone.</b> The records are removed from the Kabal database only: "
        "<b>the original raw files on disk are NOT deleted</b> and can be imported again.</div>"
    )
    heading = (
        "<div style='display:flex; align-items:center; gap:12px; margin:0 32px 12px 0;'>"
        "<span style='flex:0 0 36px; width:36px; height:36px; border-radius:50%; background:#fee2e2; color:#dc2626; display:flex; "
        f"align-items:center; justify-content:center;'>{TRASH_ICON_SVG.replace('width="16" height="16"', 'width="18" height="18"')}</span>"
        f"<h3 style='margin:0; font-size:18px; font-weight:700; color:#1c1d1f; line-height:1.3;'>{html.escape(title)}</h3></div>"
    )
    col = pn.Column(
        pn.pane.HTML(heading, margin=0, sizing_mode="stretch_width"),
        pn.pane.HTML(
            body_html, margin=0, sizing_mode="stretch_width", css_classes=["kabal-delete-body"],
            styles={"font-size": "14px", "color": "#1c1d1f"},
        ),
        pn.pane.HTML(warning, margin=0, sizing_mode="stretch_width"),
        confirm,
        pn.Row(
            pn.layout.HSpacer(), cancel_btn, delete_btn, sizing_mode="stretch_width", margin=(20, 0, 0, 0), styles={"gap": "8px"}
        ),
        CompactModal(width=0, height=0, margin=0),  # last: the title stays the first element
        sizing_mode="stretch_width",
        margin=0,
        css_classes=["kabal-delete-dialog"],
        styles={"padding": "24px", "box-sizing": "border-box"},
    )
    col.confirm_input = confirm  # type: ignore[attr-defined]
    col.delete_button = delete_btn  # type: ignore[attr-defined]
    col.cancel_button = cancel_btn  # type: ignore[attr-defined]
    return col
