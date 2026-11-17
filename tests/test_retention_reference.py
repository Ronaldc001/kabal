"""Retention reference cycle per experiment (2026-11-17): a partial first cycle is detected and the first full cycle suggested (amber
until confirmed), the >110 % warning, storage with the experiment, the order of the rule (plot > panel > stored > suggestion), and
the PlotSpec field. Synthetic rows with known answers."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

import kabal.core.plotspec as ps
from kabal.core.analysis.rate import RateSettings
from kabal.core.analysis.retention_ref import apply_reference, high_retention, suggest_reference
from kabal.ui.retention_reference import notes_html, panel_map, resolve


@dataclass
class Row:
    cycle: int
    q_discharge_Ah: float
    q_charge_Ah: float
    retention_pct: float | None = None


def _rows(caps: list[float]) -> list[Row]:
    return [Row(i + 1, q, q * 1.01) for i, q in enumerate(caps)]


PARTIAL = _rows([0.03, 1.00, 0.98, 0.97, 0.95, 0.94])  # cycle 1 is 3 % of a full cycle: 3000 % retention against it
FULL = _rows([1.00, 0.99, 0.98, 0.97])


def test_a_partial_first_cycle_suggests_the_first_full_cycle() -> None:
    sug = suggest_reference(PARTIAL)
    assert sug.cycle == 2 and sug.partial_first and "cycle 1 is partial (3 % of the median capacity)" in sug.reason
    ok = suggest_reference(FULL)
    assert ok.cycle == 1 and not ok.partial_first
    assert suggest_reference(_rows([0.0, 0.0])).cycle is None


def test_apply_reference_never_changes_the_input_and_warns_above_110() -> None:
    against_1, used = apply_reference(PARTIAL, 1)
    assert used == 1 and against_1[1].retention_pct == pytest.approx(1.00 / 0.03 * 100)  # the 3000 % the user saw
    assert high_retention(against_1) == pytest.approx(1.00 / 0.03 * 100)
    against_2, used2 = apply_reference(PARTIAL, 2)
    assert used2 == 2 and against_2[5].retention_pct == pytest.approx(94.0) and high_retention(against_2) is None
    assert PARTIAL[1].retention_pct is None  # copies only
    _r, used_missing = apply_reference(FULL, 99)
    assert used_missing == 1  # a cycle without a capacity falls back to the first one


def test_rate_settings_keep_the_reference_cycle() -> None:
    rs = RateSettings(retention_ref_cycle=2, retention_ref_confirmed=True)
    back = RateSettings.from_json(rs.to_json())
    assert back == rs and RateSettings.from_json(RateSettings().to_json()) == RateSettings()
    assert RateSettings.from_json('{"retention_ref_cycle": 0}').retention_ref_cycle is None  # cycles start at 1


class _Cat:
    def __init__(self, stored: RateSettings | None = None) -> None:
        self.rs = stored or RateSettings()

    def rate_settings(self, _eid: str) -> RateSettings:
        return self.rs

    def set_rate_settings(self, _eid: str, rs: RateSettings) -> None:
        self.rs = rs


def test_the_rule_plot_then_panel_then_stored_then_suggestion() -> None:
    cat = _Cat()
    _rows_out, ref = resolve(cat, "E1", "B22 · ZQ6", PARTIAL, "discharge")
    assert ref.cycle == 2 and ref.source == "suggested" and ref.amber and ref.high_pct is None
    assert "retention vs cycle 2 (first full cycle, suggested)" in ref.text() and "#b45309" in notes_html([ref])
    _rows_fixed, fixed = resolve(cat, "E1", "x", PARTIAL, "discharge", forced=1)
    assert fixed.cycle == 1 and fixed.source == "plot" and fixed.high_pct is not None and "check the reference cycle" in fixed.text()
    _r, panel = resolve(cat, "E1", "x", PARTIAL, "discharge", panel_map={"E1": {"cycle": 3}})
    assert panel.cycle == 3 and panel.source == "panel" and not panel.amber
    from kabal.ui.retention_reference import set_stored_reference

    set_stored_reference(cat, "E1", 2, confirmed=True)
    _r, stored = resolve(cat, "E1", "x", PARTIAL, "discharge")
    assert stored.source == "stored" and not stored.amber and "#5b5e64" in notes_html([stored])
    set_stored_reference(cat, "E1", 3, confirmed=False)
    assert resolve(cat, "E1", "x", PARTIAL, "discharge")[1].amber
    set_stored_reference(cat, "E1", None, confirmed=False)
    assert resolve(cat, "E1", "x", PARTIAL, "discharge")[1].source == "suggested"
    assert panel_map([ref]) == {"E1": {"cycle": 2}}


def test_plotspec_keeps_the_reference_per_experiment() -> None:
    spec = ps.default_spec("retention", ["E1", "E2"])
    assert spec.analysis["reference_cycles"] == {}
    from dataclasses import replace

    spec = replace(spec, analysis={**spec.analysis, "reference_cycle": 0, "reference_cycles": {"E1": {"cycle": 2}}})
    back = ps.parse(ps.to_json(spec))
    assert back.ok and back.spec.analysis["reference_cycles"] == {"E1": {"cycle": 2}} and back.spec.analysis["reference_cycle"] == 0
    bad = ps.parse(ps.to_json(replace(spec, analysis={**spec.analysis, "reference_cycles": {"E1": {"cycle": 0}}})))
    assert "analysis.reference_cycles.E1.cycle" in ps.bad_paths(bad)


# ---------------------------------------------------------------------------------------------------------------- the views


@pytest.fixture()
def partial_catalog(tmp_path):
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.ui import figure_cache
    from tests.retention_fixtures import create_partial_first_cycle_experiment

    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "ret.batdb")
    cat = CatalogManager(db)
    create_partial_first_cycle_experiment(cat)
    yield cat
    db.close()
    figure_cache.clear()


def _ret_y(fig) -> list[float]:
    import numpy as np

    ys = [np.asarray(t.y, dtype=float) for t in fig.data if t.y is not None and len(t.y) > 1]
    return [float(v) for v in np.concatenate(ys)] if ys else []


def test_the_experiment_view_suggests_the_first_full_cycle_and_confirms_it(partial_catalog) -> None:
    from kabal.ui.experiment_view import ExperimentView

    view = ExperimentView(catalog=partial_catalog)
    view.set_active_experiment("EXP-P")
    ref = view.retention_ref
    assert ref is not None and ref.cycle == 2 and ref.source == "suggested" and ref.amber
    assert "cycle 1 is partial" in ref.text()
    assert "retention vs cycle 2 (first full cycle, suggested)" in view._card_active_lines["retention"].object
    ys = _ret_y(view._retention_pane.object)
    assert ys and max(ys) < 110.0 and min(ys) > 90.0  # 100 % at cycle 2, fading 1 % per cycle; not 3000 %
    view.set_experiment_reference(2, True)
    assert view.retention_ref.source == "stored" and not view.retention_ref.amber
    assert partial_catalog.rate_settings("EXP-P").retention_ref_cycle == 2
    view.set_experiment_reference(None, False)
    assert view.retention_ref.source == "suggested"


def test_compare_and_the_dashboard_use_each_experiments_reference(partial_catalog) -> None:
    from kabal.ui import panel_render, spec_capture
    from kabal.ui.compare_view import CompareView

    view = CompareView(catalog=partial_catalog)
    view.set_selected_experiments(["EXP-P"])
    view.active_one_plot_type = "Retention"
    view._render_one_plot_impl()
    view._update_current_note()
    assert [r.cycle for r in view._retention_refs] == [2] and "first full cycle, suggested" in view._current_note_pane.object
    assert max(_ret_y(view._one_plot_pane.object)) < 110.0  # not the 3000 % of cycle 1
    spec = spec_capture.compare_spec(view, "retention", False)
    assert spec.analysis["reference_cycle"] == 0 and spec.analysis["reference_cycles"] == {"EXP-P": {"cycle": 2}}
    res = panel_render.render_spec(spec, partial_catalog)
    assert any("retention vs cycle 2 (as saved with the panel)" in f for f in res.footnotes)
    from dataclasses import replace

    fixed = replace(spec, analysis={**spec.analysis, "reference_cycle": 1})
    res1 = panel_render.render_spec(fixed, partial_catalog)
    assert any("check the reference cycle" in n for n in res1.notes)


# ------------------------------------------------------------------------------------------- editable thresholds (2026-11-17)


class _MetaCat(_Cat):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        return self.meta.get(key, default)

    def set_meta(self, key: str, value: str) -> None:
        self.meta[key] = value


def test_the_thresholds_default_to_50_and_110_and_are_editable() -> None:
    from kabal.core.analysis.retention_ref import get_thresholds, set_thresholds

    cat = _MetaCat()
    assert get_thresholds(cat) == (50.0, 110.0) and get_thresholds(None) == (50.0, 110.0)
    set_thresholds(cat, 2.0, 200.0)
    assert get_thresholds(cat) == (2.0, 200.0)
    with pytest.raises(ValueError):
        set_thresholds(cat, 0.0, 110.0)
    with pytest.raises(ValueError):
        set_thresholds(cat, 50.0, 99.0)
    cat.meta["retention_high_pct"] = "abc"
    assert get_thresholds(cat) == (2.0, 110.0)  # an invalid stored value gives the default


def test_the_thresholds_change_the_suggestion_and_the_warning() -> None:
    from kabal.core.analysis.retention_ref import set_thresholds

    cat = _MetaCat()
    assert resolve(cat, "E1", "x", PARTIAL, "discharge")[1].cycle == 2  # 3 % < 50 %
    set_thresholds(cat, 2.0, 110.0)  # 3 % is no longer partial
    assert resolve(cat, "E1", "x", PARTIAL, "discharge")[1].cycle == 1
    set_thresholds(cat, 50.0, 500.0)
    _r, fixed = resolve(cat, "E1", "x", PARTIAL, "discharge", forced=1)
    assert fixed.high_limit == 500.0 and fixed.high_pct is not None and "> 500 %" in fixed.text()
    set_thresholds(cat, 50.0, 1000.0)
    assert resolve(cat, "E1", "x", PARTIAL, "discharge", forced=1)[1].high_pct is not None  # 3333 % > 1000 %
