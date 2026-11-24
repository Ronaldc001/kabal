"""Round 1124: XPS step ③ usability, without a browser.

1 a doublet-table edit reaches the doublets that exist (ask: this sample / all samples; the fits become outdated);
2 the centre range of a free centre is editable in the details panel (Min / Max or ± a half-width);
3 messages by severity: problems shown once each, cosmetic notes folded into "Notes (n)";
4 fit templates: Rename and Delete (fits already made never change);
5 the chemical-state library: (name, line) is the only uniqueness, an optional Group, grouped editor with a filter, grouped seed
  checklist with All / None per group, LaTeX pasted into a name removed once with a warning;
6 the toolbar is one row of primary actions, the constraints are collapsed.
Data: the synthetic mixed O 1s + V 2p window of ``tests/test_xps_mixed_regions.py``.
"""

from __future__ import annotations

import pandas as pd
import pytest

from kabal.core.xps.doublets import DoubletDefault
from kabal.core.xps.states import StateName, clean_state_name, strip_latex, validate_state_names
from kabal.core.xps.warning_summary import dedupe, is_note, summarize
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from kabal.ui.xps_fit_step import FitStep
from tests.test_xps_mixed_regions import TEMPLATE, _open_fit, _store, mixed_sample
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)

# ---------------------------------------------------------------------------------------------------------------- 5: library


def test_two_entries_of_one_line_may_share_an_energy() -> None:
    rows = [
        StateName("V–O lattice", line="O 1s", be_eV=530.0, source="paper A", group="V"),
        StateName("TiO2 lattice O", line="O 1s", be_eV=530.0, source="paper B", group="Ti"),
    ]
    assert validate_state_names(rows) is None  # an energy is never a key


def test_an_energy_without_its_line_is_the_one_rejection_and_says_where_to_type_it() -> None:
    # the diagnosis of 2026-11-24: a Ti entry for O 1s at 530 eV was refused because its Line cell was empty
    why = validate_state_names([StateName("Ti–O", be_eV=530.0, source="paper")])
    assert why is not None and "Line column" in why and "530" in why
    assert validate_state_names([StateName("Ti–O", line="O 1s", be_eV=530.0, source="paper")]) is None


def test_uniqueness_is_name_and_line_not_group_or_energy() -> None:
    assert validate_state_names([StateName("A", line="O 1s"), StateName("A", line="V 2p")]) is None  # one name, two lines
    twice = [StateName("A", line="O 1s", group="V"), StateName("a", line="O 1s", group="Ti")]
    assert "twice" in (validate_state_names(twice) or "")


def test_group_is_stored_and_old_rows_have_none() -> None:
    s = StateName("TiO2", line="O 1s", be_eV=530.0, source="x", group="Ti")
    assert StateName.from_dict(s.to_dict()) == s
    old = StateName.from_dict({"name": "Li2S", "line": "S 2p", "be_eV": 160.0, "source": "y"})
    assert old is not None and old.group == ""


@pytest.mark.parametrize(
    ("typed", "plain"),
    [
        (r"$\text{TiO}_2$", "TiO2"),
        (r"$\mathrm{PS_4^{3-}}$", "PS4^3-"),
        (r"\text{Li}_{2}\text{S}", "Li2S"),
        ("TiO2", "TiO2"),
        ("Ti-O", "Ti-O"),
        ("PS4^3-", "PS4^3-"),
    ],
)
def test_latex_is_stripped_from_a_name(typed: str, plain: str) -> None:
    assert strip_latex(typed)[0] == plain and clean_state_name(typed) == plain
    assert strip_latex(typed)[1] is (typed != plain)


def test_library_saved_with_groups_and_latex_removed(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    saved = store.save_state_names([
        StateName(r"$\text{TiO}_2$ lattice", line="O 1s", be_eV=530.0, source="s", group=" Ti "),
        StateName("V–O lattice", line="O 1s", be_eV=530.0, source="s", group="V"),
    ])  # fmt: skip
    assert [(r.name, r.group) for r in saved] == [("TiO2 lattice", "Ti"), ("V–O lattice", "V")]
    assert [(r.name, r.group) for r in store.list_state_names()] == [("TiO2 lattice", "Ti"), ("V–O lattice", "V")]


def _library_with_groups() -> list[StateName]:
    return [
        StateName("V–O lattice", line="O 1s", be_eV=530.0, source="s", group="V"),
        StateName("V–OH", line="O 1s", be_eV=531.8, source="s", group="V"),
        StateName("TiO2 lattice", line="O 1s", be_eV=530.0, source="s", group="Ti"),
        StateName("Plain", line="O 1s", be_eV=533.0, source="s"),
        StateName("V5+", line="V 2p3/2", be_eV=517.2, source="s", group="V"),
    ]


def test_editor_is_grouped_by_line_then_group_with_a_filter(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(_library_with_groups())
    aid, _key = mixed_sample(store, "B23_mixed_01")
    fs = _open_fit(app, aid).fit_step
    fs.states_btn.clicks += 1
    t = fs.state_table
    assert t.groupby == ["Line", "Group"] and list(t.value.columns)[:3] == ["Name", "Line", "Group"]
    # inside a line: the named groups alphabetically, rows without a group last
    o1s = t.value[t.value["Line"] == "O 1s"]
    assert list(o1s["Group"]) == ["Ti", "V", "V", ""]
    # filter: name, line, group or source contains the text
    assert list(FitStep._state_filter(t.value, "tio2")["Name"]) == ["TiO2 lattice"]
    assert list(FitStep._state_filter(t.value, "V 2p")["Name"]) == ["V5+"]
    assert len(FitStep._state_filter(t.value, "")) == 5
    # the table value stays complete while a filter is set: Save never loses a hidden row
    fs.state_filter.value = "ti"
    assert len(fs.table_states()) == 5


def test_save_warns_once_when_latex_was_pasted(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid, _key = mixed_sample(store, "B23_mixed_01")
    fs = _open_fit(app, aid).fit_step
    fs.states_btn.clicks += 1
    cols = ["Name", "Line", "Group", "BE (eV)", "Source", "Note"]
    fs.state_table.value = pd.DataFrame(
        [[r"$\text{TiO}_2$", "O 1s", "Ti", "530", "paper", ""], ["Ti-O", "O 1s", "Ti", "531", "paper", ""]], columns=cols, dtype=object
    )
    fs.state_save.clicks += 1
    assert [s.name for s in store.list_state_names()] == ["TiO2", "Ti-O"]
    assert len(fs.latex_names) == 1 and "TiO2" in fs.latex_names[0]


def test_seed_checklist_is_grouped_with_all_none_per_group(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(_library_with_groups())
    aid, _key = mixed_sample(store, "B23_mixed_01")
    fs = _open_fit(app, aid).fit_step
    fs._fill_seed_choice()
    pick = fs.seed_choose
    assert pick.group_of  # V and Ti groups known
    names = {v: g for v, g in pick.group_of.items()}
    assert {names[k] for k in names if k.endswith(("lattice", "OH"))} == {"V", "Ti"}
    heads = [o for o in pick.groups.objects if "kabal-xps-fit-group-head" in (getattr(o, "css_classes", None) or [])]
    assert len(heads) >= 3  # Ti, V (O 1s) and the group-less entries, then V 2p
    everything = list(pick.options.values())
    assert set(pick.value) == set(everything)  # all ticked by default

    def head_buttons(title: str):
        for h in heads:
            if title in h.objects[0].object:
                return h.objects[1], h.objects[2]
        raise AssertionError(title)

    # "None" of group Ti leaves V's states ticked; "All" brings it back; Ti alone is seedable
    head_buttons("Ti")[1].clicks += 1
    assert not any(pick.group_of.get(v) == "Ti" for v in pick.value)
    assert any(pick.group_of.get(v) == "V" for v in pick.value)
    pick.value = [v for v in everything if pick.group_of.get(v) == "Ti"]
    assert fs._chosen() == [v for v in everything if pick.group_of.get(v) == "Ti"]
    head_buttons("Ti")[0].clicks += 1
    assert set(pick.value) >= {v for v in everything if pick.group_of.get(v) == "Ti"}


# ---------------------------------------------------------------------------------------------------------------- 3: messages


def test_notes_and_problems_are_told_apart() -> None:
    note = "P-P: the library's partner entry implies a splitting of 1.30 eV; the doublet table has 1.18 eV"
    assert is_note(note) and is_note("Entries without a sub-level are taken as the main peak (2p3/2): P-P")
    assert is_note("V5+ (V 2p1/2): not a sub-level of V 2p; left out")
    for problem in ("Lattice O is at its bound (0.62).", "V5+: area below 1σ of itself (not significant).",
                    "S 2p #1 went to 0: the component may not be needed.", "not calibrated"):  # fmt: skip
        assert not is_note(problem)  # anything else is a problem: a new warning is never hidden by accident


def test_repeated_messages_are_merged() -> None:
    assert dedupe(["A is at its bound.", "a is at its bound", "B went to 0."]) == ["A is at its bound (×2)", "B went to 0."]
    s = summarize(["X went to 0.", "X went to 0.", "the library's partner entry differs", "the library's partner entry differs "])
    assert s.problems == ["X went to 0 (×2)"] and s.notes == ["the library's partner entry differs (×2)"]
    assert (s.n_problems, s.n_notes) == (1, 1)


def test_step3_shows_problems_and_folds_notes(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    aid, _key = mixed_sample(store, "B23_mixed_01")
    fs = _open_fit(app, aid).fit_step
    assert not fs.notes_card.visible  # nothing to say yet
    fs._seed_items = [("note", "Entries without a sub-level are taken as the main peak (p3/2): Z"),
                      ("warn", "Z: the library's partner entry implies a splitting of 1.3 eV; the doublet table has 1.18 eV")]  # fmt: skip
    fs._fit_notes = ["Z: the library's partner entry implies a splitting of 1.3 eV; the doublet table has 1.18 eV"]
    fs._render_notes()
    assert fs.notes_card.visible and fs.notes_card.collapsed and fs.notes_card.title == "Notes (2)"  # the repeat is one line, (×2)
    assert "(×2)" in fs.seed_note.object
    # a real problem stays under the Fit quality card, once, and the verdict counts only problems
    fs._fill_metrics("test")
    assert "partner entry" not in fs.warn_line.object


# ---------------------------------------------------------------------------------------------------------------- 4: templates


def _with_template(app: KabalApp):  # noqa: F811
    store = _store(app)
    src, skey = mixed_sample(store, "B23_mixed_01")
    store.seed_states(src, skey, 0.3)
    store.save_fit_template(src, skey, TEMPLATE)
    sec = _open_fit(app, src)
    sec.fit_step.templates.refresh()
    return store, src, skey, sec.fit_step


def test_rename_a_template_keeps_fits_and_checks_the_name(app: KabalApp) -> None:  # noqa: F811
    store, src, skey, fs = _with_template(app)
    before = store.fit_model(src, skey).to_dict()
    box = fs.templates
    assert box.select.value == TEMPLATE
    box.rename_btn.clicks += 1
    assert box.manage.visible and box.rename_input.value == TEMPLATE and box.rename_ok.visible and not box.delete_ok.visible
    box.rename_input.value = "O 1s, V and OH"
    box.rename_ok.clicks += 1
    assert [t.name for t in store.list_fit_templates()] == ["O 1s, V and OH"] and box.select.value == "O 1s, V and OH"
    assert not box.manage.visible and store.fit_model(src, skey).to_dict() == before
    store.save_fit_template(src, skey, "other")
    with pytest.raises(XpsStoreError, match="exists already"):
        store.rename_fit_template("other", "o 1s, v and oh")
    with pytest.raises(XpsStoreError, match="No fit template"):
        store.rename_fit_template("missing", "x")


def test_delete_a_template_asks_and_never_changes_fits(app: KabalApp) -> None:  # noqa: F811
    store, src, skey, fs = _with_template(app)
    before = store.fit_record(src, skey)
    box = fs.templates
    box.delete_btn.clicks += 1
    assert box.manage.visible and box.delete_ok.visible and not box.rename_ok.visible and "Delete the template" in box.manage_text.object
    assert len(store.list_fit_templates()) == 1  # nothing deleted before the confirm
    box.manage_cancel.clicks += 1
    assert not box.manage.visible and len(store.list_fit_templates()) == 1
    box.delete_btn.clicks += 1
    box.delete_ok.clicks += 1
    assert store.list_fit_templates() == [] and box.select.value is None and not box.manage.visible
    assert store.fit_record(src, skey) == before


# ---------------------------------------------------------------------------------------------------------------- 2: centre range


def _component(store: XpsStore, src: str, skey: str, name: str):
    return next(c for c in store.fit_model(src, skey).components if c.name == name)


def test_centre_range_is_editable_in_the_details_panel(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    src, skey = mixed_sample(store, "B23_mixed_01")
    store.seed_states(src, skey, 0.3)
    fs = _open_fit(app, src).fit_step
    comp = next(c for c in store.fit_model(src, skey).components if c.state == "Lattice O")
    shift = fs._shift()
    fs.selected = comp.cid
    fs._fill_details()
    assert fs.center_range_row.visible
    assert float(fs.center_win.value) == pytest.approx(0.3, abs=1e-3)  # seeded ± 0.3 eV
    assert float(fs.center_lo.value) == pytest.approx(comp.center_min + shift, abs=1e-3)
    # Min / Max typed on the axis shown (calibrated) are stored on the fit's axis
    fs.center_lo.value, fs.center_hi.value = "529.6", "530.4"
    c = store.fit_model(src, skey).by_id(comp.cid)
    assert c.center_min == pytest.approx(529.6 - shift) and c.center_max == pytest.approx(530.4 - shift)
    assert float(fs.center_win.value) == pytest.approx(0.4, abs=1e-3)
    # ± window: the same bound as the table's "± eV"
    fs.center_win.value = "0.2"
    c = store.fit_model(src, skey).by_id(comp.cid)
    assert (c.center_max - c.center_min) / 2 == pytest.approx(0.2)
    # emptied = anywhere in the fit range
    fs.center_win.value = ""
    c = store.fit_model(src, skey).by_id(comp.cid)
    assert c.center_min is None and c.center_max is None
    # a typo says so and puts the stored values back; Min above Max is refused
    with pytest.raises(XpsStoreError, match="lower than Max"):
        store.set_center_bounds(src, skey, comp.cid, 531.0 - shift, 530.0 - shift)
    # a locked or linked centre has no range
    fs.center_mode.value = "locked"
    assert not fs.center_range_row.visible


# ---------------------------------------------------------------------------------------------------------------- 1: doublet table


def _doublet_row(fs: FitStep, line: str) -> int:
    t = fs.doublet_table.value
    return int(next(i for i, v in enumerate(t["Line"]) if str(v).replace(" ", "").casefold() == line.replace(" ", "").casefold()))


def test_a_doublet_table_edit_reaches_existing_doublets(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    a, ka = mixed_sample(store, "B23_mixed_01")
    b, kb = mixed_sample(store, "B23_mixed_02")
    for aid, key in ((a, ka), (b, kb)):
        store.seed_states(aid, key, 0.3)
    v_a = _component(store, a, ka, next(c.name for c in store.fit_model(a, ka).components if c.doublet))
    old = v_a.splitting
    old_b = next(c for c in store.fit_model(b, kb).components if c.doublet).splitting
    assert old == pytest.approx(7.4, abs=0.2)
    fs = _open_fit(app, a).fit_step
    fs.doublets_btn.clicks += 1
    row = _doublet_row(fs, "V 2p")
    t = fs.doublet_table.value.copy()
    t.at[row, "Splitting"] = 7.6
    t.at[row, "Min (eV)"] = None
    t.at[row, "Max (eV)"] = None
    fs.doublet_table.value = t
    fs.doublet_save.clicks += 1
    # saved, and asked: 1 doublet in this sample, 2 in all
    assert store.line_doublet("V 2p").splitting_eV == 7.6
    assert fs.doublet_ask.visible and "2 existing doublets" in fs.doublet_ask_text.object
    assert list(fs.doublet_scope.options) == ["This sample (1)", "All samples (2)"]
    assert next(c for c in store.fit_model(a, ka).components if c.doublet).splitting == pytest.approx(old)  # nothing moved yet
    fs.doublet_scope.value = "this"
    fs.doublet_apply.clicks += 1
    assert not fs.doublet_ask.visible
    ca = next(c for c in store.fit_model(a, ka).components if c.doublet)
    cb = next(c for c in store.fit_model(b, kb).components if c.doublet)
    assert ca.splitting == pytest.approx(7.6) and cb.splitting == pytest.approx(old_b)  # this sample only
    assert store.fit_record(a, ka)[2]  # outdated (a stored result is stale until Fit)
    # the other sample follows on "all samples"
    n = store.apply_doublet_update(["V 2p"], a, all_samples=True)
    assert n == 2 and next(c for c in store.fit_model(b, kb).components if c.doublet).splitting == pytest.approx(7.6)


def test_unchanged_rows_and_unused_lines_do_not_ask(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    a, ka = mixed_sample(store, "B23_mixed_01")
    store.seed_states(a, ka, 0.3)
    rows = store.list_line_defaults()
    assert store.changed_doublet_lines(rows, rows) == []
    changed = [DoubletDefault(**{**d.to_dict(), "splitting_eV": d.splitting_eV + 0.1}) if d.line.startswith("Ti") else d for d in rows]
    diff = store.changed_doublet_lines(rows, changed)
    assert [d.line for d in diff] == [d.line for d in rows if d.line.startswith("Ti")]
    assert store.doublet_update_plan(diff, a) == []  # no Ti doublet exists: nothing to ask


# ---------------------------------------------------------------------------------------------------------------- 6: layout


def test_toolbar_is_one_row_of_primary_actions_and_constraints_are_collapsed(app: KabalApp) -> None:  # noqa: F811
    store = _store(app)
    aid, _key = mixed_sample(store, "B23_mixed_01")
    fs = _open_fit(app, aid).fit_step
    primary, quiet = fs.toolbar.objects[0].objects, fs.toolbar.objects[1].objects[0].objects
    assert [w.name for w in primary] == ["Fit", "Detect peaks", "Seed from chemical states", "+ Add", "Place peak", "⋯"]
    assert fs.weak in quiet and fs.doublets_btn in quiet and fs.states_btn in quiet and fs.constraints_btn in quiet
    assert fs.advanced_card.collapsed and fs.advanced_card.title == "Advanced constraints"
    assert fs.quality.collapsed and fs.notes_card.collapsed  # fit statistics and notes closed by default
    assert not fs.show_constraints  # the table's constraint columns hidden
