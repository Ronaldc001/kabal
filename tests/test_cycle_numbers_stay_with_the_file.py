"""Reference and excluded cycles are stored as FILE cycle numbers and shown renumbered (2026-11-18)."""

from __future__ import annotations

from dataclasses import replace

from kabal.core.analysis.rate import RateSettings, excluded_summary_cycles
from kabal.ui.retention_reference import set_stored_reference, stored_reference


class _Cat:
    def __init__(self) -> None:
        self.rs = RateSettings()

    def rate_settings(self, _eid: str) -> RateSettings:
        return self.rs

    def set_rate_settings(self, _eid: str, rs: RateSettings) -> None:
        self.rs = rs


def test_shown_numbers_follow_the_first_cycle() -> None:
    rs = RateSettings(excluded_cycles=(2, 7, 9), retention_ref_cycle=6, first_cycle=4)
    assert rs.shown_excluded() == (4, 6)  # file 2 is hidden; 7 → 4, 9 → 6
    assert rs.shown_reference() == 3
    assert RateSettings(retention_ref_cycle=3, first_cycle=4).shown_reference() is None  # hidden by the renumbering
    assert excluded_summary_cycles([], rs) == {4, 6}


def test_changing_n_keeps_the_same_physical_cycle() -> None:
    cat = _Cat()
    cat.rs = replace(cat.rs, first_cycle=3)
    set_stored_reference(cat, "e", 2, True)  # shown cycle 2 = file cycle 4
    assert cat.rs.retention_ref_cycle == 4
    assert stored_reference(cat, "e") == (2, True)
    cat.rs = replace(cat.rs, first_cycle=2)  # N changes: still the file's cycle 4
    assert stored_reference(cat, "e") == (3, True)
    cat.rs = replace(cat.rs, first_cycle=1)
    assert stored_reference(cat, "e") == (4, True)
    cat.rs = replace(cat.rs, first_cycle=6)  # now hidden: no stored reference, the suggestion applies
    assert stored_reference(cat, "e") == (None, False)
