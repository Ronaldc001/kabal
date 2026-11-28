"""Round 1122c, part 4: the Chemical states chart with states not detected, and charges as superscripts.

A. "Missing values" (n.d. | Gap | Connect over gaps) for Lines and Bars, "Show upper bound", the "sample models differ" note, the
   PlotSpec, and exported tables writing "n.d." (the bound in its own column), never a bare 0.
B. Charges: explicit ``^{3-}`` / ``^3-`` / ``_{4}`` win; ``PS4 3-``, ``P2S7 4-``, ``P3-``, ``S2-``, ``Li+`` become superscripts; hyphens
   between element symbols (``P-P``, ``P-S-P``, ``S-S``, ``Li-In``) stay; a true minus; the stored text unchanged.
"""

from __future__ import annotations

import math

import pytest

import kabal.core.plotspec as ps
from kabal.core.typeset import MINUS, typeset
from kabal.storage.xps import XpsStore
from kabal.ui import plot_export as pe
from kabal.ui import xps_compare_render as xr
from kabal.ui.app import KabalApp
from tests.test_xps_templates import LIB, _key, _s2p_sample
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)

# ---------------------------------------------------------------------------------------------------------------- B. charges

M = MINUS


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("PS4 3-", f"PS<sub>4</sub><sup>3{M}</sup>"),
        ("P2S7 4-", f"P<sub>2</sub>S<sub>7</sub><sup>4{M}</sup>"),
        ("P3-", f"P<sup>3{M}</sup>"),
        ("S2-", f"S<sup>2{M}</sup>"),
        ("Li+", "Li<sup>+</sup>"),
        ("PS4^{3-}", f"PS<sub>4</sub><sup>3{M}</sup>"),
        ("PS4^3-", f"PS<sub>4</sub><sup>3{M}</sup>"),
        ("PS_{4}^{3-}", f"PS<sub>4</sub><sup>3{M}</sup>"),
        ("P-P", "P-P"),
        ("P-S-P", "P-S-P"),
        ("S-S", "S-S"),
        ("Li-In", "Li-In"),
        ("Reduced P / P-P", "Reduced P / P-P"),
        ("PS4 3- (P)", f"PS<sub>4</sub><sup>3{M}</sup> (P)"),
        ("Li3P / P3-", f"Li<sub>3</sub>P / P<sup>3{M}</sup>"),
        ("mAh g-1", f"mAh g<sup>{M}1</sup>"),
        ("B21_-013V_Dch_03", "B21_-013V_Dch_03"),
        ("ZQ6 1-3 M", "ZQ6 1-3 M"),
        ("C-rate", "C-rate"),
        ("A-1", "A-1"),
    ],
)
def test_charges_become_superscripts_and_hyphens_between_elements_stay(text: str, expected: str) -> None:
    assert typeset(text) == expected
    assert typeset(expected) == expected  # idempotent


# ---------------------------------------------------------------------------------------------------------------- A. n.d.


def _series(app: KabalApp) -> tuple[XpsStore, list[str]]:  # noqa: F811
    """Three S 2p samples fitted with one template: the third has no PS4 3- (dropped, not detected with a bound)."""
    store = XpsStore(app.catalog)
    store.save_state_names(LIB)
    ids = [_s2p_sample(store, "B21_prist_01"), _s2p_sample(store, "B21_050V_Dch_01"), _s2p_sample(store, "B21_21V_Ch_01", ps4=False)]
    store.seed_states(ids[0], _key(store, ids[0]), 0.3)
    store.save_fit_template(ids[0], _key(store, ids[0]), "S 2p, 2 states")
    rows = store.apply_template("S 2p, 2 states", ids, prune=True)
    assert [r["kept"] for r in rows] == [["Li2S", "PS4 3-"], ["Li2S", "PS4 3-"], ["Li2S"]]
    return store, ids


def _analysis(ids: list[str]) -> dict:
    return {"samples": ids, "line": "S 2p", "x_order": "acquisition", "y_mode": "share", "pass_energy": 27.0}


def _trace(fig, name: str, helper: bool = False):
    return next(t for t in fig.data if t.name == name and bool((t.meta or {}).get("kabal_helper")) == helper)


def test_lines_and_bars_draw_not_detected_with_its_bound(app: KabalApp) -> None:  # noqa: F811
    store, ids = _series(app)
    a = _analysis(ids)
    bound = store.nd_bounds(ids[2], _key(store, ids[2]))["PS4 3-"]
    assert 0 < bound < 0.2
    fig, notes = xr.figure_shares(store, a, {"chart": "lines", "missing": "nd"})
    t = _trace(fig, "PS4 3-")
    assert list(t.meta["kabal_nd"]) == [False, False, True] and t.y[2] == 0.0 and t.error_y.array[2] == 0.0
    assert list(t.marker.symbol) == ["circle", "circle", "circle-open"] and t.mode == "lines+markers"
    assert f"not detected (upper bound {100 * bound:.3g} %)" in t.hovertext[2]
    assert t.meta["kabal_nd_bound"][2] == pytest.approx(100 * bound)
    assert any(n.startswith(xr.MODELS_DIFFER) and "PS4 3- is not in the fit of B21_21V_Ch_01" in n for n in notes)
    assert "3 samples" in notes  # every ticked sample drawn
    up, _ = xr.figure_shares(store, a, {"chart": "lines", "missing": "nd", "show_bound": True})
    tu = _trace(up, "PS4 3-")
    assert tu.y[2] == pytest.approx(100 * bound) and tu.marker.symbol[2] == "triangle-down"
    bars, _ = xr.figure_shares(store, a, {"chart": "bars", "missing": "nd"})
    tb = _trace(bars, "PS4 3-")
    assert tb.type == "bar" and tb.y[2] == 0.0 and list(tb.text) == ["", "", "n.d."]
    gap, _ = xr.figure_shares(store, a, {"chart": "lines", "missing": "gap"})
    assert math.isnan(_trace(gap, "PS4 3-").y[2]) and not any((x.meta or {}).get("kabal_helper") for x in gap.data)
    con, _ = xr.figure_shares(store, a, {"chart": "lines", "missing": "connect"})
    dashed = _trace(con, "PS4 3-", helper=True)
    assert dashed.line.dash == "dash" and dashed.connectgaps and dashed.mode == "lines" and not dashed.showlegend
    assert math.isnan(dashed.y[2])  # no value is invented at the gap


def test_not_in_fit_model_without_a_bound_and_unfitted_samples_stay_out(app: KabalApp) -> None:  # noqa: F811
    store, ids = _series(app)
    extra = _s2p_sample(store, "B21_x_01")  # not fitted: never drawn, counted in "N of M"
    store.seed_states(ids[2], _key(store, ids[2]), 0.3, chosen=["Li2S"])  # PS4 3- left out by hand: no bound
    fig, notes = xr.figure_shares(store, _analysis([*ids, extra]), {"chart": "lines", "missing": "nd"})
    t = _trace(fig, "PS4 3-")
    assert len(t.x) == 3 and "not in this sample's fit model" in t.hovertext[2] and t.meta["kabal_nd_bound"][2] is None
    assert any("3 of 4 samples" in n for n in notes) and any("B21_x_01" in n for n in notes)


def test_exported_tables_write_nd_and_the_bound(app: KabalApp) -> None:  # noqa: F811
    store, ids = _series(app)
    for chart in ("lines", "bars"):
        fig, _ = xr.figure_shares(store, _analysis(ids), {"chart": chart, "missing": "connect"})
        text = pe.source_csv(fig, "long").decode("utf-8-sig")
        rows = [r for r in text.splitlines() if r.startswith("PS43")]  # the curve name as plain text (PS_4^3- -> PS43-)
        assert len(rows) == 3, text  # the dashed helper is not data
        assert rows[2].split(",")[2] == "n.d." and float(rows[2].split(",")[3]) > 0
        assert all(r.split(",")[2] != "0.0" for r in rows)
        wide = pe.source_csv(fig, "wide").decode("utf-8-sig")
        assert "· upper bound" in wide and "n.d." in wide
    species = store.export_analysis(ids[2])["species"]
    nd = [s for s in species if s["state"] == "PS4 3-"]
    assert nd and nd[0]["fraction"] == "n.d." and nd[0]["upper_bound_area"] > 0


def test_plotspec_keeps_the_missing_values_settings(app: KabalApp) -> None:  # noqa: F811
    exp = (ps.ExperimentRef("A1", "B21"),)
    a = {"samples": ["A1"], "line": "S 2p"}
    spec = ps.PlotSpec(kind="xps_shares", experiments=exp, analysis=a, display={"chart": "lines", "missing": "connect", "show_bound": True})
    back = ps.parse(ps.to_json(spec))
    assert back.spec.display["missing"] == "connect" and back.spec.display["show_bound"] is True and not back.issues
    assert ps.parse(ps.to_json(ps.PlotSpec(kind="xps_shares", experiments=exp, analysis=a))).spec.display.get("missing", "nd") == "nd"
    _store, ids = _series(app)
    cv = app.compare_view
    xc = cv._xps
    cv.selected_xps_ids = list(ids)
    xc.plot_type = "XPS chemical states"
    cv.active_one_plot_type = "XPS chemical states"
    xc._synced_for = None
    xc.ensure_synced()
    xc.line.value = "S 2p"
    assert xc.missing.value == "n.d." and not xc.show_bound.value
    xc.figure()
    assert xc.models_btn.visible  # the sample models differ: "Apply a template to all"
    xc.models_btn.clicks += 1
    assert xc.templates.apply_btn.visible and xc.templates.select.value == "S 2p, 2 states"
    xc.missing.value = "Connect over gaps"
    xc.show_bound.value = True
    assert xc.display()["missing"] == "connect" and xc.display()["show_bound"] is True
    spec = xc.to_spec()
    xc.missing.value = "Gap"
    xc.show_bound.value = False
    xc.apply_spec(spec)
    assert xc.missing.value == "Connect over gaps" and xc.show_bound.value
