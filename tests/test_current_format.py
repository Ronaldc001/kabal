"""2026-11-19: how a current is written in the labels, notes and legends of every cycling plot (Current label format), stored in the
PlotSpec; and the "Show earlier cycles" option (off by default). Current density (mA cm⁻²) is not the areal capacity (mAh cm⁻²)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import kabal.core.plotspec as ps
from kabal.core.analysis.rate import (
    CURRENT_FORMATS,
    RateStep,
    current_note,
    format_c_rate_decimal,
    format_current_density,
    rate_label,
    relabel_steps,
    step_label,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import panel_render

UA = 1e-6


def _step(index: int, current_A: float, *, c_rate: float | None = None) -> RateStep:
    s = RateStep(index=index, start_cycle=index, end_cycle=index, current_A=current_A, charge_A=current_A, discharge_A=current_A, programmed_A=current_A, c_rate=c_rate)
    s.label = step_label(s)
    return s


def test_every_format_writes_one_quantity() -> None:
    s = _step(1, 2 * UA, c_rate=0.05)
    assert rate_label(s, "auto") == "2 µA · C/20"  # the original label
    assert rate_label(s, "current") == "2 µA"
    assert rate_label(s, "c_fraction") == "C/20"
    assert rate_label(s, "c_decimal") == "0.05C"
    assert rate_label(s, "density", 0.5) == "0.0040 mA cm⁻²".replace("0.0040", "0.004")  # 2 µA / 0.5 cm² = 0.004 mA cm⁻²
    assert format_c_rate_decimal(1.5) == "1.5C" and format_c_rate_decimal(None) == "—"
    assert format_current_density(1e-3, 2.0) == "0.5 mA cm⁻²" and format_current_density(1e-3, None) == "—"


def test_a_format_that_cannot_be_written_falls_back_to_the_current() -> None:
    s = _step(1, 2 * UA)  # no 1C: no C-rate
    assert rate_label(s, "c_fraction") == "2 µA" and rate_label(s, "c_decimal") == "2 µA"
    assert rate_label(s, "density", None) == "2 µA"  # no electrode area


def test_relabel_copies_and_the_note_follows_the_format() -> None:
    steps = [_step(1, 2 * UA, c_rate=0.05), _step(2, 4 * UA, c_rate=0.1)]
    out = relabel_steps(steps, "c_decimal")
    assert [s.label for s in out] == ["0.05C", "0.1C"] and steps[0].label == "2 µA · C/20"  # the cached steps are untouched
    assert relabel_steps(steps, "auto") is steps
    assert current_note(steps, "c_fraction") == "Currents: C/20, C/10"
    assert current_note(steps[:1], "c_decimal") == "Current: 0.05C"
    assert current_note(steps, "density", 2.0) == "Currents: 0.001 mA cm⁻², 0.002 mA cm⁻²"
    assert current_note(steps, "auto") == current_note(steps)
    assert set(CURRENT_FORMATS) == set(ps.CURRENT_FORMATS)


def test_the_spec_stores_the_format_and_the_earlier_cycles_flag() -> None:
    for kind in ("capacity_ce", "retention"):
        assert ps.default_display(kind)["show_earlier_cycles"] is False
    assert ps.default_analysis("capacity_ce")["rate"]["current_format"] == "auto"
    spec = ps.default_spec("capacity_ce", ["EXP-1"])
    changed = ps.PlotSpec(
        kind=spec.kind, experiments=spec.experiments, display={**spec.display, "show_earlier_cycles": True},
        analysis={**spec.analysis, "rate": {**spec.analysis["rate"], "current_format": "density"}},
    )  # fmt: skip
    again = ps.parse(ps.to_json(changed)).spec
    assert again is not None
    assert again.display["show_earlier_cycles"] is True and again.analysis["rate"]["current_format"] == "density"
    assert panel_render.cycling_display_from_spec(again).show_earlier_cycles is True
    assert panel_render.cycling_inputs_from_spec(again, _NoCatalog(), ["EXP-1"]).current_format == "density"


class _NoCatalog:
    def get_experiment(self, _eid: str) -> dict:
        return {}

    def __getattr__(self, name: str):
        raise AttributeError(name)


def _rate_series(cat: CatalogManager, exp_id: str, ds: str, currents_mA: tuple[float, ...]) -> None:
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES (?, ?, 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')", [ds, ds],
    )  # fmt: skip
    cat.link_dataset_to_experiment(exp_id, ds, sequence_order=1)
    rows, t0, cycle, half = [], 0.0, 0, 0
    for i_mA in currents_mA:
        for _rep in range(2):
            cycle += 1
            for step, sign in (("cc_charge", 1.0), ("cc_discharge", -1.0)):
                half += 1
                dur = 3600.0 * 1.0 / i_mA
                t = np.linspace(0.0, dur, 60)
                v = 3.0 + sign * 0.6 * t / dur + (0.0 if sign > 0 else 0.6) - 0.05 * np.log(i_mA) * sign
                rows.append(pd.DataFrame({
                    "time_s": t0 + t, "voltage_V": v, "current_A": sign * i_mA * 1e-3, "capacity_Ah": i_mA * 1e-3 * t / 3600.0,
                    "step_index": half, "step_type": step, "half_cycle": half, "cycle": cycle, "temperature_C": 25.0,
                }))  # fmt: skip
                t0 += dur + 60.0
    cat.store_timeseries(ds, pd.concat(rows, ignore_index=True))


def _texts(fig) -> str:
    return " | ".join(str(a.text) for a in fig.layout.annotations)


def test_the_rate_bands_and_the_footnote_use_the_chosen_format(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "fmt.batdb")
    try:
        cat = CatalogManager(db)
        cat.create_experiment(experiment_id="EXP-0001", name="Cell 1", batch="B21", cell_id="ZQ6")
        cat.update_experiment("EXP-0001", area_cm2=2.0)
        _rate_series(cat, "EXP-0001", "rs1", (0.5, 1.0, 2.0))
        base = ps.default_spec("capacity_ce", ["EXP-0001"])
        seen = {}
        for fmt in ("auto", "current", "density"):
            spec = ps.PlotSpec(
                kind=base.kind, experiments=base.experiments, display=base.display,
                analysis={**base.analysis, "rate": {**base.analysis["rate"], "current_format": fmt}},
            )  # fmt: skip
            res = panel_render.render_spec(spec, cat)
            seen[fmt] = (_texts(res.figure), " ".join(res.footnotes))
        assert "mA cm⁻²" not in seen["auto"][0] + seen["current"][0]
        assert "0.25 mA cm⁻²" in seen["density"][0] and "0.25 mA cm⁻²" in seen["density"][1]  # 0.5 mA / 2 cm²
        assert "500 µA" in seen["current"][0] and "Currents: 500 µA, 1 mA, 2 mA" in seen["current"][1]
    finally:
        db.close()


@pytest.mark.parametrize("kind", ["capacity_ce", "retention"])
def test_the_earlier_cycles_option_defaults_to_off(kind: str) -> None:
    assert ps.default_display(kind)["show_earlier_cycles"] is False
