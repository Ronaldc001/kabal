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


def spec_with_origin(ps, spec, kind):
    return ps.PlotSpec(kind=kind, experiments=spec.experiments, display=spec.display, analysis={**spec.analysis, "cycle_origins": {"EXP-P": {"cycle": 3}}})


def test_earlier_cycles_are_grey_crosses_in_capacity_and_retention_only(tmp_path) -> None:
    import kabal.core.plotspec as ps
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.ui import panel_render
    from tests.retention_fixtures import create_partial_first_cycle_experiment

    db = ProjectDatabase.create_new(tmp_path / "grey.batdb")
    try:
        cat = CatalogManager(db)
        create_partial_first_cycle_experiment(cat)  # file cycles 1-6
        for kind in ("capacity_ce", "retention", "profile"):
            spec = ps.default_spec(kind, ["EXP-P"])
            if kind != "profile":  # 2026-11-19: off by default; "Show earlier cycles" draws them
                off = panel_render.render_spec(spec_with_origin(ps, spec, kind), cat).figure
                assert not [t for t in off.data if t.name == "Earlier cycles"], kind
                spec = ps.PlotSpec(kind=kind, experiments=spec.experiments, display={**spec.display, "show_earlier_cycles": True}, analysis=spec.analysis)
            spec = ps.PlotSpec(
                kind=kind, experiments=spec.experiments, display=spec.display,
                analysis={**spec.analysis, "cycle_origins": {"EXP-P": {"cycle": 3}}},
            )  # fmt: skip
            fig = panel_render.render_spec(spec, cat).figure
            grey = [t for t in fig.data if t.name == "Earlier cycles" and t.x is not None and len([x for x in t.x if x is not None])]
            if kind == "profile":
                assert not grey  # hidden, not greyed, outside the two summary plots
                continue
            assert grey, kind
            xs = sorted({int(x) for t in grey for x in t.x if x is not None})
            assert xs == [-1, 0]  # file cycles 1 and 2 shown at 1 - 2 and 2 - 2
            assert all(t.marker.symbol == "x" and t.marker.color == "#94a3b8" for t in grey)
            main = [t for t in fig.data if t.name != "Earlier cycles" and t.x is not None]
            assert min(int(x) for t in main for x in t.x if x is not None) >= 1
    finally:
        db.close()
