"""2026-11-21 (second round): XPS Compare "Chemical states" on synthetic files with known answers.

* x order: Potential (Reverse axis), Reaction path (Pristine → Discharge → Charge or Pristine → Charge → Discharge), Acquisition order;
  labels "P 1.65 V" / "D 0.50 V" / "C 2.10 V"; a sample without a state last and amber;
* y quantity: % of region, or relative to a component (ratio ±1σ from the area covariance) or to another line's area;
* never silent: "N of M samples", each skipped sample with why, the amber warning for unnamed components;
* the PlotSpec keeps the settings; a ☆ snapshot keeps the relative values.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import kabal.core.plotspec as ps
from kabal.core import plot_text as ptx
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.fit import Component, FitModel
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.quant import state_ratios
from kabal.storage.xps import XpsStore
from kabal.ui import xps_compare_render as xr
from kabal.ui.app import KabalApp
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian


def test_state_ratios_known_answer() -> None:
    a = Component("a", "S 2p #1", 160.0, 1.0, area=600.0)
    b = Component("b", "S 2p #2", 162.0, 1.0, area=300.0)
    a.state, b.state = "Li2S", "PS4"
    cov = [[100.0, 0.0], [0.0, 25.0]]  # σ(A) = 10, σ(B) = 5, independent
    r = {x.state: x for x in state_ratios([a, b], "PS4", cov)}
    assert r["PS4"].value == 1.0 and r["PS4"].sigma == 0.0
    assert r["Li2S"].value == pytest.approx(2.0)
    # σ(A/B)² = (σA/B)² + (A σB / B²)² = (10/300)² + (600·5/300²)²
    assert r["Li2S"].sigma == pytest.approx(math.hypot(10 / 300, 600 * 5 / 300**2))
    by_area = {x.state: x for x in state_ratios([a, b], 1800.0, cov)}  # another line's area: no uncertainty on it
    assert by_area["Li2S"].value == pytest.approx(1 / 3) and by_area["Li2S"].sigma == pytest.approx(10 / 1800)
    assert state_ratios([a, b], "missing", cov) == [] and state_ratios([a, b], 0.0, cov) == []


# ---------------------------------------------------------------------------------------------------------------- samples


def _sample(store: XpsStore, name: str, state: str | None, pot: float | None, s2p: bool = True, date: str = "2026 11 9") -> str:
    be_c, be_s = axis(296.0, -0.1, 201), axis(175.0, -0.1, 201)
    regions = [Region("C1s", 6, 296.0, -0.1, 1000 + gaussian(be_c, 282.3, 1.2, 2e4))]
    if s2p:
        # two S 2p doublets (2p3/2 + 2p1/2 at +1.18 eV, 2:1), the second with half the area of the first: Li2S : PS4 = 2 : 1
        s = gaussian(be_s, 160.5, 0.6, 6000) + gaussian(be_s, 161.68, 0.6, 3000) + gaussian(be_s, 162.8, 0.6, 3000) + gaussian(be_s, 163.98, 0.6, 1500)
        regions.append(Region("S2p", 16, 175.0, -0.1, 500 + s))
    data = build_phi(regions, position_name=name, file_date=date)
    return store.add_acquisition(parse_phi_bytes(data, f"{name}.spe"), data, batch="B21", state=state, potential_V=pot).acq_id


def _fit(store: XpsStore, aid: str, a: float = 6000.0, b: float = 3000.0, names: tuple[str | None, str | None] = ("Li2S", "PS4")) -> None:
    key = next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")
    d = store.region_doublet(aid, key)
    comps = [Component("a", "S 2p #1", 160.5, 1.4, area=a).apply_doublet(d), Component("b", "S 2p #2", 162.8, 1.4, area=b).apply_doublet(d)]
    comps[0].state, comps[1].state = names
    store.set_fit_model(aid, key, FitModel(comps))
    store.run_fit(aid, key)


@pytest.fixture()
def series(app: KabalApp) -> tuple[XpsStore, dict[str, str]]:  # noqa: F811
    store = XpsStore(app.catalog)
    ids = {
        "cha": _sample(store, "B21_21V_Ch_01", "charged", 2.10),
        "dis": _sample(store, "B21_050V_Dch_01", "discharged", 0.50),
        "pri": _sample(store, "B21_prist_01", "pristine", 1.65),
        "dis2": _sample(store, "B21_100V_Dch_01", "discharged", 1.00),
        "nost": _sample(store, "B21_x_01", None, 1.20),
        "noS": _sample(store, "B21_noS_01", "charged", 2.50, s2p=False),
    }
    for aid in ids.values():
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    for k in ("cha", "dis", "pri", "dis2", "nost"):
        _fit(store, ids[k])
    return store, ids


def _ticks(fig) -> list[str]:
    return [ptx.plain(t) for t in fig.layout.xaxis.ticktext]


def test_reaction_path_order_both_directions_with_state_labels(series) -> None:
    store, ids = series
    a = {"samples": list(ids.values()), "line": "S 2p", "x_order": "path"}
    fig, notes = xr.figure_shares(store, a, {})
    # Pristine (its own potential) → Discharge (falling) → Charge (rising); no state last
    assert _ticks(fig) == ["P 1.65 V", "D 1.00 V", "D 0.50 V", "C 2.10 V", "? 1.20 V"]
    assert ptx.AMBER in fig.layout.xaxis.ticktext[-1] and ptx.AMBER not in fig.layout.xaxis.ticktext[0]
    assert fig.layout.xaxis.title.text == "Reaction path"
    assert fig.layout.title.text == "S 2p chemical states vs reaction path"  # the description (not drawn; it names the file)
    assert ptx.file_stem(fig.layout.title.text) == "S2p_chemical-states_vs-reaction-path"
    cf, _ = xr.figure_shares(store, {**a, "path_direction": "charge_first"}, {})
    assert _ticks(cf) == ["P 1.65 V", "C 2.10 V", "D 1.00 V", "D 0.50 V", "? 1.20 V"]
    assert notes[0] == "5 of 6 samples" and "Skipped B21_noS_01: no S 2p region" in notes


def test_potential_order_reverse_and_acquisition_order(series) -> None:
    store, ids = series
    a = {"samples": list(ids.values()), "line": "S 2p", "x_order": "potential"}
    up, _ = xr.figure_shares(store, a, {})
    assert _ticks(up) == ["D 0.50 V", "D 1.00 V", "? 1.20 V", "P 1.65 V", "C 2.10 V"]
    down, _ = xr.figure_shares(store, {**a, "reverse": True}, {})
    assert _ticks(down) == ["C 2.10 V", "P 1.65 V", "? 1.20 V", "D 1.00 V", "D 0.50 V"]
    acq, _ = xr.figure_shares(store, {**a, "x_order": "acquisition"}, {})
    assert acq.layout.xaxis.title.text == "Acquisition order" and len(acq.data[0].x) == 5


def test_relative_to_a_component_and_to_a_line(series) -> None:
    store, ids = series
    a = {"samples": [ids["cha"], ids["dis"]], "line": "S 2p", "x_order": "path", "y_mode": "relative", "y_ref": "state:PS4"}
    fig, _notes = xr.figure_shares(store, a, {})
    li = next(t for t in fig.data if t.name == "Li2S")
    ps4 = next(t for t in fig.data if t.name == "PS4")
    assert list(ps4.y) == [1.0, 1.0] and all(v == pytest.approx(2.0, rel=0.05) for v in li.y)  # fitted 6000 : 3000
    assert all(e > 0 for e in li.error_y.array) and fig.layout.yaxis.title.text == "Area ÷ area of PS4"
    opts = xr.reference_options(store, [ids["cha"], ids["dis"]], "S 2p")
    assert opts == {"Component: Li2S": "state:Li2S", "Component: PS4": "state:PS4", "Line: C 1s (area)": "line:C 1s"}
    by_line, notes = xr.figure_shares(store, {**a, "y_ref": "line:C 1s"}, {})
    area_c, _why = store.line_area(ids["cha"], "C 1s")
    shares, _ = store.region_shares(ids["cha"], next(r.key for r in store.sample_regions(ids["cha"]) if r.line == "S 2p"))
    li_area = next(s.area for s in shares if s.state == "Li2S")
    got = next(t for t in by_line.data if t.name == "Li2S").y[0]
    assert got == pytest.approx(li_area / area_c) and any("no RSF" in n for n in notes)
    assert by_line.layout.yaxis.title.text == "S 2p component area ÷ C 1s area"


def test_skipped_samples_are_named_with_why_and_unnamed_components_warn(series) -> None:
    store, ids = series
    unfitted = _sample(store, "B21_unfit_01", "discharged", 0.8)
    _fit(store, ids["dis"], names=(None, "PS4"))  # one component left unnamed
    _fig, notes = xr.figure_shares(store, {"samples": [*ids.values(), unfitted], "line": "S 2p", "x_order": "path"}, {})
    assert notes[0] == "5 of 7 samples"
    assert "Skipped B21_noS_01: no S 2p region" in notes
    assert "Skipped B21_unfit_01: not fitted in its primary analysis (step ③)" in notes
    assert xr.UNNAMED_WARNING in notes and "matched by number" in xr.UNNAMED_WARNING
    _named, notes2 = xr.figure_shares(store, {"samples": [unfitted, ids["cha"]], "line": "S 2p", "xps_analysis": "Three doublets"}, {})
    assert "Skipped B21_unfit_01: not fitted in its analysis “Three doublets” (step ③)" in notes2
    _rel, notes3 = xr.figure_shares(store, {"samples": [ids["cha"], ids["dis"]], "line": "S 2p", "y_mode": "relative", "y_ref": "state:Li2S"}, {})
    assert notes3[0] == "1 of 2 samples" and "Skipped B21_050V_Dch_01: no component named Li2S" in notes3


def test_settings_and_relative_snapshot_round_trip(series) -> None:
    store, ids = series
    a = {"samples": [ids["cha"], ids["dis"]], "line": "S 2p", "x_order": "potential", "reverse": True, "path_direction": "charge_first",
         "y_mode": "relative", "y_ref": "state:PS4"}  # fmt: skip
    snap = xr.capture_snapshot(store, "xps_shares", a)
    assert {n for n, _v, _s in snap[ids["cha"]]["values"]} == {"Li2S", "PS4"} and "shares" not in snap[ids["cha"]]
    spec = ps.PlotSpec(kind="xps_shares", experiments=tuple(ps.ExperimentRef(i, "") for i in a["samples"]), analysis={**a, "snapshot": snap})
    back = ps.parse(ps.to_json(spec))
    assert back.ok and {k: back.spec.analysis[k] for k in a} == a
    _fit(store, ids["cha"], a=9000.0)  # the fit changes after the ☆: the panel draws what was saved
    fig, _ = xr.figure_shares(store, back.spec.analysis, {}, back.spec.analysis["snapshot"])
    li = next(t for t in fig.data if t.name == "Li2S")
    assert li.y[0] == pytest.approx(2.0, rel=0.05)  # P order reversed: C 2.10 V first, saved ratio ≈ 2
    assert np.isfinite(li.y).all()


def test_lines_chart_with_every_order_and_y_quantity(series) -> None:
    """2026-11-21 (third round): Chart "Bars | Lines": lines + markers with ±1σ, the same values, order and labels as the bars, with every
    x order and y quantity; stored in the PlotSpec's display."""
    store, ids = series
    base = {"samples": list(ids.values()), "line": "S 2p"}
    for order in ("potential", "path", "acquisition"):
        for y in ({"y_mode": "share"}, {"y_mode": "relative", "y_ref": "state:PS4"}, {"y_mode": "relative", "y_ref": "line:C 1s"}):
            a = {**base, "x_order": order, **y}
            bars, _ = xr.figure_shares(store, a, {})
            lines, notes = xr.figure_shares(store, a, {"chart": "lines"})
            assert {t.type for t in bars.data} == {"bar"} and {t.type for t in lines.data} == {"scatter"}
            assert all(t.mode == "lines+markers" and t.error_y.visible for t in lines.data)
            for b, ln in zip(bars.data, lines.data, strict=True):
                assert b.name == ln.name and list(b.x) == list(ln.x)
                assert np.allclose(np.asarray(b.y, dtype=float), np.asarray(ln.y, dtype=float), equal_nan=True)
                assert np.allclose(np.asarray(b.error_y.array, dtype=float), np.asarray(ln.error_y.array, dtype=float))
            assert list(lines.layout.xaxis.ticktext) == list(bars.layout.xaxis.ticktext) and "5 of 6 samples" in notes[0]
    spec = ps.PlotSpec(kind="xps_shares", experiments=tuple(ps.ExperimentRef(i, "") for i in base["samples"]), analysis=base,
                       display={"chart": "lines", "show_grid": False})  # fmt: skip
    back = ps.parse(ps.to_json(spec))
    assert back.spec.display["chart"] == "lines" and not back.issues
    assert ps.parse(ps.to_json(ps.PlotSpec(kind="xps_shares", experiments=spec.experiments, analysis=base))).spec.display.get("chart", "bars") == "bars"
