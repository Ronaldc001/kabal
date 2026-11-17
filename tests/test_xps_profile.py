"""Phase 14e: depth profiles (``.pro``), on synthetic byte-level files with known answers.

* import: a profile is stored with every cycle as a sample entry of its own (never grouped with spectra);
* the header: sputtered or not, the ion source as written, the monatomic Ar⁺ note, the "Sputter cycle" ticks with unverified times;
* one calibration shift per cycle (the C 1s peak moves from cycle to cycle);
* the area of every line over the cycles (known ratios), and atomic % per cycle with the step ④ rule;
* the sequential fit of every cycle from the template of cycle 0, the chemical-state shares per cycle, and the outdated flag.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.xps.calibration import Calibration, measure_peak
from kabal.core.xps.doublets import FACTORY_DEFAULTS
from kabal.core.xps.fit import Component, FitLimits, FitModel, envelope, fit_region, poisson_sigma
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.profile import MONATOMIC_AR_NOTE, fit_cycles, relative_to_first
from kabal.core.xps.quant import SensitivityFactor
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from kabal.ui.xps_profile_view import TREND_ATOMIC
from kabal.ui.xps_section import PART_SERIES, PART_STEPS, VIEW_PROFILE, VIEW_SURFACE
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, c1s_survey_spectrum, gaussian

DEPTH_CAL_DEF = (
    "DepthCalDef: 1 Layer1 1 0.0000 0.0000 Ar+ 6.00 1.50 4 '2kV2x2_1myA' 2.000 120 5.00 0 0 1666 1202 125 2.0 2.0 0.30 -0.25 0.00 4.50 Ar"
)
C1S_MEASURED = (282.0, 282.2, 282.4, 282.6)  # charging drifts from cycle to cycle
C1S_HEIGHT = (20000.0, 15000.0, 10000.0, 5000.0)  # adventitious carbon sputtered away: areas 1 : 0.75 : 0.5 : 0.25
S_A = (6000.0, 4500.0, 3000.0, 1500.0)  # S 2p3/2 heights of species A (161.5 eV as measured) and B (163.0 eV)
S_B = (1000.0, 2000.0, 3000.0, 4000.0)
S2P_SPLIT = next(d.splitting_eV for d in FACTORY_DEFAULTS if d.line == "S 2p")


def _s2p(be: np.ndarray, a: float, b: float) -> np.ndarray:
    out = np.full(be.shape, 500.0)
    for centre, h in ((161.5, a), (163.0, b)):
        out += gaussian(be, centre, 1.0, h) + gaussian(be, centre + S2P_SPLIT, 1.0, h / 2)
    return out


def profile_bytes(noise: int | None = None, mode: str = "Alternating", position: str = "B21_05V_Dch_02") -> bytes:
    rng = np.random.default_rng(noise) if noise is not None else None
    be_c = axis(296.0, -0.1, 201)
    be_s = axis(175.0, -0.1, 201)
    c = np.stack([1000.0 + gaussian(be_c, m, 1.2, h) for m, h in zip(C1S_MEASURED, C1S_HEIGHT, strict=True)])
    s = np.stack([_s2p(be_s, a, b) for a, b in zip(S_A, S_B, strict=True)])
    if rng is not None:
        c, s = rng.poisson(c).astype(float), rng.poisson(s).astype(float)
    data = build_phi(
        [Region("C1s", 6, 296.0, -0.1, c), Region("S2p", 16, 175.0, -0.1, s)], file_type="DEPTHPRO", position_name=position,
        position_id=17, tables={"s": np.array([[90.0, 180.0, 270.0, 360.0]] * 2)}, extra_header=DEPTH_CAL_DEF,
    )  # fmt: skip
    return data.replace(b"SputterMode: Alternating", f"SputterMode: {mode}".encode()) if mode != "Alternating" else data


@pytest.fixture()
def store(tmp_path: Path) -> XpsStore:
    db = ProjectDatabase.create_new(tmp_path / "p.batdb")
    yield XpsStore(CatalogManager(db))
    db.close()


def _add(store: XpsStore, data: bytes, name: str = "x.pro", batch: str = "B21") -> str:
    return store.add_acquisition(parse_phi_bytes(data, name), data, batch=batch).acq_id


def _key(store: XpsStore, aid: str, line: str) -> str:
    return next(r.key for r in store.sample_regions(aid) if r.line == line)


# ---------------------------------------------------------------------------------------------------------------- core


def test_relative_to_first() -> None:
    assert relative_to_first([200.0, 150.0, None, 50.0]) == [1.0, 0.75, None, 0.25]
    assert relative_to_first([0.0, 1.0]) == [None, None] and relative_to_first([]) == []


def test_fit_cycles_follows_a_fading_component() -> None:
    """Two components; the second fades to zero over three cycles. Each cycle starts from the one before; areas come back."""
    e = np.linspace(155.0, 170.0, 301)
    template = FitModel([Component("a", "A", 160.0, 1.2, area=1000.0), Component("b", "B", 164.0, 1.2, area=1000.0)])
    truth = [(3000.0, 1500.0), (3000.0, 600.0), (3000.0, 0.0)]
    cycles = []
    rng = np.random.default_rng(5)
    for a, b in truth:
        m = FitModel([Component("a", "A", 160.3, 1.0, area=a), Component("b", "B", 164.2, 1.0, area=b)])
        y = rng.poisson(envelope(m, e) + 200.0).astype(float) - 200.0
        cycles.append((e, y, poisson_sigma(y + 200.0)))
    res = fit_cycles(cycles, template)
    assert all(r.ok for r in res)
    got = [(r.model.by_id("a").area, r.model.by_id("b").area) for r in res]
    for (a, b), (ga, gb) in zip(truth, got, strict=True):
        assert ga == pytest.approx(a, rel=0.05) and gb == pytest.approx(b, abs=max(0.08 * b, 60.0))
    assert "b" in res[2].not_significant  # a component that faded is flagged, never removed


# ---------------------------------------------------------------------------------------------------------------- storage


def _spe(position: str = "B21_05V_Dch_02") -> bytes:
    return c1s_survey_spectrum(282.0, s2p_centre=159.5).replace(b"DefectPosName: B25_035V_Dch_01", f"DefectPosName: {position}".encode())


def test_a_profile_and_the_surface_spectra_of_one_position_are_one_entry(store: XpsStore) -> None:
    """Answer 1 of the 14e review: the .pro joins the .spe files of the same batch and position (in either import order); the
    entry has two scopes, surface spectra and depth profile."""
    aid = _add(store, profile_bytes())
    acq = store.require(aid)
    assert store.is_profile(aid) and not store.has_surface(aid) and acq.n_cycles == 4 and acq.sample_kind == "sputtered"
    assert store.main_scope(aid) == "profile"
    for c in range(4):
        _be, y = store.key_data(_key(store, aid, "C 1s"), c)
        assert y.max() == pytest.approx(1000.0 + C1S_HEIGHT[c], rel=1e-4)
    data = _spe()
    joined = store.add_acquisition(parse_phi_bytes(data, "a.spe"), data, batch="B21")
    assert not joined.is_entry and joined.entry_id == aid and store.has_surface(aid) and store.main_scope(aid) == "surface"
    surface = store.sample_regions(aid, "surface")
    profile = store.sample_regions(aid, "profile")
    assert {r.acq_id for r in surface} == {joined.acq_id} and {r.acq_id for r in profile} == {aid}
    assert [r.line for r in surface] == ["Survey", "C 1s", "S 2p"] and [r.line for r in profile] == ["C 1s", "S 2p"]
    assert store.scope_of(aid, profile[0].key) == "profile" and store.scope_of(aid, surface[1].key) == "surface"
    # step ④ quantifies the surface spectra; the profile has its own areas per cycle
    assert {r["key"] for r in store.quantify(aid)["lines"]} <= {r.key for r in surface}
    assert {r["key"] for r in store.profile_areas(aid)["lines"]} <= {r.key for r in profile}
    # the calibration of the sample: C 1s of the surface spectrum; of a profile cycle: C 1s of that cycle
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    assert store.calibration_result(aid).shift_eV == pytest.approx(2.8, abs=0.01)
    assert store.cycle_calibrations(aid)[3].shift_eV == pytest.approx(284.8 - C1S_MEASURED[3], abs=0.01)


def test_the_template_cycle_is_selectable(store: XpsStore) -> None:
    """Answer 2: the guided steps work on the template cycle (default 0); changing it outdates the fit of a profile region."""
    aid = _add(store, profile_bytes(noise=3))
    key = _key(store, aid, "S 2p")
    assert store.template_cycle(aid) == 0 and store.key_cycle(aid, key) == 0
    _template(store, aid)
    assert store.fit_status(aid, key)[2] is None
    store.set_template_cycle(aid, 2)
    assert store.template_cycle(aid) == 2 and store.key_cycle(aid, key) == 2
    _e, y, _bg = store.subtracted(aid, key)
    _e3, y3, _ = store.subtracted(aid, key, 2)
    assert np.array_equal(y, y3)  # the background and fit data are those of cycle 2
    assert "template cycle changed" in (store.fit_status(aid, key)[2] or "")
    store.run_fit(aid, key)
    results = store.fit_profile(aid, key)  # starts at cycle 2, then 3, then back to 1 and 0
    assert len(results) == 4 and all(r.ok for r in results)
    with pytest.raises(XpsStoreError):
        store.set_template_cycle(aid, 4)


def test_calibration_rules_by_cycle(store: XpsStore) -> None:
    """Answer 3: "C 1s for cycle 0, my S 2p preset from cycle 1 on", stored with the profile; each cycle uses its rule."""
    aid = _add(store, profile_bytes())
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    preset = store.save_preset("S 2p3/2 test", "S 2p", 161.0, "synthetic test value")
    store.set_calibration_rules(aid, [(1, preset.calibration(None))])
    assert [c for c, _ in store.calibration_rules(aid)] == [1]
    assert store.cycle_calibration(aid, 0).reference == "c1s" and store.cycle_calibration(aid, 3).reference == "preset"
    shifts = [r.shift_eV for r in store.cycle_calibrations(aid)]
    key = _key(store, aid, "S 2p")
    s_meas = [measure_peak(*store.key_data(key, c)) for c in range(4)]  # the S 2p maximum of each cycle (A, then B grows)
    assert shifts[0] == pytest.approx(284.8 - C1S_MEASURED[0], abs=0.01)
    assert shifts[1:] == pytest.approx([161.0 - m for m in s_meas[1:]], abs=1e-6)
    assert s_meas[1] == pytest.approx(161.5, abs=0.05)
    assert "preset “S 2p3/2 test” → 161 eV" == store.calibration_label(store.cycle_calibration(aid, 2))
    with pytest.raises(XpsStoreError):
        store.set_calibration_rules(aid, [(0, Calibration())])  # cycle 0 is the sample's calibration
    with pytest.raises(XpsStoreError):
        store.set_calibration_rules(aid, [(1, Calibration()), (1, Calibration())])
    store.set_calibration_rules(aid, [])
    assert store.calibration_rules(aid) == []


def test_components_closer_than_the_smallest_fwhm_are_flagged() -> None:
    """Answer 4: two components of one line 0.3 eV apart (163 S 2p #1 and #3) → "likely over-fitting"."""
    from kabal.core.xps.fit import close_components

    model = FitModel([Component("a", "S 2p #1", 161.47, 1.0), Component("b", "S 2p #2", 162.73, 1.0), Component("c", "S 2p #3", 161.17, 1.0)])
    warns = close_components(model, 0.5)
    assert warns == [
        (
            "S 2p #1 and S 2p #3 are 0.30 eV apart, closer than the smallest FWHM (0.5 eV): likely over-fitting (remove one, or fix "
            "their offset)."
        )
    ]
    assert close_components(model, 0.2) == []
    e = np.linspace(155.0, 170.0, 301)
    y = envelope(FitModel([Component("a", "A", 161.5, 1.0, area=3000.0)]), e)
    res = fit_region(e, y, FitModel([Component("a", "A", 161.4, 1.0, area=1000.0), Component("b", "B", 161.6, 1.0, area=1000.0)]),
                     limits=FitLimits(0.5, 6.0))  # fmt: skip
    if res.ok and abs(res.model.components[0].center - res.model.components[1].center) < 0.5:
        assert any("likely over-fitting" in w for w in res.warnings)


def test_profile_info_says_what_the_header_says(store: XpsStore) -> None:
    aid = _add(store, profile_bytes())
    info = store.profile_info(aid)
    assert info["n_cycles"] == 4 and info["sputtered"] and info["sputter_mode"] == "Alternating"
    assert info["source_text"] == "Ar+ '2kV2x2_1myA'" and info["note"] == MONATOMIC_AR_NOTE
    assert info["times_s"] == [90.0, 180.0, 270.0, 360.0]
    assert info["tick_labels"] == [f"{i} · {t} s (unverified)" for i, t in enumerate((90, 180, 270, 360))]
    # NoSputter: surface-only, no times (the table then holds what looks like elapsed times), no Ar+ note, cycle numbers only
    other = _add(store, profile_bytes(mode="NoSputter", position="B25_05V_Dch_01"), "y.pro", "B25")
    info = store.profile_info(other)
    assert not info["sputtered"] and info["kind_label"] == "Surface-only" and info["note"] is None and info["times_s"] is None
    assert info["tick_labels"] == ["0", "1", "2", "3"]


def test_one_calibration_shift_per_cycle(store: XpsStore) -> None:
    aid = _add(store, profile_bytes())
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    shifts = [r.shift_eV for r in store.cycle_calibrations(aid)]
    assert shifts == pytest.approx([284.8 - m for m in C1S_MEASURED], abs=0.01)
    assert store.calibration_result(aid).shift_eV == pytest.approx(2.8, abs=0.01)  # the guided steps use cycle 0


def test_areas_over_the_cycles_and_atomic_percent_per_cycle(store: XpsStore) -> None:
    aid = _add(store, profile_bytes())
    prof = store.profile_areas(aid)
    rows = {r["line"]: r for r in prof["lines"]}
    assert list(rows) == ["C 1s", "S 2p"]
    assert rows["C 1s"]["relative"] == pytest.approx([1.0, 0.75, 0.5, 0.25], abs=0.01)
    total_s = [a + b for a, b in zip(S_A, S_B, strict=True)]
    assert rows["S 2p"]["relative"] == pytest.approx([t / total_s[0] for t in total_s], abs=0.01)
    assert prof["atomic_blocked"] and all(v is None for v in rows["C 1s"]["atomic_pct"])  # no RSF: no atomic %
    store.save_sensitivity_factors([SensitivityFactor("C 1s", 1.0, "test"), SensitivityFactor("S 2p", 2.0, "test")])
    prof = store.profile_areas(aid)
    rows = {r["line"]: r for r in prof["lines"]}
    assert prof["atomic_blocked"] is None
    for c in range(4):
        amounts = rows["C 1s"]["areas"][c] / 1.0, rows["S 2p"]["areas"][c] / 2.0
        assert rows["C 1s"]["atomic_pct"][c] == pytest.approx(100 * amounts[0] / sum(amounts), rel=1e-9)
        assert rows["C 1s"]["atomic_pct"][c] + rows["S 2p"]["atomic_pct"][c] == pytest.approx(100.0)


def _template(store: XpsStore, aid: str) -> str:
    key = _key(store, aid, "S 2p")
    d = store.region_doublet(aid, key)
    comps = [
        Component("a", "S 2p #1", 161.4, 1.1, area=5000.0).apply_doublet(d),
        Component("b", "S 2p #2", 163.1, 1.1, area=1000.0).apply_doublet(d),
    ]
    comps[0].state, comps[1].state = "Li2S", "polysulfide"
    store.set_fit_model(aid, key, FitModel(comps))
    store.run_fit(aid, key)
    return key


def test_fit_every_cycle_gives_the_shares_of_each_cycle(store: XpsStore) -> None:
    aid = _add(store, profile_bytes(noise=11))
    key = _template(store, aid)
    with pytest.raises(XpsStoreError, match="no components yet"):
        store.fit_profile(aid, _key(store, aid, "C 1s"))
    results = store.fit_profile(aid, key)
    assert len(results) == 4 and all(r.ok for r in results)
    shares = store.profile_shares(aid, key)
    assert shares["states"] == ["Li2S", "polysulfide"] and shares["stale"] is None
    for c in range(4):
        expected = S_A[c] / (S_A[c] + S_B[c])  # same width and doublet ratio: the share is the height share
        frac, sig = shares["cycles"][c]["Li2S"]
        assert frac == pytest.approx(expected, abs=max(3 * (sig or 0.0), 0.01))
    assert shares["centres"][0]["S 2p #1"] == pytest.approx(161.5, abs=0.03)  # not calibrated: as measured
    # a change of the template (the fit of cycle 0) makes the series outdated
    model = store.fit_model(aid, key)
    model.components[0].fwhm = 1.4
    store.set_fit_model(aid, key, model)
    assert "template" in (store.profile_shares(aid, key)["stale"] or "")
    store.fit_profile(aid, key)
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    assert "calibration" in (store.profile_shares(aid, key)["stale"] or "")


# ---------------------------------------------------------------------------------------------------------------- the card


def test_the_card_of_a_profile_shows_the_series_view(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    data = profile_bytes(noise=11)
    aid = store.add_acquisition(parse_phi_bytes(data, "p.pro"), data, batch="B21").acq_id
    app._open_xps(aid)
    sec = app.experiment_view._xps
    # a profile-only entry: no Surface / Depth choice; the Depth profile view with its two parts and the template cycle
    assert not sec.view_select.visible and sec.scope == "profile" and sec.part_select.visible
    assert sec.template_select.visible and sec.template_select.value == 0
    sec.select_region_label("S 2p")
    sec.part_select.value = PART_SERIES
    pv = sec.profile_view
    assert pv.panel.visible and not sec.steps_box.visible and not sec.plot_box.visible and sec.context_box.visible
    assert "Ar+ &#x27;2kV2x2_1myA&#x27;" in pv.header.object or "Ar+ '2kV2x2_1myA'" in pv.header.object
    assert MONATOMIC_AR_NOTE in pv.header.object and "unverified" in pv.header.object
    fig = pv.cycles_plot.object
    assert [d.name for d in fig.data] == [f"Sputter cycle {i} · {t} s (unverified)" for i, t in enumerate((90, 180, 270, 360))]
    assert MONATOMIC_AR_NOTE in [a.text for a in fig.layout.annotations]
    trend = pv.trend_plot.object
    assert [d.name for d in trend.data] == ["C 1s", "S 2p"] and trend.layout.xaxis.title.text == "Sputter cycle"
    assert list(trend.layout.xaxis.ticktext) == [f"{i} · {t} s (unverified)" for i, t in enumerate((90, 180, 270, 360))]
    assert np.asarray(trend.data[0].y, dtype=float) == pytest.approx([1.0, 0.75, 0.5, 0.25], abs=0.02)
    pv.trend_mode.value = TREND_ATOMIC
    assert "No atomic %" in pv.trend_note.object and not pv.trend_plot.object.data
    # no template yet: the button is off and says why; with a fit of cycle 0, Fit every cycle fills the shares plot
    assert pv.fit_btn.disabled and "no components yet" in pv.fit_status.object and not pv.shares_box.visible
    sec.part_select.value = PART_STEPS
    assert sec.steps_box.visible and not pv.panel.visible
    key = _template(store, aid)
    sec.part_select.value = PART_SERIES
    assert not pv.fit_btn.disabled and "Fit every cycle" in pv.fit_status.object
    pv.fit_btn.clicks += 1
    assert pv.shares_box.visible and [d.name for d in pv.shares_plot.object.data] == ["Li2S", "polysulfide"]
    assert "✓ 4 cycles fitted" in pv.fit_status.object and "χ²/dof" in pv.table.object
    assert store.profile_shares(aid, key)["stale"] is None


def test_the_card_of_a_sample_with_spectra_and_a_profile_has_two_views(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    data = profile_bytes()
    aid = store.add_acquisition(parse_phi_bytes(data, "p.pro"), data, batch="B21").acq_id
    spe = _spe()
    store.add_acquisition(parse_phi_bytes(spe, "a.spe"), spe, batch="B21")
    app._open_xps(aid)
    sec = app.experiment_view._xps
    assert sec.view_select.visible and sec.view_select.value == VIEW_SURFACE and sec.scope == "surface"
    assert list(sec.region_select.options) == ["Survey", "C 1s", "S 2p"] and not sec.part_select.visible
    assert not sec.template_select.visible
    sec.view_select.value = VIEW_PROFILE
    assert sec.scope == "profile" and list(sec.region_select.options) == ["C 1s", "S 2p"] and sec.part_select.visible
    assert sec.template_select.visible and len(sec.template_select.options) == 4
    sec.template_select.value = 1
    assert store.template_cycle(aid) == 1
    pv = sec.profile_view
    sec.part_select.value = PART_SERIES
    # a rule "from cycle 2 use C 1s at 285.0 eV" shows in the table and on the cycles plot
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    sec._refresh_record()
    pv.draw()
    pv.rule_cycle.value = 2
    pv.rule_ref.value = "c1s"
    pv.rule_value.value = "285.0"
    pv.rule_add.clicks += 1
    assert [c for c, _ in store.calibration_rules(aid)] == [2]
    assert "from cycle 2: C 1s → 285 eV" in pv.schedule_text() and "cycles 0–1: C 1s → 284.8 eV" in pv.schedule_text()
    assert any("from cycle 2" in (a.text or "") for a in pv.cycles_plot.object.layout.annotations)
    assert "C 1s → 285 eV" in pv.table.object and "template" in pv.table.object
    pv.rule_remove.clicks += 1
    assert store.calibration_rules(aid) == []
