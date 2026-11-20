"""2026-11-20 (item 5): the user's short state words (Disc / Dis / Dist / Chg / Chrg / Cha), "<state> To <state>" (the final direction
wins), a ratio written with a colon (1:1M), a composition in front of the batch, a potential with a space before the V; and "Re-read
filename metadata" filling state and composition from such names. The names are the user's."""

from __future__ import annotations

import pytest

from kabal.core.filename_tokens import parse_material, parse_state, state_word
from kabal.core.xrd.filename import parse_xrd_filename
from tests.test_composition_library import project  # noqa: F401  (fixture)
from tests.test_xrd_compare import _scan

USER_NAMES = {
    "V2S3LI2S_ 1:1M Dis To Cha 1.65 V": ("charged", "1-1M V2S3-Li2S", 1.65),
    "V2S3LI2S_ 1:1M Dist To Cha 0.80 V": ("charged", "1-1M V2S3-Li2S", 0.80),
    "V2S3LI2S 1:1M Dis 0.50 V": ("discharged", "1-1M V2S3-Li2S", 0.50),
    "2026_11_16_RC_TiS2Only_B25_Disc_0p50V": ("discharged", "TiS2 only", 0.50),
}


@pytest.mark.parametrize("word,state", [
    ("Disc", "discharged"), ("DIS", "discharged"), ("dist", "discharged"), ("Chg", "charged"), ("CHRG", "charged"), ("cha", "charged"),
    ("Dischargeat", "discharged"), ("Charged", "charged"), ("Dissolved", None), ("Chain", None), ("Distance", None), ("Change", None),
])  # fmt: skip
def test_short_state_words_are_whole_words_only(word: str, state: str | None) -> None:
    assert state_word(word) == state


@pytest.mark.parametrize("name", list(USER_NAMES))
def test_the_users_names(name: str) -> None:
    state, composition, potential = USER_NAMES[name]
    tok = parse_xrd_filename(name + ".raw")
    assert (tok.state, tok.composition) == (state, composition)
    assert tok.potential_V == pytest.approx(potential)


def test_the_final_direction_wins_only_after_to() -> None:
    assert parse_state("V2S3 Dis To Cha 1.65 V") == "charged"
    assert parse_state("V2S3 Cha To Dis 0.10 V") == "discharged"
    assert parse_state("V2S3 Dis 0.50 V Cha") == "discharged"  # no "To": the first state word, as before
    assert parse_state("2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V") == "discharged"
    assert parse_material("2026_11_16_RC_TiS2Only_B25_Disc").composition == "TiS2 only"  # in front of the batch
    assert parse_material("2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V").composition == "1-1M V2S3-Li2S"  # unchanged


def test_reread_filename_metadata_fills_state_and_composition(project) -> None:  # noqa: F811
    _cat, st = project
    ids = []
    for i, name in enumerate(USER_NAMES):
        s = st.add_scan(_scan(name, 28.4 + 0.1 * i, i + 1))
        st._con.execute("UPDATE xrd_scans SET source_filename = ? WHERE scan_id = ?", [name + ".raw", s.scan_id])
        ids.append(s.scan_id)
    changes = st.filename_changes(ids)
    st.apply_filename_changes([ch for ch in changes if not ch.locked])
    for sid, (state, composition, _pot) in zip(ids, USER_NAMES.values(), strict=True):
        scan = st.require_scan(sid)
        assert scan.meta.get("state") == state and scan.composition == composition, (scan.name, scan.meta.get("state"), scan.composition)
        assert {"state", "composition"} <= set(scan.unconfirmed_tokens)  # amber until confirmed
