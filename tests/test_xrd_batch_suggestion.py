"""Batch from a file name: the B<number> convention wins; otherwise the material text after the date is *suggested* (normalised for matching,
never duplicating an existing batch). Names are the real ones of the project."""

from __future__ import annotations

import pytest

from kabal.core.xrd.filename import batch_key, match_batch, material_part, parse_xrd_filename, suggest_batch

REAL = {
    "2026_10_05_V2S3-Li2S_1-1M_MIX_RC": "V2S3-Li2S_1-1M",
    "PSD7004_2026_10_06_LPSCL_RC.raw": "LPSCL",
    "2026_10_27_LPSCL_3-4mSc_RC.raw": "LPSCL_3-4mSc",
}


@pytest.mark.parametrize(("name", "material"), REAL.items())
def test_the_material_text_is_what_follows_the_date_up_to_the_initials_or_state(name: str, material: str) -> None:
    assert material_part(name) == material
    assert suggest_batch(name) == material


def test_the_b_number_convention_wins_so_nothing_is_suggested() -> None:
    name = "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw"
    assert parse_xrd_filename(name).batch == "B21"
    assert suggest_batch(name) is None
    assert material_part(name) is None  # the initials come first: no material text before the B token


def test_no_date_no_suggestion() -> None:
    for name in ("PSD7002_V2S3-Mix.raw", "PSD7013_V2S3_reactivo.raw"):
        assert suggest_batch(name) is None


def test_the_four_spellings_of_one_batch_share_a_key_and_the_other_batch_does_not() -> None:
    same = ["V2S3LI2S-1-1M", "V2S3-LI2S_1-1M", "V2S3-Li2S_1-1M", "v2s3 li2s 1 1m"]
    assert {batch_key(s) for s in same} == {"v2s3li2s11m"}
    assert batch_key("LPSCL_3-4mSc") != batch_key("V2S3-Li2S_1-1M")
    assert batch_key("LPSCL") != batch_key("LPSCL_3-4mSc")  # a different batch, as in the 10-27 file


def test_a_suggestion_reuses_an_existing_spelling_instead_of_creating_a_duplicate() -> None:
    existing = ["B21", "V2S3LI2S-1-1M", "LPSCL"]
    assert match_batch("V2S3-Li2S_1-1M", existing) == "V2S3LI2S-1-1M"
    assert suggest_batch("2026_10_05_V2S3-Li2S_1-1M_MIX_RC", existing) == "V2S3LI2S-1-1M"
    assert suggest_batch("PSD7004_2026_10_06_LPSCL_RC.raw", existing) == "LPSCL"
    # the 10-27 name is a different batch: it does not match LPSCL, so its own text is suggested
    assert suggest_batch("2026_10_27_LPSCL_3-4mSc_RC.raw", existing) == "LPSCL_3-4mSc"
    assert match_batch("", existing) is None


def test_single_digit_month_and_day_still_find_the_date() -> None:
    assert parse_xrd_filename("2026_9_22_V2S3_RC.raw").date == "2026-09-22"
    assert material_part("2026_9_22_V2S3_RC.raw") == "V2S3"


# ------------------------------------------------------------------------------------------------ storage and the Library


@pytest.fixture()
def store(tmp_path):
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xrd import XrdStore

    db = ProjectDatabase.create_new(tmp_path / "bs.batdb")
    cat = CatalogManager(db)
    yield XrdStore(cat), cat
    db.close()


def _add(store, name: str, seed: int, **kw):
    from tests.test_xrd_compare import _scan

    return store.add_scan(_scan(name, 28.4, seed), **kw)


def test_reread_suggests_the_material_text_and_reuses_an_existing_spelling(store) -> None:
    st, cat = store
    cat.create_experiment(experiment_id="EXP-1", name="e", batch="V2S3LI2S-1-1M")  # an existing spelling of the same batch
    a = _add(st, "2026_10_05_V2S3-Li2S_1-1M_MIX_RC", 1)
    b = _add(st, "2026_10_27_LPSCL_3-4mSc_RC", 2)
    got = {c.scan_id: c for c in st.filename_changes([a.scan_id, b.scan_id]) if c.field == "batch"}
    assert got[a.scan_id].proposed == "V2S3LI2S-1-1M" and got[a.scan_id].kind == "suggested"
    assert got[b.scan_id].proposed == "LPSCL_3-4mSc"  # a different batch: its own text, no duplicate of the first
    st.apply_filename_changes(list(got.values()))
    scan = st.require_scan(a.scan_id)
    assert scan.batch == "V2S3LI2S-1-1M" and scan.unconfirmed_tokens["batch"] == "V2S3LI2S-1-1M"  # amber until confirmed
    assert st.pending_batch(scan) == ("V2S3LI2S-1-1M", "suggested")


def test_a_b_number_token_beats_the_suggestion_and_a_manual_batch_beats_both(store) -> None:
    st, _cat = store
    token = _add(st, "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine", 3)
    assert [(c.proposed, c.kind) for c in st.filename_changes([token.scan_id]) if c.field == "batch"] == [("B21", "filename")]
    typed = _add(st, "2026_10_05_V2S3-Li2S_1-1M_MIX_RC", 4, batch="MyBatch")  # typed / assigned: manual
    assert st.pending_batch(typed) == ("MyBatch", "manual")
    assert [c for c in st.filename_changes([typed.scan_id]) if c.field == "batch"] == []  # never overwritten by Re-read
    st.update_scan(token.scan_id, batch="Mine")  # the user changes an amber one: it becomes manual at once
    assert st.pending_batch(st.require_scan(token.scan_id)) == ("Mine", "manual")
    assert [c for c in st.filename_changes([token.scan_id]) if c.field == "batch"] == []


def test_confirm_batches_stores_a_name_only_batch_as_the_users_and_leaves_manual_ones(store) -> None:
    st, _cat = store
    a = _add(st, "2026_10_05_V2S3-Li2S_1-1M_MIX_RC", 5)  # no stored batch: the Library shows the suggestion
    m = _add(st, "2026_10_06_LPSCL_RC", 6, batch="Manual")
    assert st.pending_batch(a) == ("V2S3-Li2S_1-1M", "suggested") and not a.batch
    assert st.confirm_batches([a.scan_id, m.scan_id]) == 1  # only the amber one
    a2 = st.require_scan(a.scan_id)
    assert a2.batch == "V2S3-Li2S_1-1M" and st.pending_batch(a2)[1] == "manual"
    assert [c for c in st.filename_changes([a.scan_id]) if c.field == "batch"] == []  # confirmed: Re-read leaves it
    assert st.confirm_batches([a.scan_id]) == 0


def test_the_library_groups_scans_by_the_suggestion_with_an_amber_marker_and_the_bar_confirms_them(store) -> None:
    from kabal.ui import library_actions as la
    from kabal.ui.catalog_sidebar import CatalogSidebar

    st, cat = store
    a = _add(st, "2026_10_05_V2S3-Li2S_1-1M_MIX_RC", 7)
    b = _add(st, "2026_10_05_V2S3LI2S-1-1M_RC", 8)  # the same batch, another spelling
    sb = CatalogSidebar(catalog=cat)
    sb.rebuild_tree()
    assert sb._batch_states[a.scan_id] == "suggested" and sb._batch_states[b.scan_id] == "suggested"
    sb.toggle_scan_comparison(a.scan_id, True)
    assert la.apply_confirm_batches(cat, [], [a.scan_id]) == 1
    sb.rebuild_tree()
    assert sb._batch_states[a.scan_id] == "manual" and sb._batch_states[b.scan_id] == "suggested"
    # the second scan now matches the confirmed batch's spelling instead of making a second one
    assert st.pending_batch(st.require_scan(b.scan_id), cat.batch_names())[0] == "V2S3-Li2S_1-1M"


def test_two_spellings_of_one_new_batch_never_become_two_batches(store) -> None:
    from kabal.ui.catalog_sidebar import CatalogSidebar

    st, cat = store
    a = _add(st, "2026_10_05_V2S3-Li2S_1-1M_MIX_RC", 11)
    b = _add(st, "2026_10_05_V2S3LI2S-1-1M_RC", 12)
    c = _add(st, "2026_10_27_LPSCL_3-4mSc_RC", 13)
    # re-read for all: the first spelling met is proposed for both
    props = {x.scan_id: x.proposed for x in st.filename_changes([a.scan_id, b.scan_id, c.scan_id]) if x.field == "batch"}
    assert props[a.scan_id] == props[b.scan_id] == "V2S3-Li2S_1-1M" and props[c.scan_id] == "LPSCL_3-4mSc"
    # the Library lists them under one group
    sb = CatalogSidebar(catalog=cat)
    sb.rebuild_tree()
    from kabal.ui.catalog_sidebar import scan_batch

    names = {scan_batch(s, cat.batch_names()) for s in st.list_scans()}
    assert len(names) == 3  # two spellings + the other batch, merged by the sidebar's grouping key below
    from kabal.core.xrd.filename import batch_key

    assert len({batch_key(n) for n in names}) == 2
    # the bulk confirm stores one spelling for both
    assert st.confirm_batches([a.scan_id, b.scan_id, c.scan_id]) == 3
    stored = {st.require_scan(i).batch for i in (a.scan_id, b.scan_id)}
    assert stored == {"V2S3-Li2S_1-1M"}
