"""The "1C = [ ] mA" field of the plot options (2026-11-19), next to the Current label format.

Typing a value stores it as the **experiment's** manual 1C (``catalog.set_typed_one_c``, in its rate settings), not as a setting of the
plot, so every plot of that experiment uses it. Precedence: typed 1C > composition dictionary (capacity × active mass) > missing. The
source is written next to the field (``typed here`` / ``dictionary: <composition>`` / ``missing``) and ↺ clears the typed value.
One experiment (Analyze, Experiment view): one row. Compare: a collapsible "1C per experiment" section, one row per experiment.
"""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.analysis.rate import format_current, one_c_source_text
from kabal.ui.section_card import section_card

logger = logging.getLogger(__name__)


def parse_one_c(text: str) -> tuple[float | None, bool]:
    """The value typed in the field in mA: (number or None for empty, ok). Zero, negative and non-numbers are not ok."""
    raw = (text or "").strip().replace(",", ".")
    if not raw:
        return None, True
    try:
        v = float(raw)
    except ValueError:
        return None, False
    return (v, True) if math.isfinite(v) and v > 0 else (None, False)


class OneCControls:
    """``host.one_c_entries()`` lists the experiments (``cycling_render.OneCEntry``); ``host.catalog`` stores the typed value;
    ``on_changed()`` redraws the plots after a change."""

    def __init__(self, host: Any, on_changed: Callable[[], None]) -> None:
        self.host = host
        self._on_changed = on_changed
        self._syncing = False
        self._signature: tuple[Any, ...] | None = None
        self.rows: dict[str, dict[str, Any]] = {}  #: ``{experiment id: {"input", "reset", "source"}}``
        self.single = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=["kabal-one-c-single"])
        self.body = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=["kabal-one-c-body"])
        self.note = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-one-c-note"])
        self.card = section_card("1C per experiment", self.body, css="kabal-sec-one-c", summary=self._summary)
        self.box = pn.Column(self.single, self.card, self.note, margin=0, sizing_mode="stretch_width", css_classes=["kabal-one-c"])
        self.refresh()

    # ------------------------------------------------------------------------------------------------------ state

    def _entries(self) -> list[Any]:
        fn = getattr(self.host, "one_c_entries", None)
        return list(fn()) if callable(fn) else []

    def _summary(self) -> str:
        entries = self._entries()
        known = sum(1 for e in entries if e.one_c.known)
        return f"{known} of {len(entries)} known"

    @staticmethod
    def _typed_text(entry: Any) -> str:
        return f"{entry.typed_mA:.6g}" if entry.typed_mA else ""

    @staticmethod
    def _placeholder(entry: Any) -> str:
        one_c = entry.one_c
        if one_c.known and one_c.capacity_Ah:
            return f"{one_c.capacity_Ah * 1000.0:.4g}"
        return "mA"

    @staticmethod
    def _source_html(entry: Any) -> str:
        text = one_c_source_text(entry.one_c, entry.composition)
        colour = "#b45309" if text == "missing" else "#64748b"
        value = f"1C = {format_current(entry.one_c.capacity_Ah)} · " if entry.one_c.known and entry.one_c.capacity_Ah else ""
        return f"<div style='font-size:12px; color:{colour};'>{html.escape(value + text)}</div>"

    def refresh(self) -> None:
        """Follow the experiments shown: rows are rebuilt only when they change, so typing is never interrupted."""
        entries = self._entries()
        multi = len(entries) > 1
        self.card.visible = multi
        self.single.visible = len(entries) == 1
        self.box.visible = bool(entries)
        signature = tuple((e.experiment_id, e.name) for e in entries)
        self._syncing = True
        try:
            if signature != self._signature:
                self._signature = signature
                self._rebuild(entries, multi)
            for e in entries:
                row = self.rows.get(e.experiment_id)
                if row is None:
                    continue
                typed = self._typed_text(e)
                if row["input"].value != typed:
                    row["input"].value = typed
                row["input"].placeholder = self._placeholder(e)
                row["reset"].disabled = not typed
                row["source"].object = self._source_html(e)
        finally:
            self._syncing = False

    def _rebuild(self, entries: list[Any], multi: bool) -> None:
        self.rows = {}
        children: list[Any] = []
        for e in entries:
            inp = pn.widgets.TextInput(
                value=self._typed_text(e), placeholder=self._placeholder(e), width=84, margin=(0, 4, 0, 4), css_classes=["kabal-one-c-input"],
            )  # fmt: skip
            inp.description = "The 1C current of this experiment in mA (= its capacity in mAh for one hour). Empty = from the dictionary."
            reset = pn.widgets.Button(name="↺", width=34, margin=(0, 0, 0, 0), css_classes=["kabal-one-c-reset"])
            reset.description = "Clear the typed 1C (back to the composition dictionary)"
            source = pn.pane.HTML("", margin=(0, 0, 4, 0), sizing_mode="stretch_width")
            self.rows[e.experiment_id] = {"input": inp, "reset": reset, "source": source}
            inp.param.watch(lambda ev, k=e.experiment_id: self._typed(k, ev.new), "value")
            reset.on_click(lambda _ev, k=e.experiment_id: self._clear(k))
            label = pn.pane.HTML("<span style='font-size:13px; color:#1c1d1f;'>1C =</span>", margin=(6, 0, 0, 0))
            unit = pn.pane.HTML("<span style='font-size:13px; color:#1c1d1f;'>mA</span>", margin=(6, 4, 0, 0))
            line = pn.Row(label, inp, unit, reset, margin=0)
            if multi:
                title = pn.pane.HTML(
                    f"<div style='font-size:13px; font-weight:600; color:#1f3a5f;'>{html.escape(e.name)}</div>", margin=(4, 0, 0, 0),
                )  # fmt: skip
                children += [title, line, source]
            else:
                children += [line, source]
        self.body.objects = children if multi else []
        self.single.objects = children if not multi else []

    # ------------------------------------------------------------------------------------------------------ actions

    def _store(self, experiment_id: str, value: float | None) -> None:
        catalog = getattr(self.host, "catalog", None)
        if catalog is None:
            return
        try:
            catalog.set_typed_one_c(experiment_id, value)
        except Exception:
            logger.exception("Could not store the 1C of %s", experiment_id)
            self.note.object = "<div style='font-size:12px; color:#b91c1c;'>The 1C could not be stored (see the log).</div>"
            return
        logger.info("Typed 1C of %s: %s", experiment_id, f"{value:g} mA" if value else "cleared")
        self.refresh()
        self._on_changed()

    def _typed(self, experiment_id: str, text: str) -> None:
        if self._syncing:
            return
        value, ok = parse_one_c(text)
        if not ok:
            self.note.object = (
                f"<div style='font-size:12px; color:#b91c1c;'>'{html.escape(str(text))}' is not a positive number of mA.</div>"
            )
            return
        self.note.object = ""
        self._store(experiment_id, value)

    def _clear(self, experiment_id: str) -> None:
        self.note.object = ""
        self._store(experiment_id, None)
