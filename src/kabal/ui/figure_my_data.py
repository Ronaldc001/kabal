""""Use my data" for the Figures view's preview (Phase 8d review round).

The preview has four slots (voltage profile, Nyquist, XRD pattern, rate capability). With "Use my data" each slot is filled from the open
project when it can be: the first ☆ dashboard panel of that kind, else (profile and Nyquist only) the first experiment that has the data,
drawn with the app's own builders (``panel_render``). A slot the project cannot fill keeps its synthetic sample and says so.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import plotly.graph_objects as go

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore

logger = logging.getLogger(__name__)

#: the preview slot (``figure_samples.SAMPLES`` key) -> the PlotSpec kinds that may fill it, in order of preference
SLOT_KINDS: dict[str, tuple[str, ...]] = {
    "profile": ("profile",),
    "nyquist": ("nyquist",),
    "xrd": ("xrd_pattern", "xrd_compare"),
    "rate": ("rate_summary",),
}


@dataclass
class MyFigure:
    """A figure of the project for one preview slot."""

    figure: go.Figure
    source: str  #: what it shows ("Dashboard 'Board' · Voltage profile", "EXP-0001 · Voltage profile")
    look: object = None  #: the panel's look (``app_style.PlotLook``), None for a default plot of an experiment


def _panel_figures(catalog: CatalogManager) -> dict[str, MyFigure]:
    from kabal.ui import panel_render
    from kabal.ui.spec_capture import look_of_spec

    out: dict[str, MyFigure] = {}
    store = DashboardStore(catalog)
    for dash in store.list_dashboards():
        for rec in store.list_panels(dash.dashboard_id):
            parsed = rec.load_spec()
            spec = parsed.spec
            if spec is None:
                continue
            for slot, kinds in SLOT_KINDS.items():
                if slot in out or spec.kind not in kinds:
                    continue
                try:
                    result = panel_render.render_spec(spec, catalog, is_dashboard=False)
                except Exception:
                    logger.exception("Use my data: panel %s could not be drawn", rec.panel_id)
                    continue
                if result.figure is not None:
                    title = rec.title or result.title or spec.kind
                    out[slot] = MyFigure(result.figure, f"Dashboard '{dash.name}' · {title}", look_of_spec(spec))
    return out


def _experiment_figures(catalog: CatalogManager, missing: list[str]) -> dict[str, MyFigure]:
    from kabal.ui import panel_render

    out: dict[str, MyFigure] = {}
    kinds = {"profile": "profile", "nyquist": "nyquist"}
    for exp in catalog.list_experiments():
        eid = str(exp["experiment_id"])
        for slot in [s for s in missing if s in kinds and s not in out]:
            spec = ps.default_spec(kinds[slot], [eid])
            if slot == "profile":
                spec = ps.PlotSpec(**{**spec.__dict__, "display": {**spec.display, "color_by": "cycle"}})
            try:
                result = panel_render.render_spec(spec, catalog, is_dashboard=False)
            except Exception:
                logger.exception("Use my data: the %s of %s could not be drawn", slot, eid)
                continue
            if result.figure is not None and len(result.figure.data):
                out[slot] = MyFigure(result.figure, f"{eid} · {panel_render.KIND_LABELS.get(spec.kind, spec.kind)}")
        if all(s in out for s in missing if s in kinds):
            break
    return out


def my_figures(catalog: CatalogManager | None) -> dict[str, MyFigure]:
    """``{slot: MyFigure}`` for the slots the project can fill (empty without a project)."""
    if catalog is None:
        return {}
    found = _panel_figures(catalog)
    missing = [s for s in SLOT_KINDS if s not in found]
    if missing:
        found.update(_experiment_figures(catalog, missing))
    return found
