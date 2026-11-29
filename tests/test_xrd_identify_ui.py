"""XRD Part 4 (2026-11-19): "Identify peaks" in Compare (cascade and vs state of charge) and in the workspace's Phases tab: the symbols on
the figure, the ranked list, the table and its CSV, and the settings in the PlotSpec. The synthetic scans carry the three strongest Si
lines (28.44°, 47.30°, 56.12° at Cu Kα1)."""

from __future__ import annotations

import panel as pn

from kabal.core import plotspec as ps
from kabal.storage.xrd import XrdStore
from kabal.storage.xrd_service import XrdService
from kabal.ui.app import KabalApp
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)

SI = b"d,I\n3.1356,100\n1.9201,55\n1.6375,30\n"
OTHER = b"d,I\n4.05,100\n2.61,60\n1.71,40\n"


def _refs(app_: KabalApp) -> tuple[str, str]:
    svc = XrdService(app_.catalog)
    svc.add_reference_file("Si.csv", SI)
    svc.add_reference_file("Other.csv", OTHER)
    ids = {r.name: r.ref_id for r in XrdStore(app_.catalog).list_references()}
    return ids["Si"], ids["Other"]


def _identified(fig) -> set[str]:
    return {t.meta["kabal_identify"] for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta}


def test_identify_in_the_compare_cascade_draws_symbols_ranks_and_exports(app: KabalApp) -> None:  # noqa: F811
    si, other = _refs(app)
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    x.reload_references()
    cv._one_plot_selector.value = "XRD cascade"
    x.refs.value = [si, other]
    # round 1128: the block under the plot (Phases card with the Identify switch, peaks, Settings ⚙ closed)
    assert x.below.visible and x.identify.panel in x.below.objects and not x.identify.settings_box.visible
    assert _identified(cv._one_plot_pane.object) == set()  # off by default
    x.identify.enabled.value = True
    fig = cv._one_plot_pane.object
    assert "Si" in _identified(fig) and "Other" not in _identified(fig)
    ranked = x.identify.phases_text()  # round 1128: the Phases card rows, in rank order
    assert "Si" in ranked and "Other" in ranked and ranked.index("Si") < ranked.index("Other")  # ranked by score
    assert "Present" in ranked and "Not found" in ranked
    assert "hint, not proof" in x.identify.caveat.object
    assert "28.4" in x.identify.table.object and not x.identify.download.disabled
    csv = x.identify._csv().getvalue()
    assert "two_theta_obs,two_theta_ref,delta,hkl,phase,score" in csv and ",Si," in csv and "hint, not proof" in csv
    # "Known present" offers the checked references; the settings travel in the PlotSpec
    assert set(x.identify.known.options.values()) == {si, other}
    x.identify.known.value = [si]
    spec = x.to_spec(with_provenance=False)
    ident = spec.analysis["identify"]
    assert ident["enabled"] is True and ident["known"] == [si] and ident["tolerance_deg"] == 0.15
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.identify.enabled.value = False
    x.apply_spec(parsed.spec)
    assert x.identify.enabled.value and x.identify.known.value == [si]


def test_identify_in_vs_state_of_charge_and_not_offered_elsewhere(app: KabalApp) -> None:  # noqa: F811
    si, _other = _refs(app)
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    x.reload_references()
    cv._one_plot_selector.value = "XRD vs state of charge"
    x.refs.value = [si]
    x.identify.enabled.value = True
    assert "Si" in _identified(cv._one_plot_pane.object)
    # round 1128 (replaces 2026-11-20's side-panel section): everything of Identify peaks is full width under the plot, nothing in
    # the side panel; the Phases card (it holds the Identify switch) stays when Identify is off, the semi-quantification does not
    assert x.below.visible and x.below in cv._plots_region.objects
    side = list(x.box.select(pn.pane.HTML))
    assert x.identify.ranked not in side and x.identify.ranked in list(x.below.select(pn.pane.HTML))
    assert x.identify.enabled not in list(x.box.select(pn.widgets.Checkbox))
    assert "Si" in x.identify.ranked.object and "kabal-xrd-id-table" in x.identify.ranked.object
    x.identify.enabled.value = False
    assert x.below.visible and not x.sq.card.visible and not x.identify.peaks_card.visible
    x.identify.enabled.value = True
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert not x.below.visible


def test_identify_in_the_workspace_phases_tab(app: KabalApp) -> None:  # noqa: F811
    si, other = _refs(app)
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sec.scan_select.value = XrdStore(app.catalog).list_scans(experiment_id="EXP-0001")[0].scan_id
    sec.open_workspace()
    tab = sec.scan_view
    tab.tabs.active = tab.TABS.index("Phases")
    tab._load_references()
    tab.ph_refs.value = [si, other]
    tab.identify.enabled.value = True
    fig = tab.phases_plot.object
    assert "Si" in _identified(fig)
    legend = [t.name for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta and t.showlegend]
    assert "Si" in legend  # one legend entry per phase symbol
    assert "Si" in tab.identify.ranked.object and "Present" in tab.identify.phases_text()
    spec = tab._star_spec(True)
    assert spec.analysis["identify"]["enabled"] is True
    # the ☆ panel draws the same symbols from its spec
    from kabal.ui import xrd_render as xr
    from kabal.ui.panel_render import RenderResult

    result = RenderResult(spec.kind)
    xr.render_xrd_spec(spec, app.catalog, result)
    assert "Si" in _identified(result.figure)
