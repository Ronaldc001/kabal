"""Batch from a file name (Phase 11g): it comes only from manual input or a ``B<number>`` token. The material text is no longer turned into a
batch (it is the *composition* now, see ``test_filename_tokens.py`` and ``test_composition_library.py``)."""

from __future__ import annotations

import pytest

from kabal.core.xrd.filename import batch_key, batch_state, match_batch, parse_xrd_filename


def test_the_b_number_token_is_the_batch() -> None:
    name = "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw"
    assert parse_xrd_filename(name).batch == "B21"
    assert batch_state(None, None, name) == ("B21", "filename")


def test_a_name_without_a_b_token_has_no_batch_the_material_text_is_not_one() -> None:
    for name in (
        "2026_10_05_V2S3-Li2S_1-1M_MIX_RC",
        "PSD7004_2026_10_06_LPSCL_RC.raw",
        "2026_10_27_LPSCL_3-4mSc_RC.raw",
        "PSD7002_V2S3-Mix.raw",
    ):
        assert parse_xrd_filename(name).batch is None
        assert batch_state(None, None, name) == ("", "none"), name


def test_spellings_of_one_batch_share_a_key_and_other_batches_do_not() -> None:
    same = ["V2S3LI2S-1-1M", "V2S3-LI2S_1-1M", "V2S3-Li2S_1-1M", "v2s3 li2s 1 1m"]
    assert {batch_key(s) for s in same} == {"v2s3li2s11m"}
    assert batch_key("LPSCL_3-4mSc") != batch_key("V2S3-Li2S_1-1M")
    assert match_batch("b21", ["B21", "B22"]) == "B21"
    assert match_batch("", ["B21"]) is None


def test_single_digit_month_and_day_still_find_the_date() -> None:
    assert parse_xrd_filename("2026_9_22_V2S3_RC.raw").date == "2026-09-22"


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


def test_reread_proposes_a_batch_only_from_a_b_token(store) -> None:
    st, _cat = store
    token = _add(st, "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine", 3)
    material = _add(st, "2026_10_05_V2S3-Li2S_1-1M_MIX_RC", 1)
    got = [c for c in st.filename_changes([token.scan_id, material.scan_id]) if c.field == "batch"]
    assert [(c.scan_id, c.proposed, c.kind) for c in got] == [(token.scan_id, "B21", "filename")]
    st.apply_filename_changes(got)
    scan = st.require_scan(token.scan_id)
    assert scan.batch == "B21" and scan.unconfirmed_tokens["batch"] == "B21"  # amber until confirmed
    assert st.pending_batch(scan) == ("B21", "filename")
    assert st.pending_batch(st.require_scan(material.scan_id)) == ("", "none")


def test_a_manual_batch_beats_the_token_and_reread_never_overwrites_it(store) -> None:
    st, _cat = store
    typed = _add(st, "PSD7010_2026_10_13_RC_B21_x_pristine", 4, batch="MyBatch")
    assert st.pending_batch(typed) == ("MyBatch", "manual")
    assert [c for c in st.filename_changes([typed.scan_id]) if c.field == "batch"] == []
    token = _add(st, "PSD7011_2026_10_13_RC_B22_x_pristine", 5)
    st.apply_filename_changes([c for c in st.filename_changes([token.scan_id]) if c.field == "batch"])
    st.update_scan(token.scan_id, batch="Mine")  # the user changes an amber one: it becomes manual at once
    assert st.pending_batch(st.require_scan(token.scan_id)) == ("Mine", "manual")
    assert [c for c in st.filename_changes([token.scan_id]) if c.field == "batch"] == []


def test_confirm_batches_stores_a_name_only_batch_as_the_users_and_leaves_manual_ones(store) -> None:
    st, _cat = store
    a = _add(st, "PSD7010_2026_10_13_RC_B21_x_pristine", 5)  # no stored batch: the Library shows the token's
    m = _add(st, "2026_10_06_LPSCL_RC", 6, batch="Manual")
    assert st.pending_batch(a) == ("B21", "filename") and not a.batch
    assert st.confirm_batches([a.scan_id, m.scan_id]) == 1  # only the amber one
    a2 = st.require_scan(a.scan_id)
    assert a2.batch == "B21" and st.pending_batch(a2)[1] == "manual"
    assert st.confirm_batches([a.scan_id]) == 0


def test_the_library_lists_a_scan_without_a_batch_token_under_no_batch(store) -> None:
    from kabal.ui.catalog_sidebar import CatalogSidebar, scan_batch

    st, cat = store
    a = _add(st, "2026_10_05_V2S3-Li2S_1-1M_MIX_RC", 7)
    b = _add(st, "PSD7010_2026_10_13_RC_B21_x_pristine", 8)
    sb = CatalogSidebar(catalog=cat)
    sb.rebuild_tree()
    assert scan_batch(a, cat.batch_names()) == "" and scan_batch(b, cat.batch_names()) == "B21"
    assert sb._batch_states[a.scan_id] == "none" and sb._batch_states[b.scan_id] == "filename"
