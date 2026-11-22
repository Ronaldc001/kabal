"""Round 1122c, part 1: the chemical-state library matched to a region's line (case, spaces and spin-orbit suffix ignored), partner
(1/2) entries, the energy fallback (asked, never silent) and the "no entry" message. Synthetic files with known answers."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.calibration import Calibration
from kabal.core.xps.doublets import FACTORY_DEFAULTS, doublet_for
from kabal.core.xps.fit import Component, FitModel
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.line_match import (
    element_of,
    energy_candidates,
    line_base,
    match_library,
    no_match_message,
    parse_line,
    same_line,
)
from kabal.core.xps.state_seed import centre_warnings, library_rows, seed_model
from kabal.core.xps.states import StateName, suggest_states
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian

# ---------------------------------------------------------------------------------------------------------------- names


@pytest.mark.parametrize("text", ["P 2p3/2", "P 2p 3/2", "P2p3/2", "p 2p", "P 2p", "P 2p1/2", "P2P", " P  2p_{3/2} ", "P 2p (2)"])
def test_p2p_variants_all_match_line_p2p(text: str) -> None:
    assert same_line(text, "P 2p") and line_base(text) == "P 2p"


@pytest.mark.parametrize(
    ("text", "base", "j2"),
    [
        ("S 2p3/2", "S 2p", 3), ("cl 2p 1/2", "Cl 2p", 1), ("Ti2p3/2", "Ti 2p", 3), ("V 2p3", "V 2p", 3), ("v 2p 1/2", "V 2p", 1),
        ("Mo 3d5/2", "Mo 3d", 5), ("mo3d 3/2", "Mo 3d", 3), ("Au 4f7/2", "Au 4f", 7), ("Au 4f 5/2", "Au 4f", 5), ("C 1s", "C 1s", None),
    ],
)  # fmt: skip
def test_parse_line_other_lines(text: str, base: str, j2: int | None) -> None:
    k = parse_line(text)
    assert k is not None and k.base == base and k.j2 == j2


def test_lines_of_other_elements_or_orbitals_never_match() -> None:
    assert not same_line("Si 2p", "S 2p") and not same_line("si2p", "s 2p") and not same_line("P 2s", "P 2p")
    assert parse_line("Survey") is None and parse_line("Phosphorus") is None
    assert element_of("p 2p3/2") == "P" and element_of("Phosphorus") is None and element_of("ti 2p") == "Ti"
    assert parse_line("Mo 3d5/2").level == "main" and parse_line("Mo 3d3/2").level == "partner"
    assert parse_line("Au 4f7/2").level == "main" and parse_line("Au 4f5/2").level == "partner"
    assert parse_line("P 2p").level == "untagged" and parse_line("P 2p5/2").level == "other"


# ---------------------------------------------------------------------------------------------------------------- spin-orbit

P_SPLIT = 0.86  # the factory doublet table's P 2p


def test_main_and_partner_entries_make_one_state_centred_on_the_main() -> None:
    rows = [
        StateName("PS4 3-", line="P 2p3/2", be_eV=132.0, source="paper A"),
        StateName("PS4 3-", line="P 2p1/2", be_eV=132.87, source="paper A"),  # implied 0.87: within 0.1 of 0.86
        StateName("P2S7 4-", line="P2p 3/2", be_eV=132.9, source="paper B"),
        StateName("P2S7 4-", line="p 2p 1/2", be_eV=133.2, source="paper B"),  # implied 0.30: differs by 0.56
        StateName("Li3P", line="P 2p", be_eV=126.5, source="paper C"),  # untagged
        StateName("Li2S", line="S 2p3/2", be_eV=160.0, source="x"),  # another line
    ]
    m = match_library("P 2p", rows, P_SPLIT)
    assert [(s.name, s.be_eV, s.origin) for s in m.states] == [("PS4 3-", 132.0, "main"), ("P2S7 4-", 132.9, "main"),
                                                               ("Li3P", 126.5, "untagged")]  # fmt: skip
    assert m.states[0].implied_splitting_eV == pytest.approx(0.87) and m.states[0].partner_be_eV == 132.87
    assert any("implied splitting 0.87 eV (doublet table 0.86 eV)" in n for n in m.notes)
    assert m.warnings == [("P2S7 4-: the library's partner entry implies a splitting of 0.30 eV; the doublet table has 0.86 eV "
                           "(differ by 0.56 eV > 0.1 eV)")]  # fmt: skip
    assert m.notes[0] == "Entries without a sub-level are taken as the main peak (2p3/2): Li3P"


def test_lone_partner_entry_seeds_the_doublet_and_says_so() -> None:
    rows = [StateName("Red P", line="P 2p1/2", be_eV=131.0, source="s")]
    m = match_library("P 2p", rows, P_SPLIT)
    assert [(s.name, s.origin) for s in m.states] == [("Red P", "partner")] and m.states[0].be_eV == pytest.approx(130.14)
    assert m.notes == ["Red P: only a 2p1/2 entry (131 eV); the doublet is seeded with its 2p3/2 at 131 − 0.86 = 130.14 eV"]
    alone = match_library("P 2p", rows, None)  # no doublet in the table: cannot be converted
    assert alone.states == [] and "no doublet for P 2p in the doublet table; left out" in alone.notes[0]


def test_d_and_f_lines_use_their_own_main_level() -> None:
    rows = [StateName("MoS2", line="Mo 3d5/2", be_eV=229.0, source="s"), StateName("MoS2", line="Mo 3d3/2", be_eV=232.15, source="s"),
            StateName("Au", line="au 4f 7/2", be_eV=84.0, source="s")]  # fmt: skip
    mo = match_library("Mo 3d", rows, 3.15)
    assert [(s.name, s.be_eV) for s in mo.states] == [("MoS2", 229.0)] and not mo.warnings
    assert "centred on its 3d5/2 entry (229 eV); its 3d3/2 entry (232.15 eV) is the partner" in mo.notes[0]
    assert [(s.name, s.be_eV) for s in match_library("Au 4f", rows).states] == [("Au", 84.0)]


def test_fitted_splitting_range_is_compared_to_its_bounds() -> None:
    ti = doublet_for("Ti 2p", FACTORY_DEFAULTS)
    rows = [StateName("TiO2", line="Ti 2p3/2", be_eV=458.8, source="s"), StateName("TiO2", line="Ti 2p1/2", be_eV=464.5, source="s")]
    assert match_library("Ti 2p", rows, ti.splitting_eV, ti.splitting_min, ti.splitting_max).warnings == []  # 5.7 inside 5.7–6.1
    rows[1] = StateName("TiO2", line="Ti 2p1/2", be_eV=465.5, source="s")  # 6.7
    assert "outside the doublet table's 5.7–6.1 eV" in match_library("Ti 2p", rows, ti.splitting_eV, ti.splitting_min, ti.splitting_max).warnings[0]


# ---------------------------------------------------------------------------------------------------------------- fallback, message


def test_energy_fallback_lists_same_element_entries_in_range_only() -> None:
    rows = [
        StateName("odd", line="P 2s", be_eV=131.0, source="s"),  # same element, other orbital, in range
        StateName("far", line="P 2s", be_eV=190.0, source="s"),  # out of range
        StateName("S thing", line="S 2p", be_eV=131.5, source="s"),  # another element, in range: never
        StateName("free", line="P", be_eV=132.0, source="s"),  # free text starting with the symbol
    ]
    assert match_library("P 2p", rows, P_SPLIT).states == []
    assert [r.name for r in energy_candidates("P 2p", rows, 125.0, 140.0)] == ["odd", "free"]


def test_no_match_message_names_the_line_and_the_closest_library_lines() -> None:
    rows = [StateName("a", line="P 2s", be_eV=190.0, source="s"), StateName("b", line="S 2p3/2", be_eV=160.0, source="s")]
    msg = no_match_message("P 2p", rows)
    assert "has no P 2p entry" in msg and "looked for line 'P 2p'" in msg and "'P 2s'" in msg and "'S 2p3/2'" in msg


def test_seed_model_suggestions_and_centre_check_with_tagged_entries() -> None:
    e = np.linspace(125.0, 140.0, 151)
    y = np.exp(-0.5 * ((e - 130.0) / 0.5) ** 2) * 1000.0
    rows = [StateName("PS4 3-", line="P 2p3/2", be_eV=132.0, source="s"), StateName("PS4 3-", line="P 2p1/2", be_eV=132.86, source="s")]
    d = doublet_for("P 2p", FACTORY_DEFAULTS)
    seeded = seed_model(e, y, "P 2p", rows, 2.0, d, 0.3)
    assert [(c.name, c.doublet, round(c.center, 6)) for c in seeded.model.components] == [("PS4 3-", True, 130.0)]  # one doublet
    assert library_rows("P 2p", rows) == rows
    assert [s.name for s in suggest_states("P 2p", 132.1, rows, splitting_eV=0.86)] == ["PS4 3-"]
    far = FitModel([Component("a", "x", 131.0, 1.0, state="PS4 3-")])
    assert centre_warnings(far, "P 2p", rows, 0.0, 0.3, d) == ["x: named PS4 3- but centred 1.0 eV away from its library energy (132 eV)"]


# ---------------------------------------------------------------------------------------------------------------- the store / UI


def _p2p_sample(store: XpsStore, name: str = "B22_prist_01") -> tuple[str, str]:
    """C 1s at 282.3 eV (calibrated to 284.8: shift +2.5) and a P 2p doublet (2p3/2 at 129.5 eV as measured, 2p1/2 at + 0.86)."""
    be_c, be_p = axis(296.0, -0.1, 201), axis(140.0, -0.1, 201)
    p = gaussian(be_p, 129.5, 0.5, 4000) + gaussian(be_p, 130.36, 0.5, 2000)
    data = build_phi([Region("C1s", 6, 296.0, -0.1, 1000 + gaussian(be_c, 282.3, 1.2, 2e4)), Region("P2p", 15, 140.0, -0.1, 300 + p)],
                     position_name=name)  # fmt: skip
    aid = store.add_acquisition(parse_phi_bytes(data, f"{name}.spe"), data, batch="B22", state="pristine").acq_id
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    return aid, next(r.key for r in store.sample_regions(aid) if r.line == "P 2p")


def test_store_seeds_p2p_from_p2p3_2_entries(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid, key = _p2p_sample(store)
    store.save_state_names([
        StateName("PS4 3-", line="P 2p3/2", be_eV=132.0, source="paper"), StateName("PS4 3-", line="P 2p1/2", be_eV=132.86, source="paper"),
        StateName("P-P", line="P2p 3/2", be_eV=133.5, source="paper"),
    ])  # fmt: skip
    out = store.seed_states(aid, key, 0.3)
    model = store.fit_model(aid, key)
    assert [c.name for c in model.components] == ["PS4 3-", "P-P"] and all(c.doublet for c in model.components)
    assert model.components[0].center + 2.5 == pytest.approx(132.0, abs=0.05)
    assert any("implied splitting 0.86 eV" in n for n in out.notes) and out.warnings == []
    only = store.seed_states(aid, key, 0.3, chosen=["P-P"])  # "Choose chemical states"
    assert [c.name for c in store.fit_model(aid, key).components] == ["P-P"] and only.result is not None
    with pytest.raises(XpsStoreError, match="Tick at least one"):
        store.seed_states(aid, key, 0.3, chosen=[])


def test_store_no_match_raises_with_names_and_energy_fallback_on_request(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid, key = _p2p_sample(store)
    store.save_state_names([StateName("odd", line="P 2s", be_eV=132.0, source="s"), StateName("Li2S", line="S 2p", be_eV=131.0, source="s")])
    plan = store.seed_plan(aid, key)
    assert [r.name for r in plan["fallback"]] == ["odd"]  # the S 2p entry in range is another element: never offered
    with pytest.raises(XpsStoreError, match=r"no P 2p entry.*'P 2s'"):
        store.seed_states(aid, key, 0.3)
    out = store.seed_states(aid, key, 0.3, by_energy=True)
    assert [c.name for c in store.fit_model(aid, key).components] == ["odd"]
    assert out.notes == ["Matched by energy (you chose it): odd (P 2s, 132 eV)"]


def test_fit_step_checklist_and_fallback_prompt(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid, key = _p2p_sample(store)
    store.save_state_names([StateName("PS4 3-", line="P 2p3/2", be_eV=132.0, source="s"), StateName("P-P", line="p 2p", be_eV=133.5, source="s")])
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.select_region_label("P 2p")
    sec.steps.value = "③ Fit"
    sec._draw()
    fs = sec.fit_step
    assert fs.seed_choose_box.visible and list(fs.seed_choose.options) == ["PS4 3-", "P-P"] and fs.seed_choose.value == ["PS4 3-", "P-P"]
    fs.seed_choose.value = ["PS4 3-"]
    fs.seed_btn.clicks += 1
    assert [c.name for c in store.fit_model(aid, key).components] == ["PS4 3-"]
    assert "taken as the main peak (2p3/2): P-P" in fs.seed_note.object
    assert fs.seed_choose.value == ["PS4 3-"]  # the choice is kept for this region
    store.clear_fit(aid, key)
    store.save_state_names([StateName("odd", line="P 2s", be_eV=132.0, source="s")])
    sec._draw()
    assert not fs.seed_choose_box.visible
    fs.seed_btn.clicks += 1
    assert fs.seed_fallback.visible and "Use these by energy?" in fs.seed_fallback_text.object and "odd (P 2s, 132 eV)" in fs.seed_fallback_text.object
    assert not store.fit_model(aid, key).components  # nothing used before the user says so
    fs.seed_fallback_use.clicks += 1
    assert not fs.seed_fallback.visible and [c.name for c in store.fit_model(aid, key).components] == ["odd"]
