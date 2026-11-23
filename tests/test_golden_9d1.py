"""Correctness gate of Phase 9d.1: the real ZQ6, T02 and XCL08 results must not change with any performance step.

Compares active masks, cycle summaries, prepared series, the first-discharge reference capacities (EC-Lab 2.191 /
2.309 mAh) and the data of every figure of the Experiment and Compare views against snapshots written before the
changes (see ``tests/golden_9d1.py``). Skipped without ``tests/data/local_mpr`` or without the snapshots.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from typing import Any

import pytest

from kabal.core.analysis.dqdv import prepare_dqdv_series
from kabal.core.analysis.efficiency import compute_cycle_summary
from kabal.core.analysis.filter import compute_active_current_mask
from kabal.core.analysis.profiles import prepare_profile_series
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests.golden_9d1 import DATA_DIR, FOLDERS, LOCAL_MPR_DIR, canon, check, diff, figure_canon

pytestmark = [pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present")]

NAMES = list(FOLDERS)


def _data_only(d: Any) -> Any:
    """Figure fingerprint without the whole-JSON hash and ``uirevision`` (which legitimately remembers the cycle text)."""
    if isinstance(d, dict):
        return {k: _data_only(v) for k, v in d.items() if k not in ("json", "uirevision")}
    if isinstance(d, list):
        return [_data_only(v) for v in d]
    return d


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Generator[dict[str, Any], None, None]:
    root = tmp_path_factory.mktemp("golden")
    os.environ["KABAL_SESSION_FILE"] = str(root / "session.json")  # never touch the real session file
    db_file = root / "golden.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)
    ids: dict[str, str] = {}
    for name, folder in FOLDERS.items():
        if name == "XCL08":
            files = sorted(f for f in DATA_DIR.glob("*XCL08*") if f.is_file())
        else:
            path = LOCAL_MPR_DIR / folder
            files = [f for f in path.rglob("*.*") if f.is_file()] if path.exists() else []
        if not files:
            pytest.skip(f"{name} not present")
        res = service.import_files(files, skip_hash_duplicates=True, skip_format_duplicates=True)
        assert len(res.imported_experiment_ids) == 1
        ids[name] = res.imported_experiment_ids[0]
    db.close()
    yield {"db": db_file, "ids": ids}
    os.environ.pop("KABAL_SESSION_FILE", None)


def _close(app: Any) -> None:
    app.dispose()  # closes the database too (round 1123a)


# ------------------------------------------------------------------------------------------------ core results


@pytest.mark.parametrize("name", NAMES)
def test_golden_core_results(project: dict[str, Any], name: str) -> None:
    eid = project["ids"][name]
    db = ProjectDatabase.open(project["db"])
    try:
        catalog = CatalogManager(db)
        exp = catalog.get_experiment(eid)
        df = catalog.get_experiment_timeseries(eid)
        out: dict[str, Any] = {"timeseries": canon(df)}
        out["mask"] = canon(compute_active_current_mask(df))
        out["mask_cv"] = canon(compute_active_current_mask(df, exclude_cv=True))
        first_hc = exp.get("first_half_cycle") or "discharge"
        for mode in ("nominal", "specific", "areal"):
            try:
                summary, rows = compute_cycle_summary(
                    df,
                    first_half_cycle=first_hc,
                    mode=mode,
                    active_mass_g=exp.get("active_mass_g"),
                    area_cm2=exp.get("area_cm2"),
                )
                out[f"summary_{mode}"] = {"df": canon(summary), "rows": canon(rows)}
            except ValueError as exc:
                out[f"summary_{mode}"] = {"error": str(exc)}
        for mode in ("nominal", "specific"):
            for label, steps, cycles in (
                ("all", ("charge", "discharge"), None),
                ("dis", ("discharge",), None),
                ("chg12", ("charge",), [1, 2]),
            ):
                try:
                    out[f"profile_{mode}_{label}"] = canon(
                        prepare_profile_series(df, exp, mode=mode, cycle_filter=cycles, step_types=steps)
                    )
                    out[f"dqdv_{mode}_{label}"] = canon(
                        prepare_dqdv_series(
                            df,
                            exp,
                            mode=mode,
                            cycle_filter=cycles,
                            step_types=steps,
                            find_peaks_enabled=True,
                            peak_prominence=0.05,
                            max_peaks_per_trace=3,
                        )
                    )
                except ValueError as exc:
                    out[f"profile_{mode}_{label}"] = {"error": str(exc)}
        check(f"core_{name}", out)
    finally:
        db.close()


# ------------------------------------------------------------------------------------------------ Experiment view


def _exp_figs(view: Any) -> dict[str, Any]:
    return {
        "profiles": figure_canon(view._profiles_pane.object),
        "dqdv": figure_canon(view._dqdv_pane.object),
        "efficiency": figure_canon(view._efficiency_pane.object),
        "retention": figure_canon(view._retention_pane.object),
        "nyquist": figure_canon(view._eis_pane.object),
    }


@pytest.mark.parametrize("name", NAMES)
def test_golden_experiment_view(project: dict[str, Any], name: str) -> None:
    eid = project["ids"][name]
    app = KabalApp(initial_db_path=project["db"])
    try:
        app.sidebar.set_active_experiment(eid)
        app._on_item_inspected(eid, "experiment")
        view = app.experiment_view
        out: dict[str, Any] = {"open": _exp_figs(view)}
        df = view._get_timeseries(eid)
        exp = app.catalog.get_experiment(eid)
        out["first_discharge"] = canon(list(view._compute_first_discharge_capacity(df, exp)))
        view._direction_mode_btn.value = "Charge"
        out["charge"] = _exp_figs(view)
        view._direction_mode_btn.value = "Discharge"
        out["discharge"] = _exp_figs(view)
        view._direction_mode_btn.value = "Both"
        view._cycle_mode_btn.value = "Pick..."
        view._pick_input.value = "1, 2"
        out["pick12"] = _exp_figs(view)
        view._cycle_mode_btn.value = "All"
        view._unit_mode_btn.value = "mAh/g"
        out["specific"] = _exp_figs(view)
        view._unit_mode_btn.value = "mAh"
        out["back_to_default"] = _exp_figs(view)
        assert not diff(_data_only(out["open"]), _data_only(out["back_to_default"])), diff(
            _data_only(out["open"]), _data_only(out["back_to_default"])
        )
        check(f"experiment_{name}", out)
    finally:
        _close(app)


def test_reference_capacities_of_ec_lab(project: dict[str, Any]) -> None:
    """EC-Lab reference first-discharge capacities: T01 2.19097 mAh is not in this set; ZQ6 2.30911 mAh is."""
    app = KabalApp(initial_db_path=project["db"])
    try:
        eid = project["ids"]["ZQ6"]
        app.sidebar.set_active_experiment(eid)
        app._on_item_inspected(eid, "experiment")
        view = app.experiment_view
        q = view._compute_first_discharge_capacity(view._get_timeseries(eid), app.catalog.get_experiment(eid))
        assert q[3] == pytest.approx(2.30911, rel=1e-3)
    finally:
        _close(app)


# ------------------------------------------------------------------------------------------------ Compare view


def _cmp_figs(view: Any) -> dict[str, Any]:
    """The One plot figure of every plot type (Compare has no four-plot layout any more), Nyquist when the selection has spectra."""
    out: dict[str, Any] = {}
    kinds = (
        ("profile", "Profile"),
        ("dqdv", "dQ/dV"),
        ("efficiency", "Capacity & CE"),
        ("retention", "Retention"),
        ("nyquist", "Nyquist"),
    )
    for key, label in kinds:
        if label not in view._one_plot_selector.options:
            out[f"one_{key}"] = figure_canon(None)
            continue
        view._one_plot_selector.value = label
        out[f"one_{key}"] = figure_canon(view._one_plot_pane.object)
    view._one_plot_selector.value = "Profile"
    return out


def _cmp_one_plots(app: Any) -> dict[str, Any]:
    view = app.compare_view
    out: dict[str, Any] = {}
    for kind in ("Profile", "dQ/dV", "Capacity & CE", "Retention"):
        view._one_plot_selector.value = kind
        out[kind] = figure_canon(view._one_plot_pane.object)
    view._one_plot_selector.value = "Profile"
    return out


@pytest.fixture(scope="module")
def compare_state(project: dict[str, Any]) -> Generator[dict[str, Any], None, None]:
    """One Compare app with ZQ6, T02 and XCL08 ticked (the three ticks are the slow part, done once). The tests below
    continue from this state in file order: ticks, variants, back to default, plot types, remove and add."""
    ids = project["ids"]
    app = KabalApp(initial_db_path=project["db"])
    app.sidebar.set_active_experiment(ids["ZQ6"])
    app._on_item_inspected(ids["ZQ6"], "experiment")
    app.mode_switch.value = "Compare"
    ticks: dict[str, Any] = {}
    for i, name in enumerate(("ZQ6", "T02", "XCL08"), start=1):
        app.sidebar._checkbox_map[ids[name]].value = True
        ticks[f"tick{i}_{name}"] = _cmp_figs(app.compare_view)
    yield {"app": app, "ids": ids, "ticks": ticks, "direction": app.compare_view._direction_mode_btn.value}
    _close(app)


def test_golden_compare_ticks(compare_state: dict[str, Any]) -> None:
    check("compare_ticks", compare_state["ticks"])


def test_golden_compare_direction_cycles(compare_state: dict[str, Any]) -> None:
    view = compare_state["app"].compare_view
    out: dict[str, Any] = {"default": _cmp_figs(view)}
    view._direction_mode_btn.value = "Charge"
    out["charge"] = _cmp_figs(view)
    view._direction_mode_btn.value = "Both"
    view._cycle_mode_btn.value = "Pick..."
    view._pick_input.value = "1, 2"
    out["both_pick12"] = _cmp_figs(view)
    check("compare_variants", out)


def test_golden_compare_back_to_default(compare_state: dict[str, Any]) -> None:
    view = compare_state["app"].compare_view
    view._direction_mode_btn.value = compare_state["direction"]  # the Compare default direction
    view._cycle_mode_btn.value = "All"
    again = _cmp_figs(view)
    first = compare_state["ticks"]["tick3_XCL08"]
    assert not diff(_data_only(first), _data_only(again)), diff(_data_only(first), _data_only(again))


def test_golden_compare_plot_types_remove_and_add(compare_state: dict[str, Any]) -> None:
    app, ids = compare_state["app"], compare_state["ids"]
    out: dict[str, Any] = {"one_plot_types": _cmp_one_plots(app)}
    app.sidebar._checkbox_map[ids["T02"]].value = False  # remove one: the others' traces must be untouched
    out["removed_T02"] = _cmp_figs(app.compare_view)
    app.sidebar._checkbox_map[ids["T02"]].value = True  # and add it back
    out["added_back_T02"] = _cmp_figs(app.compare_view)
    check("compare_plot_types", out)
