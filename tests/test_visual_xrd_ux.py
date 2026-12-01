"""Phase 11d visual tests (XRD UX round): the cards of the Experiment view follow the data of the CURRENT experiment, and the other
user-reported sequences. Claims are read from the DOM; screenshots go to ``test-artifacts/`` (xrd_ux_*.png)."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Generator
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from playwright.sync_api import Page

from kabal.core.model import EISSpectrum
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _no_page_scroll,
    _open_app,
    _plot_info,
    _serve,
    _stop,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)
from tests.xrd_fixtures import synthetic_pattern

pytestmark = [pytest.mark.visual]

CU = Wavelength.from_radiation("Cu", "file")
CARD_TITLES = [
    "Voltage profile",
    "dQ/dV",
    "Capacity & efficiency",
    "Retention",
    "Electrochemical Impedance (EIS)",
    "X-ray diffraction (XRD)",
]


def _cycling(cat: CatalogManager, exp: str, ds: str, name: str, with_eis: bool = False) -> None:
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES (?, ?, 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')", [ds, ds],
    )  # fmt: skip
    cat.create_experiment(
        experiment_id=exp,
        name=name,
        batch="B21",
        cell_id=name.split()[0] + "1",
        active_mass_g=0.005,
        active_mass_confirmed=True,
        area_cm2=1.0,
        area_confirmed=True,
    )
    cat.link_dataset_to_experiment(exp, ds, sequence_order=1)
    t = np.arange(0, 7201, 60.0)
    cat.store_timeseries(ds, pd.DataFrame({"time_s": t, "voltage_V": 2.0 + 2.0 * t / 7200.0, "current_A": 1e-3, "capacity_Ah": 1e-3 * t / 3600.0,
                                           "step_index": 1, "step_type": "cc_charge", "half_cycle": 1, "cycle": 1, "temperature_C": 25.0}))  # fmt: skip
    if with_eis:
        eds = f"{ds}_eis"
        cat.con.execute(
            "INSERT INTO datasets (dataset_id, name, source_filename, technique, tags, created_at, updated_at) VALUES (?, ?, 'e.mpr', 'peis', 'user', '2026-01-01', '2026-01-01')",
            [eds, eds],
        )  # fmt: skip
        cat.link_dataset_to_experiment(exp, eds, sequence_order=2)
        f = np.logspace(5, 0, 41)
        z = 12.0 + 45.0 / (1.0 + 1j * 2 * math.pi * f * 45.0 * 1e-5)
        pts = pd.DataFrame({"freq_Hz": f, "z_re_Ohm": z.real, "minus_z_im_Ohm": -z.imag})
        for i in (1, 2):
            cat.save_eis_spectrum(EISSpectrum(spectrum_id=f"sp_{exp}_{i}", dataset_id=eds, spectrum_index=i, cycle=i, time_s=100.0 * i, e_dc_V=0.5 * i,
                                              i_dc_A=0.0, point_count=len(f), freq_min_Hz=float(f[-1]), freq_max_Hz=float(f[0])), pts)  # fmt: skip


def _xrd_scan(name: str, pos: float, seed: int, e: float | None = None, **kw: object) -> tuple[ParsedScan, dict]:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    parsed = ParsedScan(
        name=name,
        two_theta=x,
        intensity=counts,
        wavelength=CU,
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"ux{seed}",
    )
    return parsed, {"potential_V": e, **kw}


def _ux_project(tmp_path: Path) -> Path:
    db_file = tmp_path / "ux.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    _cycling(cat, "EXP-0001", "d1", "AAA cycling and EIS", with_eis=True)
    cat.create_experiment(experiment_id="EXP-0002", name="BBB xrd only", batch="B22", cell_id="BBB1")
    _cycling(cat, "EXP-0003", "d3", "CCC cycling only")
    svc = XrdService(cat)
    for i, e in enumerate((0.1, 0.9, 1.5)):
        parsed, kw = _xrd_scan(f"x{i}", 28.4 + 0.1 * i, 20 + i, e)
        svc.store.add_scan(parsed, batch="B22", scan_type="ex-situ", experiment_id="EXP-0002", **kw)
    text = "d,I\n3.1356,100\n1.9201,55\n"
    svc.store.add_reference("Si list", "peaklist", text, "si.csv", hashlib.sha256(text.encode()).hexdigest())
    db.close()
    return db_file


@pytest.fixture()
def ux_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_ux_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _open_row(page: Page, text: str) -> None:
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text=text).first.locator("button").first.click()
    visual_wait.idle(page)


def _visible_cards(page: Page) -> list[str]:
    """Titles of the plot cards that are really displayed (a hidden card has no layout box)."""
    return [
        t
        for t in CARD_TITLES
        if any(loc.is_visible() for loc in page.locator(".kabal-plot-card-title", has_text=t).all())
    ]


def test_visual_cards_follow_the_current_experiment(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    cyc = ["Voltage profile", "dQ/dV", "Capacity & efficiency", "Retention"]
    _open_row(page, "AAA1")
    _wait_count(page, ".js-plotly-plot", 4)
    got = _visible_cards(page)
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_cards_1_gcpl_eis.png"), full_page=True)
    assert got == cyc + ["Electrochemical Impedance (EIS)"], got
    _open_row(page, "BBB1")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    assert _visible_cards(page) == ["X-ray diffraction (XRD)"], _visible_cards(page)
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_cards_2_xrd_only.png"), full_page=True)
    _open_row(page, "CCC1")
    page.wait_for_timeout(300)
    visual_wait.idle(page)
    got = _visible_cards(page)
    assert got == cyc, got  # no EIS card with empty axes, no XRD card
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_cards_3_gcpl_only.png"), full_page=True)
    _open_row(page, "AAA1")
    visual_wait.idle(page)
    assert _visible_cards(page) == cyc + ["Electrochemical Impedance (EIS)"], _visible_cards(page)
    _open_row(page, "BBB1")
    visual_wait.idle(page)
    assert _visible_cards(page) == ["X-ray diffraction (XRD)"], _visible_cards(page)


def _tick(page: Page, text: str) -> None:
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text=text).first.locator(
        ".kabal-exp-checkbox input"
    ).first.check()
    visual_wait.idle(page)


def test_visual_compare_plot_buttons_view_selector_pattern_rows_and_phase_picker(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "AAA1")  # GCPL + EIS
    _tick(page, "BBB1")  # XRD only
    visual_wait.open_plot_card(page)  # the plot card starts folded
    texts = [t.strip() for t in page.locator(".kabal-compare-plot-buttons button").all_inner_texts()]
    assert texts == ["Profile", "dQ/dV", "Capacity & CE", "Retention", "Nyquist", "Bode", "DRT", "XRD"], texts  # B1
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_compare_buttons.png"), full_page=True)
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text="AAA1").first.locator(
        ".kabal-exp-checkbox input"
    ).first.uncheck()
    visual_wait.idle(page)
    texts = [t.strip() for t in page.locator(".kabal-compare-plot-buttons button").all_inner_texts()]
    assert texts == ["XRD"], texts  # only an XRD experiment is compared: only its button
    visual_wait.compare_plot(page, "XRD cascade")
    page.wait_for_selector(".kabal-xrd-compare-controls", timeout=10000)
    _wait_count(page, ".kabal-compare-main-container .js-plotly-plot", 1)
    visual_wait.idle(page)
    views = page.locator(".kabal-xrd-view-select select option").all_inner_texts()
    assert views == [
        "Cascade",
        "Overlay",
        "vs state of charge",
        "Heatmap vs potential",
        "Difference",
        "Phase evolution",
        "Peak windows",
    ], views  # B2
    # B3: one row for the experiment: its label above one full-width dropdown, aligned; saved patterns are offered by name
    rows = page.locator(".kabal-xrd-cmp-pattern-row")
    assert rows.count() == 1
    assert [t.strip() for t in rows.first.locator("select option").all_inner_texts()][:2] == [
        "Active processing",
        "Raw (as measured)",
    ]
    label_box = rows.first.locator(".kabal-xrd-cmp-pattern-label").bounding_box()
    sel_box = rows.first.locator("select").bounding_box()
    assert (
        label_box is not None
        and sel_box is not None
        and label_box["y"] + label_box["height"] <= sel_box["y"] + 2
        and abs(label_box["x"] - sel_box["x"]) < 12
    )
    label_text = _deep_text(page, ".kabal-xrd-cmp-pattern-label")
    assert "BBB1" in label_text and "…" not in label_text, label_text  # the experiment name is readable, not cut
    # round 1128 (9a9ed83): the window navigator is in the view toolbar attached to the plot, no longer in the side panel
    win = page.locator(".kabal-xrd-cmp-toolbar .kabal-xrd-win-nav").first.bounding_box()
    panel = page.locator(".kabal-xrd-cmp-toolbar").first.bounding_box()
    assert (
        win is not None and panel is not None and win["x"] + win["width"] <= panel["x"] + panel["width"] + 1
    ), (win, panel)  # the window navigator fits its toolbar
    # B4: the phase picker has a search and a list; a ticked phase shows its colour and name
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-refs")
    page.locator(".kabal-xrd-cmp-ref-search input").first.fill("si")
    page.locator(".kabal-xrd-cmp-ref-checks input").first.check()
    visual_wait.idle(page)
    assert "Si list" in _deep_text(page, ".kabal-xrd-cmp-ref-legend")
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_compare_xrd_controls.png"), full_page=True)
    # B5: phase evolution with that phase
    page.locator(".kabal-xrd-view-select select").first.select_option(label="Phase evolution")
    visual_wait.idle(page)
    info = _plot_info(page, ".kabal-compare-main-container")
    assert info["xtitle"] == "Potential (V)" and info["traces"] == 9, info  # the phase line + 8 legend keys
    assert "order of measurement" in _deep_text(page, ".kabal-xrd-notes")
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_phase_evolution.png"), full_page=True)
    # the pattern choice: Raw from the dropdown
    page.locator(".kabal-xrd-view-select select").first.select_option(label="Cascade")
    visual_wait.idle(page)
    rows.first.locator("select").select_option(label="Raw (as measured)")
    visual_wait.idle(page, start_timeout_ms=500)
    _no_page_scroll(page)


def test_visual_workspace_save_processed_pattern_holder_background_stars_and_dashboard_recipe(
    page: Page, ux_server: str, tmp_path: Path
) -> None:
    from kabal.core.xrd.processing import (
        ProcessingParams,  # noqa: F401  (documents what the test saves)
    )

    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    _open_row(page, "BBB1")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    _wait_count(page, ".kabal-xrd-ws-main .js-plotly-plot", 1)
    visual_wait.idle(page)
    # C4 (redesigned): ONE star at the top right of the scan title, whatever tab is open (the per-plot heads are gone)
    for tab in ("Pattern", "Peaks", "Phases"):
        page.locator(".kabal-xrd-tabs").get_by_text(tab, exact=True).first.click()
        visual_wait.idle(page, start_timeout_ms=500)
        assert page.locator(".kabal-xrd-title-row .kabal-star-btn:visible").count() == 1, tab
        assert page.locator(".kabal-xrd-plot-head").count() == 0, tab
    page.locator(".kabal-xrd-tabs").get_by_text("Processing", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    # C3: only scans tagged as background are offered (none here: only "None")
    visual_wait.open_section(page, "kabal-xrd-sec-instrument")
    assert [t.strip() for t in page.locator(".kabal-xrd-sec-instrument select option").all_inner_texts()][:1] == [
        "None"
    ]
    assert page.locator(".kabal-xrd-sec-instrument select option").count() == 1
    assert "No scan is tagged" in _deep_text(page, ".kabal-xrd-bg-note")
    # C1: one baseline section; choosing SNIP previews it live
    page.locator(".kabal-xrd-sec-baseline select").first.select_option(label="SNIP")
    visual_wait.idle(page, start_timeout_ms=500)
    assert _plot_info(page, ".kabal-xrd-sec-comparison")["traces"] == 3  # pattern + the chosen baseline + its residual
    # C2: save the processed pattern, then choose it
    visual_wait.open_section(page, "kabal-xrd-sec-save")
    page.locator(".kabal-xrd-save-name input").first.fill("SNIP 60")
    page.locator(".kabal-xrd-save-version button").first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    assert "Saved" in _deep_text(page, ".kabal-xrd-save-msg")
    versions = page.locator(".kabal-xrd-version-select select option").all_inner_texts()
    assert versions == ["Active processing", "SNIP 60 (saved)"], versions
    page.locator(".kabal-xrd-version-select select").first.select_option(label="SNIP 60 (saved)")
    visual_wait.idle(page, start_timeout_ms=500)
    assert "· SNIP 60 it." in _deep_text(page, ".kabal-xrd-active-processing")  # the saved recipe, named in the Version dropdown
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_workspace_processing.png"), full_page=True)
    _no_page_scroll(page)
    page.locator(".kabal-expanded-close-btn button").first.click()
    page.wait_for_selector(".kabal-xrd-card", timeout=10000)
