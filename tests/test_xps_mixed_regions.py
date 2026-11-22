"""Round 1122f: mixed regions (a V 2p doublet measured inside the O 1s window) and the step ③ refresh after a batch Apply.

Synthetic O 1s window, 537.5 → 504.5 eV as measured (calibrated + 2.5 eV: 540 → 507 eV): two O 1s singlets (lattice O at 530.0 eV,
OH at 531.8 eV calibrated, heights 2:1, FWHM 1.2 eV) and one V 2p doublet (2p3/2 at 517.2 eV calibrated, splitting 7.4 eV, area
ratio 1:2, the 2p1/2 1.5× broader). The library energies are the synthetic peaks' calibrated positions (source "synthetic"), never
literature values. Expected: "Lines in this region" = O 1s, V 2p; Seed gives two O 1s singlets and one V 2p doublet (the doublet table's
V 2p row: splitting fitted in 7.3–7.6 eV, the partner may be broader); shares are taken per line (lattice O 2/3, OH 1/3 of O 1s; V5+
100 % of V 2p); Quantify lists O 1s and V 2p from the same region; a template keeps each state's line.
"""

from __future__ import annotations

import zlib

import numpy as np
import pytest

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.fit import Component, FitModel, component_line
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.quant import line_split, state_shares
from kabal.core.xps.region_lines import lines_in_window, parse_lines
from kabal.core.xps.states import StateName
from kabal.core.xps.templates import FitTemplate
from kabal.storage.xps import SEED_SEP, XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from kabal.ui.xps_fit_step import line_detail, status_parts
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian

MIXED_LIB = [
    StateName("Lattice O", line="O 1s", be_eV=530.0, source="synthetic"),
    StateName("OH", line="O 1s", be_eV=531.8, source="synthetic"),
    StateName("V5+", line="V 2p3/2", be_eV=517.2, source="synthetic"),
]
TEMPLATE = "O 1s + V 2p"


def mixed_sample(store: XpsStore, name: str) -> tuple[str, str]:
    """C 1s at 282.3 eV (calibrated to 284.8: shift +2.5) and the O 1s window of the module doc, noise σ 30 c/s (a fixed seed per
    name); Shirley over the typed window ends, 20 points averaged."""
    be_c, be_o = axis(296.0, -0.1, 201), axis(537.5, -0.1, 331)
    o = gaussian(be_o, 527.5, 1.2, 8000) + gaussian(be_o, 529.3, 1.2, 4000)
    v = gaussian(be_o, 514.7, 1.2, 5000) + gaussian(be_o, 514.7 + 7.4, 1.8, 5000 * 0.5 * 1.2 / 1.8)  # 2p1/2: half the area, 1.5× broader
    rng = np.random.default_rng(zlib.crc32(name.encode()))
    y = 500 + o + v + rng.normal(0.0, 30.0, be_o.size)
    data = build_phi([Region("C1s", 6, 296.0, -0.1, 1000 + gaussian(be_c, 282.3, 1.2, 2e4)), Region("O1s", 8, 537.5, -0.1, y)],
                     position_name=name)  # fmt: skip
    aid = store.add_acquisition(parse_phi_bytes(data, f"{name}.spe"), data, batch="B23").acq_id
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    key = next(r.key for r in store.sample_regions(aid) if r.line == "O 1s")
    store.set_background(aid, key, BackgroundSpec(lo_eV=504.6, hi_eV=537.4, avg_points=20))
    return aid, key


def _store(app: KabalApp) -> XpsStore:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(MIXED_LIB)
    return store


# ---------------------------------------------------------------------------------------------------------------- core


def test_lines_in_window_needs_a_known_line_and_keeps_the_region_line_first() -> None:
    assert lines_in_window("O 1s", 507.0, 540.0, ["O 1s", "V 2p3/2", "C 1s"]) == ["O 1s", "V 2p"]
    assert lines_in_window("O 1s", 507.0, 540.0, ["O 1s"]) == ["O 1s"]  # V 2p lies in the window, but nothing names it
    assert parse_lines("O 1s; v2p3/2, O1s ,") == ["O 1s", "V 2p"]


def test_component_line_and_kind_follow_the_doublet_table() -> None:
    from kabal.core.xps.doublets import doublet_for

    c = Component("c1", "O 1s #1", 515.0, fwhm=1.2, area=100.0)
    assert component_line(c, "O 1s (2)") == "O 1s" and not c.doublet
    v = c.apply_line("V 2p", doublet_for("V 2p"), "O 1s")
    assert v.line == "V 2p" and v.doublet and v.splitting == pytest.approx(7.45) and v.fwhm_ratio_max == pytest.approx(2.0)
    assert (v.splitting_min, v.splitting_max) == (pytest.approx(7.3), pytest.approx(7.6))
    assert component_line(v, "O 1s") == "V 2p"
    back = v.apply_line("O 1s", doublet_for("O 1s"), "O 1s")
    assert back.line is None and not back.doublet  # an s line: a singlet
    single = v.__class__(**{**v.to_dict(), "peak_kind": "singlet"}).apply_kind(doublet_for("V 2p"))
    assert not single.doublet  # the per-component override
    assert line_detail(v, "O 1s").startswith("Line: V 2p · doublet Δ 7.45 eV, 2:1, the partner may be broader")
    assert line_detail(c, "O 1s") == "Line: O 1s · singlet"
    m = FitModel([c, v])
    assert status_parts(m, v, [], False, "O 1s") == (["V 2p", "free"], [])
    assert status_parts(m, c, [], False, "O 1s") == (["free"], [])


def test_state_shares_never_mix_lines() -> None:
    o1 = Component("c1", "a", 530.0, area=200.0, state="Lattice O")
    o2 = Component("c2", "b", 531.8, area=100.0, state="OH")
    v = Component("c3", "c", 517.2, area=300.0, state="V5+", line="V 2p", doublet=True, ratio=0.5, splitting=7.4)
    shares = state_shares([o1, o2, v], region_line="O 1s")
    by = {(s.line, s.state): s.fraction for s in shares}
    assert by == {("O 1s", "Lattice O"): pytest.approx(2 / 3), ("O 1s", "OH"): pytest.approx(1 / 3), ("V 2p", "V5+"): pytest.approx(1.0)}
    assert [s.state for s in state_shares([o1, o2, v], region_line="O 1s", line="V 2p")] == ["V5+"]
    split = line_split([o1, o2, v], "O 1s")
    assert split == {"O 1s": pytest.approx(300 / 750), "V 2p": pytest.approx(450 / 750)}  # the doublet counts both partners


# ---------------------------------------------------------------------------------------------------------------- store


def test_seed_fit_and_shares_per_line(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    aid, key = mixed_sample(store, "B23_mixed_01")
    assert store.region_lines(aid, key) == ["O 1s", "V 2p"] and store.stored_region_lines(aid, key) is None
    out = store.seed_states(aid, key, 0.3)
    assert out.result.ok and out.result.metrics["r2"] > 0.99 and out.skipped == [] and out.warnings == []
    comps = {c.state: c for c in store.fit_model(aid, key).components}
    assert set(comps) == {"Lattice O", "OH", "V5+"}
    assert comps["Lattice O"].line is None and not comps["Lattice O"].doublet and not comps["OH"].doublet
    v = comps["V5+"]
    assert v.line == "V 2p" and v.doublet and v.fwhm_ratio_max == pytest.approx(2.0)
    assert v.splitting == pytest.approx(7.4, abs=0.05) and v.fwhm_ratio == pytest.approx(1.5, abs=0.1)  # the broader partner
    assert v.center + 2.5 == pytest.approx(517.2, abs=0.05)
    o_shares = {s.state: s.fraction for s in store.region_shares(aid, key)[0]}
    assert set(o_shares) == {"Lattice O", "OH"} and sum(o_shares.values()) == pytest.approx(1.0)
    assert o_shares["Lattice O"] == pytest.approx(2 / 3, abs=0.02)
    v_shares = store.region_shares(aid, key, "V 2p")[0]
    assert [(s.state, s.line) for s in v_shares] == [("V5+", "V 2p")] and v_shares[0].fraction == pytest.approx(1.0)
    assert store.region_fit_lines(aid, key) == ["O 1s", "V 2p"]
    q = store.quantify(aid)
    rows = {r["line"]: r for r in q["lines"]}
    assert {"O 1s", "V 2p"} <= set(rows) and rows["O 1s"]["key"] == rows["V 2p"]["key"] == key
    assert rows["O 1s"]["split"] + rows["V 2p"]["split"] == pytest.approx(1.0)
    whole = rows["O 1s"]["area"] + rows["V 2p"]["area"]
    assert rows["V 2p"]["area"] / whole == pytest.approx(rows["V 2p"]["split"]) and rows["V 2p"]["included"]
    assert "from the O 1s window" in rows["V 2p"]["note"] and "area split by the fit" in rows["O 1s"]["note"]
    for ln in ("O 1s", "V 2p"):
        assert sum(s["fraction"] for s in q["species"] if s["line"] == ln) == pytest.approx(1.0)  # never mixed


def test_seed_choice_tagged_by_line(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    aid, key = mixed_sample(store, "B23_mixed_01")
    store.seed_states(aid, key, 0.3, chosen=["Lattice O", f"V 2p{SEED_SEP}V5+"])
    assert [(c.state, c.line) for c in store.fit_model(aid, key).components] == [("Lattice O", None), ("V5+", "V 2p")]
    with pytest.raises(XpsStoreError, match="Tick at least one"):
        store.seed_states(aid, key, 0.3, chosen=[f"V 2p{SEED_SEP}nothing"])


def test_line_and_peak_type_of_a_detected_component(app: KabalApp) -> None:  # noqa: F811
    """Detect peaks / + Add component give the region's line; the Line choice makes a V 2p doublet; Peak type overrides it."""
    store = _store(app)
    aid, key = mixed_sample(store, "B23_mixed_01")
    store.set_fit_model(aid, key, FitModel([Component("c1", "O 1s #1", 514.7, fwhm=1.2, area=8000.0)]))
    assert store.fit_model(aid, key).components[0].line is None
    store.set_component_line(aid, key, "c1", "V 2p")
    c = store.fit_model(aid, key).components[0]
    assert c.line == "V 2p" and c.doublet and c.splitting == pytest.approx(7.45)
    store.set_component_kind(aid, key, "c1", "singlet")
    assert not store.fit_model(aid, key).components[0].doublet
    store.set_component_kind(aid, key, "c1", None)
    assert store.fit_model(aid, key).components[0].doublet
    store.set_component_line(aid, key, "c1", None)  # back to the region's line: O 1s, a singlet
    c = store.fit_model(aid, key).components[0]
    assert c.line is None and not c.doublet
    with pytest.raises(XpsStoreError, match="O 1s is an s level"):  # round 1122g (B e)
        store.set_component_kind(aid, key, "c1", "doublet")  # O 1s has no doublet-table row
    assert store.set_region_lines(aid, key, "O 1s") == ["O 1s"] and store.stored_region_lines(aid, key) == ["O 1s"]
    with pytest.raises(XpsStoreError, match="not in this region's lines"):
        store.set_component_line(aid, key, "c1", "V 2p")
    assert store.set_region_lines(aid, key, None) == ["O 1s", "V 2p"]  # back to the automatic list


def test_template_round_trip_keeps_each_state_line(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    src, skey = mixed_sample(store, "B23_mixed_01")
    tid, tkey = mixed_sample(store, "B23_mixed_02")
    store.seed_states(src, skey, 0.3)
    t = store.save_fit_template(src, skey, TEMPLATE)
    assert t.line == "O 1s" and t.doublet is None and list(t.doublets) == ["V 2p"]
    assert {s.name: s.line for s in t.states} == {"Lattice O": None, "OH": None, "V5+": "V 2p"}
    assert t.doublets["V 2p"]["fwhm_policy"] == "separate" and t.lines == ["O 1s", "V 2p"]
    again = FitTemplate.from_dict(t.to_dict())
    assert again is not None and again.doublets == t.doublets and [s.line for s in again.states] == [s.line for s in t.states]
    rows = store.apply_template(TEMPLATE, [tid], prune=True)
    assert rows[0]["fitted"] and rows[0]["r2"] > 0.99 and sorted(rows[0]["kept"]) == ["Lattice O", "OH", "V5+"]
    comps = {c.state: c for c in store.fit_model(tid, tkey).components}
    assert comps["V5+"].line == "V 2p" and comps["V5+"].doublet and not comps["OH"].doublet
    assert {s.state for s in store.region_shares(tid, tkey)[0]} == {"Lattice O", "OH"}
    assert [s.state for s in store.region_shares(tid, tkey, "V 2p")[0]] == ["V5+"]


# ---------------------------------------------------------------------------------------------------------------- step ③


def _open_fit(app: KabalApp, aid: str) -> object:  # noqa: F811
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.select_region_label("O 1s")
    sec.steps.value = "③ Fit"
    sec._draw()
    return sec


def test_step3_lines_box_line_column_and_seed_checklist(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    aid, key = mixed_sample(store, "B23_mixed_01")
    sec = _open_fit(app, aid)
    fs = sec.fit_step
    # round 1122g: chips (the region's own line fixed), "Add line ▾" from the table's levels in the window, Automatic hidden
    ed = fs.lines_editor
    assert ed.lines == ["O 1s", "V 2p"] and not ed.auto.visible and "automatic" in ed.note.object
    chips = [b.name for b in ed.chips.objects]
    assert chips[0] == "O 1s" and ed.chips.objects[0].disabled and chips[1].startswith("V 2p") and "✕" in chips[1]
    assert ed.add.options[0] == ed.ADD and "V 2p" not in ed.add.options and "O 1s" not in ed.add.options
    assert list(fs.seed_choose.options) == ["O 1s · Lattice O", "O 1s · OH", "V 2p · V5+"]  # grouped by line
    assert fs.seed_choose.value == ["Lattice O", "OH", "V 2p · V5+"]
    assert "Line" not in fs.table.hidden_columns and fs.table.editors["Line"]["values"] == ["O 1s", "V 2p"]
    fs.seed_btn.clicks += 1
    t = fs.table.value
    assert dict(zip(t["State"], t["Line"], strict=True)) == {"Lattice O": "O 1s", "OH": "O 1s", "V5+": "V 2p"}
    v_row = list(t["State"]).index("V5+")
    assert "V 2p" in t.iloc[v_row]["Status"] and "Line: V 2p · doublet" in t.iloc[v_row]["Status"]
    assert t.iloc[v_row]["Doublet"].startswith("Δ 7.") and list(t["Peak type"]) == ["as its line"] * 3
    fs.on_table_edit("Peak type", v_row, "singlet")
    assert fs.table.value.iloc[v_row]["Doublet"] == "—"
    # V 2p cannot leave the list while V5+ sits on it
    with pytest.raises(XpsStoreError, match="Components sit on V 2p"):
        fs._set_lines(["O 1s"])
    assert store.stored_region_lines(aid, key) is None
    extra = [o for o in fs.lines_editor.add.options if o != ed.ADD]
    if extra:  # another level of the table in 537.5–504.5 eV (calibrated): added by hand, then Automatic undoes it
        fs.lines_editor.add.value = extra[0]
        assert store.stored_region_lines(aid, key) == ["O 1s", "V 2p", extra[0]] and fs.lines_editor.auto.visible
        fs.lines_editor.auto.clicks += 1
        assert store.stored_region_lines(aid, key) is None and fs.lines_editor.lines == ["O 1s", "V 2p"]


def test_step3_refreshes_at_once_after_apply_template_this_sample(app: KabalApp) -> None:  # noqa: F811
    """The refresh bug of round 1122f: after Apply (This sample) the table and the plot show the new fit without leaving step ③."""
    store = _store(app)
    src, skey = mixed_sample(store, "B23_mixed_01")
    tid, _tkey = mixed_sample(store, "B23_mixed_02")
    store.seed_states(src, skey, 0.3)
    store.save_fit_template(src, skey, TEMPLATE)
    app.experiment_view.ticked_xps = lambda: [tid]
    sec = _open_fit(app, tid)
    fs = sec.fit_step
    assert fs.table.value.empty
    before = [tr.name for tr in sec.plot.object.data]
    box = fs.templates
    assert box.select.value == TEMPLATE
    box.preview_btn.clicks += 1
    box.apply_btn.clicks += 1
    assert "applied and fitted in 1 sample" in box.table.object  # the result stays after the redraw
    assert sorted(fs.table.value["State"]) == ["Lattice O", "OH", "V5+"]  # no navigation
    after = [tr.name for tr in sec.plot.object.data]
    assert after != before and any(str(n).startswith("V5+") for n in after)
