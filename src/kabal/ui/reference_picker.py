"""The reference-electrode control: a dropdown of known references with an "Other…" entry that asks for a name and an offset.

Used by the metadata editor and by the Library action bar. The value is the reference's name (``""`` = state none / inherit).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import panel as pn

from kabal.core import reference_electrode as rel
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

_NONE = "__none__"
_OTHER = "__other__"


class ReferencePicker:
    """Dropdown: ``<none / inherit text>``, Li-In (+0.62 V vs Li+/Li), Li+/Li, the project's own references, Other… (name + offset)."""

    def __init__(
        self,
        catalog: CatalogManager | None,
        none_label: str = "Not stated",
        on_change: Callable[[str], None] | None = None,
        css: str = "kabal-ref-picker",
        name: str = "",
    ) -> None:
        self.catalog = catalog
        self._none_label = none_label
        self._on_change = on_change
        self._silent = False
        self.select = pn.widgets.Select(name=name, sizing_mode="stretch_width", css_classes=[css])
        self.other_name = pn.widgets.TextInput(placeholder="Name, e.g. Ag/AgCl", sizing_mode="stretch_width", margin=(0, 4, 0, 0))
        self.other_offset = pn.widgets.NumberInput(
            placeholder="Offset V vs Li+/Li", value=None, step=0.01, width=150, margin=(0, 4, 0, 0)
        )
        self.other_apply = pn.widgets.Button(name="Use", button_type="primary", width=56, margin=0)
        self.other_row = pn.Row(
            self.other_name, self.other_offset, self.other_apply, visible=False, sizing_mode="stretch_width", margin=(4, 0, 0, 0),
            css_classes=[f"{css}-other"],
        )  # fmt: skip
        self.panel = pn.Column(self.select, self.other_row, sizing_mode="stretch_width", margin=0)
        self.select.param.watch(self._on_select, "value")
        self.other_apply.on_click(self._on_other)
        self.reload()

    # -------------------------------------------------------------------------------------------------------- options

    def _options(self) -> dict[str, str]:
        opts = {self._none_label: _NONE}
        names = [rel.canonical("Li-In"), rel.LI_SCALE]
        if self.catalog is not None:
            names += [n for n in self.catalog.reference_offsets() if n not in names]
        for n in names:
            opts[rel.choice_label(n)] = n
        opts["Other…"] = _OTHER
        return opts

    def reload(self) -> None:
        """Rebuild the options (a reference was defined) and keep the current value."""
        keep = self.value
        self._silent = True
        try:
            self.select.options = self._options()
            self.set(keep)
        finally:
            self._silent = False

    # ----------------------------------------------------------------------------------------------------------- value

    @property
    def value(self) -> str:
        """The reference name chosen (``""`` for the none / inherit entry or while Other… is still being filled in)."""
        v = self.select.value
        return "" if v in (None, _NONE, _OTHER) else str(v)

    @property
    def incomplete(self) -> bool:
        """"Other…" is chosen but its name / offset have not been confirmed with Use."""
        return self.select.value == _OTHER

    def set(self, name: str | None) -> None:
        """Show ``name`` (a reference Kabal does not list yet is added to the dropdown), without calling ``on_change``."""
        ref = rel.canonical(name)
        self._silent = True
        try:
            if ref and ref not in self.select.options.values() and ref not in (_NONE, _OTHER):
                self.select.options = {**self.select.options, rel.choice_label(ref): ref}
            self.select.value = ref or _NONE
            self.other_row.visible = False
        finally:
            self._silent = False

    # -------------------------------------------------------------------------------------------------------- events

    def _emit(self, ref: str) -> None:
        if self._on_change is not None:
            self._on_change(ref)

    def _on_select(self, event: object) -> None:
        if self._silent:
            return
        v = self.select.value
        if v == _OTHER:
            self.other_row.visible = True
            return
        self.other_row.visible = False
        self._emit("" if v == _NONE else str(v))

    def _on_other(self, _event: object) -> None:
        ref = rel.canonical(self.other_name.value)
        if not ref:
            self.other_name.placeholder = "Type a name first"
            return
        offset = self.other_offset.value
        if self.catalog is not None and offset is not None and rel.offset_vs_li(ref) is None:
            try:
                self.catalog.set_reference_offset(ref, float(offset))
            except Exception:
                logger.exception("Could not store the offset of reference %s", ref)
                raise
        self.reload()
        self.set(ref)
        self.other_name.value = ""
        self.other_offset.value = None
        self._emit(ref)
