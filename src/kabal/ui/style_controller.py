"""The active look of the app's plots, tied to the open project (Phase 8d, F2).

Owns the project's default template (read from the store), the session's *working changes* made in the Style panel (a palette choice and
a base-font step; they are kept until the project closes or "Save as new template" turns them into a template) and the colour settings,
and pushes the result to :mod:`kabal.ui.app_style`. Listeners (the Style panels) are told when anything changed.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import replace

from kabal.core import curve_colors as cc
from kabal.core import figure_template as ft
from kabal.core.figure_template import FigureTemplate, TemplateError
from kabal.storage.catalog import CatalogManager
from kabal.storage.figure_templates import FigureTemplateStore
from kabal.ui import app_style
from kabal.ui.app_style import FONT_DELTA_MAX, FONT_DELTA_MIN, FONT_STEP, AppStyle

logger = logging.getLogger(__name__)

CONSISTENT_COLORS_KEY = "figure_consistent_colors"
#: ``{experiment id: palette index}`` as JSON (app_meta): an experiment keeps one colour in every plot; no schema change is needed
EXPERIMENT_COLORS_KEY = "figure_experiment_colors"


class StyleController:
    """One per app. All the state of the Style panel lives here, so Experiment, Compare and Dashboard show the same one."""

    def __init__(self) -> None:
        self.catalog: CatalogManager | None = None
        self.store: FigureTemplateStore | None = None
        self.template: FigureTemplate = ft.SCREEN_BASELINE  # the project default
        #: a template picked in the Style panel to try on the plots (a working change; "Set as project default" stores it); None = the default
        self.preview: FigureTemplate | None = None
        self.palette_name: str | None = None  # a named categorical palette chosen in the panel (None = the template's own)
        self.font_delta_pt: float = 0.0
        self.consistent_colors: bool = False
        self.experiment_colors: dict[str, int] = {}
        self._listeners: list[Callable[[], None]] = []

    # ------------------------------------------------------------------------------------------------------ wiring

    def add_listener(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _notify(self) -> None:
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:
                logger.exception("A Style panel could not be updated")

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Attach the project (None = no project: the plots go back to today's look)."""
        self.catalog = catalog
        self.store = FigureTemplateStore(catalog) if catalog else None
        self.preview = None
        self.palette_name = None
        self.font_delta_pt = 0.0
        app_style.clear_view_curve_colors()  # the session's manual colours belonged to the other project's plots
        self.reload()

    def reload(self) -> None:
        """Re-read the project default and the colour settings, and restyle the plots."""
        self.template = self.store.default_template() if self.store is not None else ft.SCREEN_BASELINE
        if self.preview is not None:  # the previewed template may have been edited or deleted meanwhile (Figures view)
            fresh = self.store.get(self.preview.id) if self.store is not None else None
            self.preview = fresh if fresh is not None and fresh.id != self.template.id else None
        self.consistent_colors = self._read_flag()
        self.experiment_colors = self._read_experiment_colors() if self.consistent_colors else {}
        self.apply()

    def _read_flag(self) -> bool:
        if self.catalog is None:
            return False
        return (self.catalog.get_meta(CONSISTENT_COLORS_KEY) or "") == "1"

    def _read_experiment_colors(self) -> dict[str, int]:
        if self.catalog is None:
            return {}
        try:
            raw = json.loads(self.catalog.get_meta(EXPERIMENT_COLORS_KEY) or "{}")
        except ValueError:
            logger.warning("The stored experiment colours could not be read; they are assigned again")
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): int(v) for k, v in raw.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}

    def _ensure_experiment_colors(self) -> None:
        """With consistent colours on, give every experiment of the project a palette index (in project order) and store the new ones."""
        if self.catalog is None or not self.consistent_colors:
            return
        ids = [str(e["experiment_id"]) for e in self.catalog.list_experiments()]
        size = len(self.working_template.palette.categorical)
        new = cc.assign_missing(ids, self.experiment_colors, size)
        if new:
            self.experiment_colors.update(new)
            self.catalog.set_meta(EXPERIMENT_COLORS_KEY, json.dumps(self.experiment_colors, sort_keys=True))

    def set_consistent_colors(self, on: bool) -> None:
        """Turn "the same colour for an experiment in every plot" on or off (stored in the project)."""
        if self.catalog is None:
            return
        self.catalog.set_meta(CONSISTENT_COLORS_KEY, "1" if on else "0")
        self.consistent_colors = bool(on)
        if on and not self.experiment_colors:
            self.experiment_colors = self._read_experiment_colors()
        self.apply()

    # ------------------------------------------------------------------------------------------------------ the working template

    @property
    def base_template(self) -> FigureTemplate:
        """The template the plots are drawn with before the palette / font changes: the one being previewed, else the project default."""
        return self.preview or self.template

    @property
    def working_template(self) -> FigureTemplate:
        """The base template with the panel's palette choice applied (the font step is kept apart, see :attr:`font_delta_pt`)."""
        tpl = self.base_template
        if self.palette_name and self.palette_name in ft.NAMED_PALETTES:
            tpl = replace(tpl, palette=replace(tpl.palette, categorical=ft.NAMED_PALETTES[self.palette_name]))
        return tpl

    @property
    def is_modified(self) -> bool:
        """True when the panel's changes differ from the project default (the panel then offers "Save as new template")."""
        return self.working_template != self.template or abs(self.font_delta_pt) > 1e-9

    @property
    def is_previewing(self) -> bool:
        """True while the panel shows another template than the project default (it then offers "Set as project default")."""
        return self.preview is not None and self.preview.id != self.template.id

    def style(self) -> AppStyle:
        return AppStyle(
            template=self.working_template, font_delta_pt=self.font_delta_pt,
            consistent_colors=self.consistent_colors, experiment_colors=dict(self.experiment_colors),
        )  # fmt: skip

    def apply(self) -> None:
        self._ensure_experiment_colors()
        app_style.set_active_style(self.style())
        self._notify()

    # ------------------------------------------------------------------------------------------------------ the panel's actions

    def template_choices(self) -> dict[str, str]:
        """``{label: id}`` of the templates the picker offers (built-ins first, the project default marked with a star)."""
        if self.store is None:
            return {ft.SCREEN_BASELINE.name: ft.SCREEN_BASELINE.id}
        default_id = self.store.default_id()
        out: dict[str, str] = {}
        for t in self.store.all_templates():
            out[("★ " if t.id == default_id else "") + t.name] = t.id
        return out

    def preview_template(self, template_id: str) -> None:
        """Draw the plots with a template for now (nothing is stored; the palette / font changes are kept)."""
        if self.store is None:
            return
        tpl = self.store.get(template_id)
        self.preview = None if tpl is None or tpl.id == self.template.id else tpl
        self.apply()

    def set_preview_as_default(self) -> None:
        """Store the template being previewed as the project default."""
        if self.store is None or self.preview is None:
            return
        self.select_template(self.preview.id)

    def select_template(self, template_id: str) -> None:
        """Make a template the project default (stored) and drop the panel's working changes."""
        if self.store is None:
            return
        self.store.set_default(template_id)
        self.preview = None
        self.palette_name = None
        self.font_delta_pt = 0.0
        self.reload()

    def set_palette(self, name: str | None) -> None:
        self.palette_name = name if name in ft.NAMED_PALETTES else None
        self.apply()

    def step_font(self, direction: int) -> None:
        self.font_delta_pt = min(FONT_DELTA_MAX, max(FONT_DELTA_MIN, round(self.font_delta_pt + direction * FONT_STEP, 3)))
        self.apply()

    def reset_working_changes(self) -> None:
        self.preview = None
        self.palette_name = None
        self.font_delta_pt = 0.0
        self.apply()

    def save_as_new(self, name: str) -> FigureTemplate:
        """Store the panel's working look as a new project template and make it the default."""
        if self.store is None:
            raise TemplateError("Open a project first.")
        base = self.working_template
        sizes = self.style().sizes
        tpl = self.store.create(name.strip() or "My style", base=base)
        tpl = self.store.save(replace(tpl, sizes=sizes))
        self.store.set_default(tpl.id)
        self.preview = None
        self.palette_name = None
        self.font_delta_pt = 0.0
        self.reload()
        return tpl
