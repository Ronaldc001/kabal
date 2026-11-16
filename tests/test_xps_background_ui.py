"""Phase 14b (non-visual): backgrounds stored per region of a sample and the card's Background step (method, range on the axis shown,
split, data + background or subtracted, the joint O 1s + V 2p window)."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from kabal.ui.xps_section import STEPS, VIEW_SUBTRACTED
from tests.test_xps_ui import _by_name, app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian


def _to_background(app: KabalApp, name: str = "B25_prist_01"):  # noqa: F811
    aid = _by_name(app, name)
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.continue_as_measured()  # ① done (guided workflow: ② opens once ① is done)
    assert sec.steps.value == STEPS[1]
    return aid, sec


def test_background_step_draws_a_shirley_background_by_default(app: KabalApp) -> None:  # noqa: F811
    _aid, sec = _to_background(app)
    assert "Coming in step" not in sec.step_help.object and sec.step_panel.objects == [sec.step_background]
    fig = sec.plot.object
    assert [d.name for d in fig.data][1] == "Shirley background" and len(fig.data) == 2
    assert sec.bg_method.value == "Shirley" and "Shirley background" in sec.bg_line.object
    assert sec.last_background is not None and sec.last_background.ok
    # step 1 shows no background
    sec.steps.value = STEPS[0]
    assert len(sec.plot.object.data) == 1


def test_method_range_split_and_subtracted_view_are_stored(app: KabalApp) -> None:  # noqa: F811
    aid, sec = _to_background(app)
    store = XpsStore(app.catalog)
    sec.bg_method.value = "Linear"
    assert store.background_spec(aid, sec.current_region).method == "linear"
    assert sec.plot.object.data[1].name == "Linear background"
    sec.bg_view.value = VIEW_SUBTRACTED
    sub = sec.plot.object
    assert len(sub.data) == 1 and np.nanmin(np.asarray(sub.data[0].y, dtype=float)) == pytest.approx(0.0, abs=50.0)
    # the range is typed on the axis shown: with a C 1s calibration of +2.80 eV, 290 shown = 287.2 as measured
    sec.steps.value = STEPS[0]
    sec.ref_select.value = "c1s"
    sec.steps.value = STEPS[1]
    sec.bg_hi.value = "290"
    spec = store.background_spec(aid, sec.current_region)
    assert spec.hi_eV == pytest.approx(290.0 - 2.8, abs=0.01)
    assert sec.bg_hi.value == "290"  # shown back on the calibrated axis
    sec.bg_split.value = "286"
    assert store.background_spec(aid, sec.current_region).split_eV == pytest.approx(286.0 - 2.8, abs=0.01)
    assert " + " in sec.bg_line.object  # two ranges
    # text that is not a number is refused: nothing stored
    before = store.background_spec(aid, sec.current_region)
    sec.bg_lo.value = "abc"
    assert store.background_spec(aid, sec.current_region) == before
    # an empty end is automatic: its placeholder shows the value used; the points averaged are stored
    sec.bg_lo.value = ""
    assert store.background_spec(aid, sec.current_region).lo_eV is None
    assert sec.bg_lo.placeholder.startswith("auto · ") and sec.bg_hi.placeholder == "auto"
    sec.bg_avg.value = 9
    assert store.background_spec(aid, sec.current_region).avg_points == 9 and "9-point ends" in sec.bg_line.object


def test_store_refuses_bad_backgrounds(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid = _by_name(app, "B25_prist_01")
    assert store.background_spec(aid, f"{aid}:2") == BackgroundSpec()
    with pytest.raises(XpsStoreError, match="not a region"):
        store.set_background(aid, "XPS-9999:1", BackgroundSpec())
    with pytest.raises(XpsStoreError, match="finite"):
        store.set_background(aid, f"{aid}:2", BackgroundSpec("shirley", lo_eV=float("nan")))
    store.set_background(aid, f"{aid}:2", BackgroundSpec("tougaard"))
    assert store.background_spec(aid, f"{aid}:2").method == "tougaard"
    assert store.background_spec(aid, f"{aid}:3").method == "shirley"  # per region


def test_a_wide_o1s_window_is_one_joint_background_with_a_note(app: KabalApp) -> None:  # noqa: F811
    """The B21 O1s windows run 507–540 eV (331 points) against 20 eV for the others: V 2p sits in the same window."""
    be_o = axis(540.0, -0.1, 331)
    o = 800.0 + gaussian(be_o, 531.0, 0.9, 6000.0) + gaussian(be_o, 516.0, 0.9, 3000.0) + gaussian(be_o, 523.5, 0.9, 1500.0)
    be_c = axis(296.0, -0.1, 201)
    c = 1000.0 + gaussian(be_c, 284.8, 1.0, 2e4)
    data = build_phi([Region("C1s", 6, 296.0, -0.1, c), Region("O1s", 8, 540.0, -0.1, o)]).replace(
        b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B21_prist_01"
    )
    store = XpsStore(app.catalog)
    store.add_acquisition(parse_phi_bytes(data, "o.spe"), data, batch="B21")
    _aid, sec = _to_background(app, "B21_prist_01")
    sec.select_region_label("O 1s")
    assert "Wide O 1s window (33 eV; the other narrow windows 20 eV)" in sec.bg_joint_note.object
    res = sec.last_background
    assert res is not None and res.ok and len(res.segments) == 1  # one joint background over the whole window
    assert res.segments[0][0] == pytest.approx(507.0, abs=0.01) and res.lo_auto and res.hi_auto  # auto range, one background
    sec.select_region_label("C 1s")
    assert sec.bg_joint_note.object == ""
