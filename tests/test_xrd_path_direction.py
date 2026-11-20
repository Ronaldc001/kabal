"""2026-11-20 (item 6): the reaction path's direction: Pristine → Discharge → Charge | Pristine → Charge → Discharge | Auto (from the
first half-cycle of the linked cycling experiment; otherwise discharge first, shown amber). Stored in the PlotSpec; applies to vs state
of charge, cascade, heatmap and phase evolution."""

from __future__ import annotations

import pandas as pd

from kabal.core import plotspec as ps
from kabal.core.analysis.profiles import first_half_cycle_direction
from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.core.xrd.path import path_labels, path_order, resolve_direction
from kabal.core.xrd.processing import ProcessingParams
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)
from tests.test_xrd_path import series  # noqa: F401  (fixture)

STATES = ["pristine", "discharged", "discharged", "charged", "charged"]
POTS = [1.65, 0.50, -0.40, 0.50, 2.10]


def test_charge_first_orders_charge_up_then_discharge_down() -> None:
    d = path_order(STATES, [1] * 5, POTS, "discharge_first")
    assert path_labels([STATES[i] for i in d], [1] * 5, [POTS[i] for i in d]) == ["P 1.65", "D 0.50", "D −0.40", "C 0.50", "C 2.10"]
    c = path_order(STATES, [1] * 5, POTS, "charge_first")
    assert path_labels([STATES[i] for i in c], [1] * 5, [POTS[i] for i in c]) == ["P 1.65", "C 0.50", "C 2.10", "D 0.50", "D −0.40"]
    two = path_order(["charged", "discharged", "charged", "discharged"], [2, 2, 1, 1], [1.8, 0.2, 1.6, 0.1], "charge_first")
    assert two == [2, 3, 0, 1]  # per cycle: C1, D1, C2, D2


def test_auto_resolves_from_the_first_half_cycles_and_falls_back_amber() -> None:
    assert resolve_direction("charge_first", []) == ("charge_first", False, "")
    way, fallback, note = resolve_direction("auto", ["charge", None])
    assert (way, fallback) == ("charge_first", False) and "charge first" in note
    assert resolve_direction("auto", ["discharge"])[:2] == ("discharge_first", False)
    way, fallback, note = resolve_direction("auto", [])
    assert (way, fallback) == ("discharge_first", True) and "no linked cycling data" in note
    assert resolve_direction("auto", ["charge", "discharge"])[1] is True  # they disagree: amber fallback


def _cycling(first: str) -> pd.DataFrame:
    """Rest (half-cycle 0), then a first half-cycle in the direction ``first`` (sign of the current), then the other one."""
    sign = 1.0 if first == "charge" else -1.0
    rows = []
    t = 0.0
    for hc, cur in ((0, 0.0), (1, sign * 1e-3), (2, -sign * 1e-3)):
        for k in range(5):
            t += 1.0
            rows.append({TIME_COL: t, VOLTAGE_COL: 1.0 + 0.01 * k, CURRENT_COL: cur, CAPACITY_COL: 1e-5 * k, CYCLE_COL: 1, HALF_CYCLE_COL: hc})
    return pd.DataFrame(rows)


def test_first_half_cycle_direction_skips_the_rest() -> None:
    assert first_half_cycle_direction(_cycling("charge")) == "charge"
    assert first_half_cycle_direction(_cycling("discharge")) == "discharge"
    assert first_half_cycle_direction(None) is None and first_half_cycle_direction(pd.DataFrame({"x": [1]})) is None


def test_the_figures_follow_the_direction_and_auto_reads_the_linked_experiment(series) -> None:  # noqa: F811
    svc, ids = series  # charged 2.0, discharged -0.40, pristine, charged 1.6, discharged -0.13; no experiment yet
    prm = ProcessingParams()

    def first_labels(out) -> list[str]:  # 2026-11-20: the path reads from the top down; the annotations are drawn bottom first
        return [a.text.split(" · ")[0] for a in out.figure.layout.annotations if a.name == "kabal-cascade-label"][::-1]

    assert first_labels(xr.figure_cascade(svc, ids, prm, order="path", direction="discharge_first"))[:3] == ["P", "D −0.13", "D −0.40"]
    assert first_labels(xr.figure_cascade(svc, ids, prm, order="path", direction="charge_first"))[:3] == ["P", "C 1.60", "C 2.00"]
    auto = xr.figure_cascade(svc, ids, prm, order="path", direction="auto")
    assert first_labels(auto)[1] == "D −0.13" and any("no linked cycling data" in n for n in auto.notes)
    # link the scans to an experiment whose cycling starts with a charge: Auto goes charge first
    cat = svc.catalog
    cat.create_experiment(experiment_id="EXP-0009", batch="B01", cell_id="C1")
    ds = cat.create_dataset(DatasetMetadata(source_filename="c.mpt", technique="cycling"))
    cat.store_timeseries(ds, _cycling("charge"))
    cat.update_experiment("EXP-0009", merged_dataset_id=ds)
    for sid in ids:
        svc.store.update_scan(sid, experiment_id="EXP-0009")
    auto = xr.figure_cascade(svc, ids, prm, order="path", direction="auto")
    assert first_labels(auto)[1].startswith("C") and any("charge first" in n for n in auto.notes)
    heat = xr.figure_heatmap(svc, ids, prm, norm={"normalise": "max"}, order="path", direction="charge_first")
    assert [t.split(" · ")[0] for t in heat.figure.layout.yaxis.ticktext][::-1][:2] == ["P", "C 1.60"]  # top row first
    soc = xr.figure_soc(svc, ids, prm, order="path", direction="charge_first")
    ticks = next(a.ticktext for a in soc.figure.select_yaxes() if a.ticktext)
    assert [t.split("<")[0] for t in ticks][::-1][:2] == ["P", "C 1.60"]
    from tests.test_xrd_evolution import _ref

    ref = _ref(svc, "Phase A", 28.44)
    evol = xr.figure_phase_evolution(svc, ids, prm, [ref], 1.0, "max", x_mode="path", direction="charge_first")
    assert list(evol.figure.layout.xaxis.ticktext)[:3] == ["P", "C 1.60", "C 2.00"]


def test_the_compare_control_shows_on_the_path_and_travels_in_the_plotspec(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD cascade"
    assert x.scan_order.value == "path" and x.y_labels.value == "potential"  # 2026-11-20: the defaults of a new comparison
    x.scan_order.value = "potential"
    assert not x.path_dir.visible  # only with the reaction path
    assert x.y_labels.visible  # the cascade takes the y labels in any order
    cv._one_plot_selector.value = "XRD heatmap"
    assert not x.y_labels.visible  # the heatmap by potential has a potential axis
    cv._one_plot_selector.value = "XRD cascade"
    x.scan_order.value = "path"
    assert x.path_dir.visible and x.path_dir.value == "auto"
    # EXP-0001's cycling starts with a charge (this fixture): Auto says so, not amber
    assert "Auto: charge first" in x.path_dir_note.object and "#fef3c7" not in x.path_dir_note.object
    x.path_dir.value = "charge_first"
    x.y_labels.value = "name"
    spec = x.to_spec(with_provenance=False)
    assert spec.display["path_direction"] == "charge_first" and spec.display["y_labels"] == "name"
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.path_dir.value = "auto"
    x.y_labels.value = "potential"
    x.apply_spec(parsed.spec)
    assert x.path_dir.value == "charge_first" and x.y_labels.value == "name"
    old = ps.to_dict(spec)
    del old["display"]["y_labels"]  # a panel saved before 2026-11-20 keeps its look: the relative-intensity axis
    x.apply_spec(ps.parse(old).spec)
    assert x.y_labels.value == "intensity"
    cv._one_plot_selector.value = "XRD phase evolution"
    x.evol_x.value = "path"
    x._sync_boxes()
    assert x.path_dir.visible
    assert x.to_spec(with_provenance=False).display["path_direction"] == "charge_first"
