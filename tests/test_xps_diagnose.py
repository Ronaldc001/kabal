"""XPS "Diagnose residual" (round 1124 night; ``core/xps/diagnose.py``, design ``docs/xps_model_search_design.md`` section 1).

Synthetic spectra with counting noise where the right fix is known: (a) a missing component, (b) a too-narrow FWHM, (c) an asymmetric
peak. The top-ranked option must be that fix, and diagnosing never changes the model it is given.
"""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.diagnose import (
    AltData,
    Feature,
    diagnose,
    residual_features,
    structured_runs,
)
from kabal.core.xps.fit import Component, FitLimits, FitModel, fit_region, poisson_sigma
from kabal.core.xps.lineshapes import area_for_height, la_curve, profile
from kabal.core.xps.states import StateName

BASE = 300.0  # flat background, c/s
LINE = "C 1s"


def _spectrum(curve_fn, seed: int = 1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(e, data − background, σ)`` with Poisson noise on curve + a flat background."""
    rng = np.random.default_rng(seed)
    e = np.arange(280.0, 292.0, 0.05)
    lam = BASE + curve_fn(e)
    raw = rng.poisson(lam).astype(float)
    return e, raw - BASE, poisson_sigma(raw)


def _gl(e, c, fwhm, h):
    return profile("gl", e, c, fwhm, 30.0, area_for_height("gl", fwhm, 30.0, h))


def _lib(*rows: tuple[str, float]) -> list[StateName]:
    return [StateName(n, line=LINE, be_eV=be, source="synthetic") for n, be in rows]


def _comp(cid: str, name: str, centre: float, fwhm: float, area: float, **kw) -> Component:
    return Component(cid, name, centre, fwhm, 30.0, area, state=name, center_min=centre - 0.3, center_max=centre + 0.3, **kw)


def _fitted(e, y, s, model: FitModel) -> FitModel:
    res = fit_region(e, y, model, limits=FitLimits(), sigma=s)
    assert res.ok
    return res.model


def _snapshot(model: FitModel) -> list[dict]:
    return [c.to_dict() for c in model.components]


# ------------------------------------------------------------------------------------------------------------- residual shapes


def test_runs_and_feature_shapes_on_known_residuals() -> None:
    e = np.arange(280.0, 290.0, 0.05)
    s = np.ones_like(e)
    bump = 6.0 * np.exp(-0.5 * ((e - 285.0) / 0.4) ** 2)
    feats = residual_features(e, bump, s, 0.5)
    assert [f.kind for f in feats] == ["bump"]
    assert feats[0].center_eV == pytest.approx(285.0, abs=0.06)
    assert residual_features(e, -bump, s, 0.5)[0].kind == "excess"
    s_shape = 6.0 * (np.exp(-0.5 * ((e - 284.6) / 0.3) ** 2) - np.exp(-0.5 * ((e - 285.4) / 0.3) ** 2))
    assert [f.kind for f in residual_features(e, s_shape, s, 0.5)] == ["s_shape"]
    w = 6.0 * (np.exp(-0.5 * ((e - 285.0) / 0.3) ** 2) - np.exp(-0.5 * ((e - 284.0) / 0.3) ** 2) - np.exp(-0.5 * ((e - 286.0) / 0.3) ** 2))
    f = residual_features(e, w, s, 0.5)
    assert [x.kind for x in f] == ["w_shape"] and f[0].center_eV == pytest.approx(285.0, abs=0.06)
    # narrower than the minimum width: not a run
    spike = 6.0 * np.exp(-0.5 * ((e - 285.0) / 0.05) ** 2)
    assert structured_runs(e, spike, s, 0.5) == []
    # noise only: nothing
    rng = np.random.default_rng(3)
    assert residual_features(e, rng.normal(0, 1, e.size), s, 0.5) == []


def test_feature_description_on_the_axis_shown() -> None:
    f = Feature(285.5, 286.5, 286.0, "bump", 6.25, (1,))
    assert f.describe(0.4).startswith("286.40 eV (285.90–286.90 eV): positive bump")


# ------------------------------------------------------------------------------------------------------------- the three cases


def test_a_missing_component_ranks_the_library_component_first() -> None:
    e, y, s = _spectrum(lambda x: _gl(x, 285.0, 1.0, 6000.0) + _gl(x, 286.6, 1.0, 1500.0))
    start = FitModel([_comp("c1", "C-C", 285.0, 1.0, 6000.0, fwhm_min=0.5, fwhm_max=1.5)])
    model = _fitted(e, y, s, start)
    before = _snapshot(model)
    diag = diagnose(e, y, s, model, region_line=LINE, rows=_lib(("C-C", 285.0), ("C-O", 286.6), ("C=O", 288.6)), doublets={LINE: None})
    assert diag.ok and diag.features, diag.message
    assert any(f.kind == "bump" and abs(f.center_eV - 286.6) < 0.4 for f in diag.features)
    top = diag.options[0]
    assert top.kind == "add" and "C-O" in top.label, [(o.label, o.dbic) for o in diag.options]
    assert top.dbic is not None and top.dbic < -10 and top.cleared
    assert _snapshot(model) == before  # nothing applied


def test_b_too_narrow_fwhm_ranks_free_fwhm_first() -> None:
    e, y, s = _spectrum(lambda x: _gl(x, 285.0, 1.8, 6000.0), seed=2)
    start = FitModel([_comp("c1", "C-C", 285.0, 1.0, 6000.0, fwhm_min=0.5, fwhm_max=1.0)])
    model = _fitted(e, y, s, start)
    before = _snapshot(model)
    diag = diagnose(e, y, s, model, region_line=LINE, rows=_lib(("C-C", 285.0), ("C-O", 286.6)), doublets={LINE: None})
    assert diag.ok and diag.features
    assert diag.options[0].kind == "fwhm", [(o.label, o.dbic) for o in diag.options]
    assert diag.options[0].cleared
    assert _snapshot(model) == before


def test_c_asymmetric_peak_ranks_la_first() -> None:
    e, y, s = _spectrum(lambda x: la_curve(x, 285.0, 0.8, 0.9, 2.5, 0.5, 9000.0), seed=4)
    start = FitModel([_comp("c1", "C-C", 285.0, 1.0, 9000.0, fwhm_min=0.5, fwhm_max=2.5)])
    model = _fitted(e, y, s, start)
    before = _snapshot(model)
    diag = diagnose(e, y, s, model, region_line=LINE, rows=_lib(("C-C", 285.0), ("C-O", 286.0)), doublets={LINE: None})
    assert diag.ok and diag.features
    assert diag.options[0].kind == "la", [(o.label, o.dbic) for o in diag.options]
    assert _snapshot(model) == before


# ------------------------------------------------------------------------------------------------------------- rules


def test_no_structure_no_options() -> None:
    e, y, s = _spectrum(lambda x: _gl(x, 285.0, 1.2, 6000.0), seed=5)
    model = _fitted(e, y, s, FitModel([_comp("c1", "C-C", 285.0, 1.2, 6000.0, fwhm_min=0.5, fwhm_max=2.0)]))
    diag = diagnose(e, y, s, model, region_line=LINE, rows=_lib(("C-O", 286.0)))
    assert diag.ok and not diag.features and not diag.options
    assert "No structured residual" in diag.message


def test_left_out_options_carry_a_reason_and_proposed_ones_improve() -> None:
    e, y, s = _spectrum(lambda x: _gl(x, 285.0, 1.0, 6000.0) + _gl(x, 286.6, 1.0, 1500.0), seed=6)
    model = _fitted(e, y, s, FitModel([_comp("c1", "C-C", 285.0, 1.0, 6000.0, fwhm_min=0.5, fwhm_max=1.5)]))
    diag = diagnose(e, y, s, model, region_line=LINE, rows=_lib(("C-O", 286.6), ("far", 289.5)))
    assert all(o.dbic is not None and o.dbic < 0 for o in diag.options if o.kind != "background")
    assert all(o.rejected for o in diag.left_out)
    assert not any("far" in o.label for o in diag.options + diag.left_out)  # 2.9 eV away: outside the ± 1 eV window
    # the equal flag only between options within ΔBIC 2 of the best
    model_opts = [o for o in diag.options if o.kind != "background"]
    for o in model_opts:
        if o.equal:
            assert o.bic - model_opts[0].bic < 2.0


def test_elements_filter_limits_library_states() -> None:
    e, y, s = _spectrum(lambda x: _gl(x, 285.0, 1.0, 6000.0) + _gl(x, 286.6, 1.0, 1500.0), seed=7)
    model = _fitted(e, y, s, FitModel([_comp("c1", "C-C", 285.0, 1.0, 6000.0, fwhm_min=0.5, fwhm_max=1.5)]))
    diag = diagnose(e, y, s, model, region_line=LINE, rows=_lib(("C-O", 286.6)), elements={"O"})
    assert not any(o.kind == "add" for o in diag.options + diag.left_out)


def test_background_options_are_not_ranked_by_bic() -> None:
    e, y, s = _spectrum(lambda x: _gl(x, 285.0, 1.0, 6000.0) + _gl(x, 286.6, 1.0, 1500.0), seed=8)
    model = _fitted(e, y, s, FitModel([_comp("c1", "C-C", 285.0, 1.0, 6000.0, fwhm_min=0.5, fwhm_max=1.5)]))
    alt = AltData("Tougaard background", BackgroundSpec(method="tougaard"), e, y, s)
    diag = diagnose(e, y, s, model, region_line=LINE, rows=_lib(("C-O", 286.6)), alt_data=[alt])
    bg = [o for o in diag.options + diag.left_out if o.kind == "background"]
    assert len(bg) == 1 and bg[0].dbic is None
    # a background that cannot be computed is listed as left out, with the reason
    broken = AltData("Tougaard background", BackgroundSpec(method="tougaard"), np.zeros(0), np.zeros(0), np.zeros(0), error="no loss")
    d2 = diagnose(e, y, s, model, region_line=LINE, rows=_lib(("C-O", 286.6)), alt_data=[broken])
    assert [o.rejected for o in d2.left_out if o.kind == "background"] == ["the background cannot be computed (no loss)"]
    kinds = [o.kind for o in diag.options]
    if "background" in kinds:
        assert kinds.index("background") > max(i for i, k in enumerate(kinds) if k != "background")
