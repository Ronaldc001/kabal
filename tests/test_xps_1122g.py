"""Round 1122g: the step ③ redesign (part A) and the earlier fixes (part B), without a browser.

Part A: Fit is the one primary action; the row trash icon and the details header remove one component with a 5-s Undo (the whole fit
record comes back, so a current fit stays current); "Remove all" sits behind the ⋯ menu and a red confirm; "Chemical states to seed" is
a chip picker grouped by line with All / None; the details grid (centre free | locked | linked, the component's own FWHM bounds); the
Fit quality card's traffic light; one colour per chemical state for the project (fit plot, Compare chart, Style panel hook).

Part B: a chosen state moves its component to the state's line unless Line was set by hand (b); the library editor is grouped by line
(c); the template label never repeats the state count (d); the s-level message and the wrong-line warning (e); a template never drops a
state silently, and outside the measured range is "not measured", never "not detected" (f); Compare lists V 2p fitted inside the O 1s
window and prefers a sample's own V 2p region, never summing both (a).

The data are the synthetic mixed O 1s + V 2p window of ``tests/test_xps_mixed_regions.py`` (library energies = the synthetic peaks'
calibrated positions, source "synthetic").
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from kabal.core.xps.fit import Component, FitModel, is_s_level, no_doublet_message
from kabal.core.xps.state_colors import STATE_PALETTE, clean_color, state_colors
from kabal.core.xps.states import StateName
from kabal.core.xps.templates import TemplateState
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from kabal.ui.xps_fit_templates import template_label
from kabal.ui.xps_fit_widgets import fit_verdict
from tests.test_xps_mixed_regions import MIXED_LIB, TEMPLATE, _open_fit, _store, mixed_sample
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)

# ---------------------------------------------------------------------------------------------------------------- core


def test_state_palette_is_ten_distinct_colours_and_the_default_follows_the_library() -> None:
    assert len(STATE_PALETTE) == 10 and len(set(STATE_PALETTE)) == 10
    assert all(clean_color(c) == c for c in STATE_PALETTE)
    lib = ["Lattice O", "OH", "V5+"]
    got = state_colors(["V5+", "OH"], {}, lib)
    assert got == {"V5+": STATE_PALETTE[2], "OH": STATE_PALETTE[1]}  # by the place in the library, whatever the sample's order
    assert state_colors(["OH"], {"OH": "#123456"}, lib) == {"OH": "#123456"}
    assert state_colors(["X"], {}, lib) == {"X": STATE_PALETTE[3]}  # not in the library: after the library's names
    assert clean_color("#a1b2c3") == "#A1B2C3" and clean_color("red") is None


def test_fit_verdict_levels() -> None:
    good = {"metrics": {"r2": 0.9994, "abbe": 0.93, "chi2_red": 1.08, "weighted": True}}
    assert fit_verdict(good, False, 3, []) == ("good", "R² 0.9994 · χ²/dof 1.08 · Abbe 0.93")
    assert fit_verdict(good, False, 3, ["V5+: at its bound"])[0] == "check"
    assert fit_verdict({"metrics": {"r2": 0.995, "abbe": 0.3}}, False, 2, [])[0] == "check"  # structure left in the residual
    assert fit_verdict({"metrics": {"r2": 0.995, "chi2_red": 3.1, "weighted": True}}, False, 2, [])[0] == "check"
    assert fit_verdict({"metrics": {"r2": 0.6}}, False, 2, [])[0] == "poor"
    assert fit_verdict(good, True, 3, [])[0] == "stale" and fit_verdict(None, False, 0, [])[0] == "none"


def test_no_doublet_message_says_what_to_do() -> None:
    assert is_s_level("O 1s") and is_s_level("Li 1s") and not is_s_level("V 2p") and not is_s_level("V 2p3/2")
    msg = no_doublet_message("O 1s #1", "O 1s")
    assert "O 1s is an s level" in msg and "set its Line to that line" in msg and "V 2p" in msg
    assert "no row for Sb 3d in the doublet table" in no_doublet_message("x", "Sb 3d")


def test_template_label_does_not_repeat_the_count() -> None:
    class T:
        def __init__(self, name: str, n: int, pe: float | None) -> None:
            self.name, self.states, self.pass_energy_eV = name, [None] * n, pe

    assert template_label(T("O 1s, 3 states", 3, 27.0)) == "O 1s, 3 states · PE 27 eV"
    assert template_label(T("O 1s + V 2p", 3, None)) == "O 1s + V 2p · 3 states"
    assert template_label(T("one state only", 1, None)) == "one state only · 1 state"


# ---------------------------------------------------------------------------------------------------------------- part A, step ③


def _seeded(app: KabalApp, name: str = "B23_mixed_01") -> tuple[XpsStore, str, str, object]:  # noqa: F811
    store = _store(app)
    aid, key = mixed_sample(store, name)
    store.seed_states(aid, key, 0.3)
    sec = _open_fit(app, aid)
    return store, aid, key, sec


def test_toolbar_one_primary_quiet_settings_and_menu(app: KabalApp) -> None:  # noqa: F811
    *_rest, sec = _seeded(app)
    fs = sec.fit_step
    big = [w for w in (fs.fit_btn, fs.detect_btn, fs.seed_btn, fs.add_btn, fs.place_btn, fs.doublets_btn, fs.states_btn,
                       fs.constraints_btn) if any("height: 40px" in s for s in w.stylesheets)]  # fmt: skip
    assert big == [fs.fit_btn] and fs.fit_btn.button_type == "primary"
    for w in (fs.detect_btn, fs.seed_btn, fs.add_btn, fs.place_btn):
        assert any("border: 1px solid #8a8f98" in s for s in w.stylesheets), w.name  # outline
    for w in (fs.doublets_btn, fs.states_btn, fs.constraints_btn):
        assert any("background: transparent" in s for s in w.stylesheets), w.name  # quiet
    assert fs.add_btn.name == "+ Add" and [i[1] for i in fs.more_menu.items] == ["clear"]
    assert "kabal-xps-fit-clear" in fs.clear_btn.css_classes and not fs.clear_ask.visible
    # Next: in the card's footer (bottom right, under the plot), primary L, shown once ③ is done
    assert fs.next_btn in sec.step_footer.objects and any("height: 40px" in s for s in fs.next_btn.stylesheets)
    assert fs.next_btn.visible and not sec.bg_next.visible


def test_row_trash_removes_one_component_and_undo_restores_the_fit(app: KabalApp) -> None:  # noqa: F811
    store, aid, key, sec = _seeded(app)
    fs = sec.fit_step
    before = store.fit_snapshot(aid, key)
    assert before is not None and store.fit_status(aid, key)[2] is None  # a current fit
    assert fs.table.buttons == {"remove": fs.table.buttons["remove"]} and "kabal-xps-fit-row-trash" in fs.table.buttons["remove"]
    oh = list(fs.table.value["State"]).index("OH")
    fs.remove_row(oh)
    assert sorted(c.state for c in store.fit_model(aid, key).components) == ["Lattice O", "V5+"]
    assert fs.undo.panel.visible and "Removed “" in fs.undo.text.object
    fs.undo.undo_btn.clicks += 1
    assert store.fit_snapshot(aid, key) == before and store.fit_status(aid, key)[2] is None and not fs.undo.panel.visible
    assert sorted(fs.table.value["State"]) == ["Lattice O", "OH", "V5+"]
    # the details header's trash icon does the same for the selected row
    fs.table.selection = [oh]
    fs.remove_btn.clicks += 1
    assert "OH" not in [c.state for c in store.fit_model(aid, key).components]
    fs.undo.hide()
    assert not fs.undo.panel.visible


def test_components_table_rows_are_found_by_component_id_so_sorting_is_on(app: KabalApp) -> None:  # noqa: F811
    """Round 1123a, 4: edits, the selection and the trash icon find a component by the row's id (the DataFrame index), never by its
    position in the model, so the table can be sorted. The test puts the rows in a different order than the model's."""
    store, aid, key, sec = _seeded(app)
    fs = sec.fit_step
    cfg = getattr(fs.table, "_configuration", None) or {}
    assert "headerSort" not in str(cfg), cfg  # column sorting is on (no "headerSort: false" in the Tabulator configuration)
    model_states = [c.state for c in store.fit_model(aid, key).components]
    assert list(fs.table.value.index) == [c.cid for c in store.fit_model(aid, key).components]
    fs._loading = True
    try:
        fs.table.value = fs.table.value.iloc[::-1]  # as a different order than the model's (sorted by a column)
    finally:
        fs._loading = False
    shown = list(fs.table.value["State"])
    assert shown == model_states[::-1]
    # select the row that shows OH: the details follow OH
    fs.table.selection = [shown.index("OH")]
    assert store.fit_model(aid, key).by_id(fs.selected).state == "OH"
    # edit the row that shows V5+: V5+ gets the new FWHM min, nothing else changes
    v5 = shown.index("V5+")
    v5_cid = str(fs.table.value.index[v5])
    others = {c.cid: c.fwhm_min for c in store.fit_model(aid, key).components if c.cid != v5_cid}
    fs.on_table_edit("FWHM min", v5, 0.7)
    model = store.fit_model(aid, key)
    assert model.by_id(v5_cid).fwhm_min == pytest.approx(0.7)
    assert {c.cid: c.fwhm_min for c in model.components if c.cid != v5_cid} == others
    # the trash icon of the row that shows Lattice O removes Lattice O
    fs._loading = True
    try:
        fs.table.value = fs.table.value.iloc[::-1] if list(fs.table.value["State"]) == model_states else fs.table.value
    finally:
        fs._loading = False
    shown = list(fs.table.value["State"])
    fs.remove_row(shown.index("Lattice O"))
    assert sorted(c.state for c in store.fit_model(aid, key).components) == ["OH", "V5+"]
    fs.remove_row(99)  # no such row: nothing happens
    assert len(store.fit_model(aid, key).components) == 2


def test_state_picker_chips_grouped_by_line_all_none(app: KabalApp) -> None:  # noqa: F811
    *_rest, sec = _seeded(app)
    p = sec.fit_step.seed_choose
    assert [(line, [n for n, _v in items]) for line, items in p.grouped()] == [("O 1s", ["Lattice O", "OH"]), ("V 2p", ["V5+"])]
    chips = [o for o in p.chips.objects if hasattr(o, "clicks")]
    assert [c.name for c in chips] == ["Lattice O  ✕", "OH  ✕", "V5+  ✕"]
    chips[1].clicks += 1  # ✕ on OH
    assert p.value == ["Lattice O", "V 2p · V5+"]
    p.none_btn.clicks += 1
    assert p.value == [] and "None chosen" in p.chips.objects[0].object
    p.all_btn.clicks += 1
    assert p.value == ["Lattice O", "OH", "V 2p · V5+"]
    p.toggle.value = True
    assert p.popover.visible and len(p._checks) == 2
    p._checks[1].value = []  # untick V5+ in the popover
    assert p.value == ["Lattice O", "OH"]
    p.done_btn.clicks += 1
    assert not p.popover.visible


def test_details_grid_centre_modes_and_own_fwhm_bounds(app: KabalApp) -> None:  # noqa: F811
    store, aid, key, sec = _seeded(app)
    fs = sec.fit_step
    oh = list(fs.table.value["State"]).index("OH")
    fs.table.selection = [oh]
    cid = fs.selected
    assert fs.center_mode.value == "free" and not fs.center_link_row.visible
    fs.center_mode.value = "locked"
    assert store.fit_model(aid, key).by_id(cid).fix_center
    fs.center_mode.value = "linked"
    c = store.fit_model(aid, key).by_id(cid)
    assert c.center_ref is not None and not c.fix_center and fs.center_link_row.visible
    fs.center_mode.value = "free"
    c = store.fit_model(aid, key).by_id(cid)
    assert c.center_ref is None and not c.fix_center
    fs.comp_fwhm_lo.value = "0.8"
    fs.comp_fwhm_hi.value = "1.6"
    c = store.fit_model(aid, key).by_id(cid)
    assert (c.fwhm_min, c.fwhm_max) == (pytest.approx(0.8), pytest.approx(1.6))
    assert fs.comp_fwhm_lo.placeholder.startswith("project ")


def test_fit_quality_card_and_warnings_under_it(app: KabalApp) -> None:  # noqa: F811
    *_rest, sec = _seeded(app)
    fs = sec.fit_step
    assert fs.quality.collapsed and "kabal-xps-fit-verdict" in fs.quality_header.object
    assert "data-level='good'" in fs.quality_header.object or "data-level='check'" in fs.quality_header.object
    assert "R² " in fs.metrics.object and fs.limits_row in fs.quality.objects and fs.models_box in fs.quality.objects


def test_one_colour_per_state_in_the_fit_and_in_compare(app: KabalApp) -> None:  # noqa: F811
    store, aid, _key, sec = _seeded(app)
    fs = sec.fit_step
    cmap = store.state_color_map()
    assert cmap == {"Lattice O": STATE_PALETTE[0], "OH": STATE_PALETTE[1], "V5+": STATE_PALETTE[2]}

    def trace_color(name: str) -> str:
        tr = next(t for t in sec.plot.object.data if str(t.name).startswith(name))
        return tr.line.color

    assert trace_color("OH") == STATE_PALETTE[1]
    oh = next(t for t in sec.plot.object.data if str(t.name).startswith("OH"))
    assert oh.meta == {"kabal_key": "state:OH"}
    # "✎ Edit legend" shows the colour pickers; a picked colour is the project's colour of that state
    sec.plot.legend_edit = True
    assert fs.colors_box.visible and set(fs._color_pickers) == {"Lattice O", "OH", "V5+"}
    fs._color_pickers["OH"].value = "#112233"
    assert store.stored_state_colors() == {"OH": "#112233"} and trace_color("OH") == "#112233"
    # the Style panel's colour of the state's curve goes to the same place
    assert sec.plot.on_curve_color("state:V5+", "#445566") is True and store.stored_state_colors()["V5+"] == "#445566"
    assert sec.plot.on_curve_color("Envelope", "#000000") is False
    sec.plot.legend_edit = False
    assert not fs.colors_box.visible
    # Compare's Chemical states chart: the same colours
    from kabal.ui.xps_compare_render import figure_shares

    other, _okey = mixed_sample(store, "B23_mixed_02")
    store.seed_states(other, _okey, 0.3)
    fig, _notes = figure_shares(store, {"samples": [aid, other], "line": "O 1s"}, {"chart": "bars"})
    colours = {t.name: t.error_y.color if t.error_y.color else t.marker.line.color for t in fig.data}
    assert colours["OH"] == "#112233" and colours["Lattice O"] == STATE_PALETTE[0]
    fs.reset_colors()
    assert store.stored_state_colors() == {}


# ---------------------------------------------------------------------------------------------------------------- part B


def test_choosing_a_state_moves_the_component_to_its_line_unless_set_by_hand(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    aid, key = mixed_sample(store, "B23_mixed_01")
    store.set_fit_model(aid, key, FitModel([Component("c1", "O 1s #1", 514.7, 1.2, area=5000.0), Component("c2", "O 1s #2", 527.5, 1.2,
                                                                                                          area=9000.0)]))  # fmt: skip
    assert store.line_warnings(aid, key) == []
    store.set_component_state(aid, key, "c1", "V5+")
    c1 = store.fit_model(aid, key).by_id("c1")
    assert c1.line == "V 2p" and c1.doublet and c1.splitting == pytest.approx(7.45)  # b: the state's line and its doublet
    # by hand back to O 1s: a later state choice leaves the line alone, and the amber warning says what is wrong
    store.set_component_line(aid, key, "c1", "O 1s")
    c1 = store.fit_model(aid, key).by_id("c1")
    assert c1.line is None and not c1.doublet and c1.line_by_hand
    store.set_component_state(aid, key, "c1", "V5+")
    assert store.fit_model(aid, key).by_id("c1").line is None
    warn = store.line_warnings(aid, key)
    assert warn == ["O 1s #1: V5+ is a V 2p state in your library but sits on O 1s (a singlet): set its Line to V 2p"]
    with pytest.raises(XpsStoreError, match="O 1s is an s level"):
        store.set_component_kind(aid, key, "c2", "doublet")


def test_library_editor_grouped_by_line(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    store.save_state_names([StateName("C-C", line="C 1s", be_eV=284.8, source="synthetic"), *MIXED_LIB, StateName("plain")])
    aid, _key = mixed_sample(store, "B23_mixed_01")
    sec = _open_fit(app, aid)
    fs = sec.fit_step
    fs.states_btn.clicks += 1
    t = fs.state_table
    assert t.groupby == ["Line", "Group"] and list(t.value["Name"]) == ["Lattice O", "OH", "V5+", "C-C", "plain"]  # this region's lines first


def _far_template(store: XpsStore) -> str:
    t = store.fit_template(TEMPLATE)
    far = replace(t, name="far states", states=[
        *t.states,
        TemplateState("Far O", be_eV=545.0),  # outside the measured window (507–540 eV calibrated)
        TemplateState("Linked O", be_eV=533.0, center_link="Far O", center_offset=-12.0, window_eV=0.3),  # its anchor is left out
    ])  # fmt: skip
    store._write_templates([*store.list_fit_templates(), far])
    return far.name


def test_template_lists_every_state_left_out_and_not_measured_is_a_gap(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    src, skey = mixed_sample(store, "B23_mixed_01")
    store.seed_states(src, skey, 0.3)
    store.save_fit_template(src, skey, TEMPLATE)
    name = _far_template(store)
    tid, tkey = mixed_sample(store, "B23_mixed_02")
    rows = store.apply_template(name, [tid], prune=False)
    left = {d["state"]: d for d in rows[0]["left_out"]}
    assert left["Far O"]["kind"] == "not_measured" and "outside the measured BE range (507.0–540.0 eV): not measured" in left["Far O"]["reason"]
    assert left["Linked O"]["kind"] == "anchor_missing" and "anchor missing: Far O" in left["Linked O"]["reason"]
    assert "Far O" in store.not_measured(tid, tkey) and "Far O" not in store.not_detected(tid, tkey)
    # the result table names them with the reason
    from kabal.ui.xps_fit_templates import FitTemplateBox

    html_ = FitTemplateBox.result_html(name, rows)
    assert "Not seeded (why)" in html_ and "Far O: outside the measured BE range" in html_
    # Compare: a gap, never n.d.
    from kabal.ui.xps_compare_render import figure_shares

    fig, _notes = figure_shares(store, {"samples": [tid], "line": "O 1s"}, {"chart": "bars", "missing": "nd"})
    assert "Far O" not in [t.name for t in fig.data]  # no sample has it: not a state of the chart
    # outside the fit / background range (measured, but not fitted): its own reason
    store2_id, k2 = mixed_sample(store, "B23_mixed_03")
    from kabal.core.xps.background import BackgroundSpec

    # a linear background over 519.0–537.4 eV as measured (521.5–539.9 eV calibrated): V5+ (517.2 eV) is measured but not in the range
    store.set_background(store2_id, k2, BackgroundSpec(method="linear", lo_eV=519.0, hi_eV=537.4, avg_points=20))
    rows = store.apply_template(TEMPLATE, [store2_id], prune=False)
    assert rows[0]["ok"], rows[0]["reason"]
    left = {d["state"]: d for d in rows[0]["left_out"]}
    assert left["V5+"]["kind"] == "outside_range" and "outside the fit/background range 521." in left["V5+"]["reason"]
    assert "V5+" not in store.not_measured(store2_id, k2)


def test_compare_lists_v2p_inside_the_o1s_window_and_prefers_an_own_region(app: KabalApp) -> None:  # noqa: F811
    from kabal.ui.xps_compare_render import figure_shares, line_counts, line_source

    store = _store(app)
    aid, key = mixed_sample(store, "B23_mixed_01")
    store.seed_states(aid, key, 0.3)
    assert dict(line_counts(store, [aid]))["V 2p"] == 1  # a: from the components' lines
    region, inner, note, why = line_source(store, store.require_entry(aid), "V 2p")
    assert region.key == key and inner == "V 2p" and "inside the O 1s window" in note and why == ""
    fig, notes = figure_shares(store, {"samples": [aid], "line": "V 2p"}, {"chart": "bars"})
    assert [t.name for t in fig.data] == ["V5+"] and fig.data[0].y[0] == pytest.approx(100.0)
    assert any("inside the O 1s window" in n for n in notes)
