""""Treat cycle N as cycle 1" and the Reference cycle / Skip partial first cycle controls (2026-11-17): the renumbering of a frame, its
storage with the experiment (and the file numbering kept for XRD), the hover line and export header, the PlotSpec, the panel that keeps
its own numbering, the side-panel rows and the "Skip partial first cycle" switch. Synthetic cell: cycle 1 is 3 % of a full one."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import pytest

import kabal.core.plotspec as ps
from kabal.core.analysis.cycle_origin import (
    hidden_cycles,
    original_cycle,
    renumber,
    shift_of,
    suggest_first_cycle,
    tooltip_line,
)
from kabal.core.analysis.rate import RateSettings
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import panel_render
from kabal.ui.cycle_numbering import CycleNumbering, store_first_cycle, stored_first_cycle, suggestion_for
from kabal.ui.cycling_render import add_file_cycle_hint, experiment_timeseries, file_cycle_shift
from tests.retention_fixtures import create_partial_first_cycle_experiment
from tests.test_retention_reference import FULL, PARTIAL, Row  # noqa: F401  (Row is used by the rows below)


def _frame() -> pd.DataFrame:
    return pd.DataFrame({"cycle": [0, 1, 1, 2, 2, 3, 3, 4], "time_s": np.arange(8.0)})


def test_renumber_shifts_the_cycles_hides_the_earlier_ones_and_keeps_the_file_number() -> None:
    df = _frame()
    out = renumber(df, 3)
    assert out is not None and out["cycle"].tolist() == [0, 1, 1, 2] and out["cycle_original"].tolist() == [0, 3, 3, 4]
    assert out["time_s"].tolist() == [0.0, 5.0, 6.0, 7.0]  # the rest row (cycle 0) is kept, cycles 1-2 are gone
    assert df["cycle"].tolist() == [0, 1, 1, 2, 2, 3, 3, 4]  # the input is never changed
    assert renumber(df, 1) is df and renumber(df, None) is df and renumber(None, 3) is None
    assert file_cycle_shift(out) == 2 and file_cycle_shift(df) == 0
    assert hidden_cycles(df, 3) == [1, 2] and hidden_cycles(df, 1) == []
    assert shift_of(3) == 2 and original_cycle(1, 3) == 3 and original_cycle(0, 3) == 0
    assert tooltip_line(3) == "File cycle = cycle + 2" and tooltip_line(1) == ""


def test_the_suggestion_is_the_first_full_cycle_only_when_cycle_1_is_partial() -> None:
    cycle, why = suggest_first_cycle(PARTIAL)
    assert cycle == 2 and "cycle 1 is partial" in why
    assert suggest_first_cycle(FULL) == (None, "")


def test_rate_settings_store_the_first_cycle() -> None:
    rs = RateSettings(first_cycle=3, first_cycle_confirmed=True)
    assert RateSettings.from_json(rs.to_json()) == rs and RateSettings.from_json(RateSettings().to_json()) == RateSettings()
    assert RateSettings.from_json('{"first_cycle": 1}').first_cycle == 1  # 1 is the file's own numbering
    assert RateSettings.from_json('{"first_cycle": "x"}').first_cycle == 1 and not RateSettings(first_cycle=1).first_cycle_confirmed


@pytest.fixture()
def cat(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "co.batdb")
    c = CatalogManager(db)
    create_partial_first_cycle_experiment(c)
    yield c
    db.close()


def test_the_catalog_numbers_every_cycling_frame_by_the_stored_first_cycle(cat: CatalogManager) -> None:
    raw = cat.get_experiment_timeseries("EXP-P", apply_origin=False)
    assert sorted(raw["cycle"].unique().tolist()) == [1, 2, 3, 4, 5, 6]
    assert stored_first_cycle(cat, "EXP-P") == (1, False)
    store_first_cycle(cat, "EXP-P", 2, False)
    assert stored_first_cycle(cat, "EXP-P") == (2, False)
    shown = cat.get_experiment_timeseries("EXP-P")
    assert sorted(shown["cycle"].unique().tolist()) == [1, 2, 3, 4, 5] and file_cycle_shift(shown) == 1
    by_ds = cat.get_timeseries("cyc_EXP-P")  # the dataset of the experiment follows the experiment
    assert sorted(by_ds["cycle"].unique().tolist()) == [1, 2, 3, 4, 5]
    assert sorted(cat.get_timeseries("cyc_EXP-P", apply_origin=False)["cycle"].unique().tolist()) == [1, 2, 3, 4, 5, 6]
    assert sorted(experiment_timeseries(cat, "EXP-P")["cycle"].unique().tolist()) == [1, 2, 3, 4, 5]
    # a panel's own numbering replaces the stored one and is applied to the file's cycles
    assert sorted(experiment_timeseries(cat, "EXP-P", origin=3)["cycle"].unique().tolist()) == [1, 2, 3, 4]
    assert sorted(experiment_timeseries(cat, "EXP-P", origin=1)["cycle"].unique().tolist()) == [1, 2, 3, 4, 5, 6]
    store_first_cycle(cat, "EXP-P", 1, False)
    assert cat.get_experiment("EXP-P")["rate_settings_json"] in ("", None)  # back to the default: nothing stored
    assert sorted(cat.get_experiment_timeseries("EXP-P")["cycle"].unique().tolist()) == [1, 2, 3, 4, 5, 6]


def test_the_suggestion_comes_from_the_files_own_cycles(cat: CatalogManager) -> None:
    sug, why = suggestion_for(cat, "EXP-P")
    assert sug == 2 and "partial" in why
    store_first_cycle(cat, "EXP-P", 2, True)
    assert suggestion_for(cat, "EXP-P")[0] == 2  # still computed on the file's numbering, not on the renumbered frame


def test_the_hover_says_how_to_get_the_file_cycle_and_the_figure_carries_it_for_the_export() -> None:
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=[1, 2], y=[1, 2], name="A", hovertemplate="<b>A</b><br>Cycle %{x}<br>Q %{y}<extra></extra>"))
    fig.add_trace(go.Scatter(x=[1, 2], y=[1, 2], name="B", hovertemplate="<b>B</b><br>Cycle %{x}<br>Q %{y}<extra></extra>"))
    add_file_cycle_hint(fig, {"A": 4})
    add_file_cycle_hint(fig, {"A": 4})  # idempotent: figures come from a cache
    assert fig.data[0].hovertemplate.count("File cycle = cycle + 4") == 1 and "<extra>" in fig.data[0].hovertemplate
    assert "File cycle" not in fig.data[1].hovertemplate  # B is not renumbered
    assert fig.layout.meta["file_cycle_shifts"] == {"A": 4}
    from kabal.ui.plot_export import source_csv

    text = source_csv(fig, "wide", title="t", metadata=True).decode("utf-8")
    assert "cycle numbering of A: file cycle = cycle + 4" in text


def test_a_panel_keeps_its_own_numbering_and_the_spec_round_trips(cat: CatalogManager) -> None:
    spec = ps.default_spec("capacity_ce", ["EXP-P"])
    assert spec.analysis["cycle_origins"] == {}
    analysis = {**spec.analysis, "cycle_origins": {"EXP-P": {"cycle": 3}}}
    spec = ps.PlotSpec(kind="capacity_ce", experiments=spec.experiments, analysis=analysis, display=spec.display)
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    res = panel_render.render_spec(parsed.spec, cat)
    xs = sorted({int(x) for t in res.figure.data if t.x is not None and t.name != "Earlier cycles" for x in t.x if x is not None})
    assert xs and xs[0] == 1 and xs[-1] == 4  # file cycles 3-6 shown as 1-4, whatever the experiment's own setting says
    assert any("File cycle = cycle + 2" in (t.hovertemplate or "") for t in res.figure.data)
    # without the saved map the panel follows the experiment's stored numbering
    store_first_cycle(cat, "EXP-P", 2, True)
    own = ps.PlotSpec(kind="capacity_ce", experiments=spec.experiments, analysis={**spec.analysis, "cycle_origins": {}}, display=spec.display)
    res2 = panel_render.render_spec(own, cat)
    xs2 = sorted({int(x) for t in res2.figure.data if t.x is not None and t.name != "Earlier cycles" for x in t.x if x is not None})
    assert xs2[0] == 1 and xs2[-1] == 5


def test_skip_partial_first_cycle_switch(cat: CatalogManager) -> None:
    from kabal.ui.retention_reference import resolve

    on, ref_on = resolve(cat, "EXP-P", "x", PARTIAL, "discharge", skip_partial=True)
    assert ref_on.cycle == 2 and ref_on.source == "suggested" and ref_on.amber
    off, ref_off = resolve(cat, "EXP-P", "x", PARTIAL, "discharge", skip_partial=False)
    assert ref_off.cycle == 1 and ref_off.source == "default" and not ref_off.amber and ref_off.high_pct is not None  # the 3000 % warning
    assert on[1].retention_pct == pytest.approx(100.0 * 1.00 / 1.00) and off[1].retention_pct > 1000
    spec = ps.default_spec("retention", ["EXP-P"])
    assert spec.analysis["skip_partial_first"] is True and spec.analysis["cycle_origins"] == {}
    inputs = panel_render.cycling_inputs_from_spec(
        ps.PlotSpec(kind="retention", experiments=spec.experiments, analysis={**spec.analysis, "skip_partial_first": False}, display=spec.display),
        cat, ["EXP-P"],
    )
    assert inputs.skip_partial_first is False


class _Host:
    """The two things the numbering rows need from a view."""

    def __init__(self, catalog: CatalogManager) -> None:
        self.catalog = catalog
        self.stored: list[tuple[str, int, bool]] = []

    def numbering_experiments(self) -> list[tuple[str, str]]:
        return [("EXP-P", "B22 · ZQ6")]

    def set_first_cycle(self, exp_id: str, cycle: int, confirmed: bool) -> None:
        self.stored.append((exp_id, cycle, confirmed))


def test_the_side_panel_row_suggests_in_amber_stores_and_confirms(cat: CatalogManager) -> None:
    host = _Host(cat)
    num = CycleNumbering(host)
    num.sync()
    row = num._rows["EXP-P"]
    assert num.box.visible and row["spin"].value == 1 and row["use"].visible and not row["reset"].visible
    assert "Suggestion: treat cycle 2 as cycle 1" in row["note"].object and "#b45309" in row["note"].object
    row["use"].clicks += 1  # take the suggestion: stored, unconfirmed, amber
    assert host.stored[-1] == ("EXP-P", 2, False) and stored_first_cycle(cat, "EXP-P") == (2, False)
    row = num._rows["EXP-P"]
    assert row["spin"].value == 2 and row["confirm"].visible and row["reset"].visible and not row["use"].visible
    assert "Cycle 2 of the file is cycle 1" in row["note"].object and "Not confirmed yet" in row["note"].object
    assert "File cycle = cycle + 1" in row["note"].object
    row["confirm"].clicks += 1
    assert host.stored[-1] == ("EXP-P", 2, True) and stored_first_cycle(cat, "EXP-P") == (2, True)
    row = num._rows["EXP-P"]
    assert not row["confirm"].visible and "#b45309" not in row["note"].object
    row["reset"].clicks += 1
    assert stored_first_cycle(cat, "EXP-P") == (1, False)
    row = num._rows["EXP-P"]
    row["spin"].value = 4  # typing a number stores it too
    assert stored_first_cycle(cat, "EXP-P") == (4, False)


def test_xrd_potentials_still_use_the_files_own_cycling_rows(cat: CatalogManager) -> None:
    """Hiding cycles must not remove rows the XRD code interpolates potentials from."""
    store_first_cycle(cat, "EXP-P", 4, True)
    raw = cat.get_experiment_timeseries("EXP-P", apply_origin=False)
    shown = cat.get_experiment_timeseries("EXP-P")
    assert len(raw) > len(shown) and sorted(raw["cycle"].unique().tolist()) == [1, 2, 3, 4, 5, 6]
