"""Item 0 (UX round 3): several Library entries ticked for Compare are all drawn by every XRD plot type."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.ui import figure_cache
from kabal.ui.app import KabalApp
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")


def _scan(name: str, pos: float, seed: int) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(
        name=name,
        two_theta=x,
        intensity=counts,
        wavelength=CU,
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"h{seed}",
    )


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "multi.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    store = XrdStore(cat)
    for i, pot in enumerate((3.0, 3.5, 4.0)):
        store.add_scan(
            _scan(f"scan{i + 1}", 28.4 + 0.15 * i, i + 1), experiment_id="EXP-0001", potential_V=pot, batch="B21"
        )
    # sample-only entries: one in no batch, one in a batch, and two that share a name (as real precursors can)
    store.add_scan(_scan("pristine", 28.35, 9), scan_type="pristine")
    store.add_scan(_scan("precursor", 28.30, 10), scan_type="ex-situ", batch="B21")
    store.add_scan(_scan("pristine", 28.32, 11), scan_type="pristine", batch="B22")
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _ids(app: KabalApp) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in XrdStore(app.catalog).list_scans():
        out.setdefault(s.name, []).append(s.scan_id)
    return out


@pytest.mark.parametrize("kind", ["XRD overlay", "XRD cascade", "XRD difference"])
def test_all_ticked_entries_are_drawn(app: KabalApp, kind: str) -> None:
    app.mode_switch.value = "Compare"
    ids = _ids(app)
    samples = [ids["pristine"][0], ids["precursor"][0], ids["pristine"][1]]
    app.sidebar.set_comparison(["EXP-0001"])
    app.compare_view.set_selected_experiments(["EXP-0001"])
    for sid in samples:
        app.sidebar.toggle_scan_comparison(sid, True)
    cv = app.compare_view
    cv._one_plot_selector.value = kind
    cv.refresh()
    assert len(cv._xrd.scans.value) == 6, list(cv._xrd.scans.options)
    n = len(cv._one_plot_pane.object.data)
    assert n == (
        15 if kind == "XRD difference" else 6
    )  # a difference: per scan the reference, the scan and their difference
    app.sidebar.toggle_scan_comparison(samples[0], False)
    assert len(cv._xrd.scans.value) == 5


ALL_TYPES = [
    "XRD overlay",
    "XRD cascade",
    "XRD difference",
    "XRD vs state of charge",
    "XRD heatmap vs potential",
    "XRD phase evolution",
]


def test_ticking_while_a_type_is_active_adds_and_unticking_removes_in_every_view(app: KabalApp) -> None:
    app.mode_switch.value = "Compare"
    ids = _ids(app)
    app.sidebar.set_comparison(["EXP-0001"])
    app.compare_view.set_selected_experiments(["EXP-0001"])
    cv = app.compare_view
    cv._one_plot_selector.value = "XRD cascade"
    assert len(cv._xrd.scans.value) == 3
    for sid in (ids["pristine"][0], ids["precursor"][0], ids["pristine"][1]):
        app.sidebar.toggle_scan_comparison(sid, True)
    assert len(cv._xrd.scans.value) == 6
    assert len(cv._xrd._pattern_rows.objects) == 4  # one row for the experiment + one per sample-only entry
    for kind in ALL_TYPES:
        cv._one_plot_selector.value = kind
        cv.refresh()
        assert len(cv._xrd.scans.value) == 6, kind
    cv._one_plot_selector.value = "XRD overlay"
    assert len(cv._one_plot_pane.object.data) == 6
    app.sidebar.toggle_scan_comparison(ids["precursor"][0], False)
    assert len(cv._xrd.scans.value) == 5 and len(cv._one_plot_pane.object.data) == 5
    assert len(cv._xrd._pattern_rows.objects) == 3


def test_ticked_sample_entries_are_saved_in_the_session(app: KabalApp) -> None:
    from kabal.storage.session import load_session_state

    app.mode_switch.value = "Compare"
    ids = _ids(app)
    app.sidebar.toggle_scan_comparison(ids["pristine"][0], True)
    app.sidebar.toggle_scan_comparison(ids["precursor"][0], True)
    saved = load_session_state()
    assert saved["compared_scan_ids"] == [ids["pristine"][0], ids["precursor"][0]]
    app.mode_switch.value = (
        "Experiment"  # leaving Compare unticks everything; restoring a Compare session ticks it again
    )
    app._restore_session_state(saved | {"mode": "compare"})
    assert app.sidebar.selected_comparison_scan_ids == saved["compared_scan_ids"]
    assert app.compare_view.selected_scan_ids == saved["compared_scan_ids"]
