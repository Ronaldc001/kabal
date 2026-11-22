"""2026-11-21 (third round) at 1280 px: each new control, on synthetic XPS samples with known fits (Li2S : PS4 = 2 : 1) and, for the XRD
cascade / heatmap labels, on the user's local XRD patterns (skipped without them; states typed by ``test_visual_xrd_1120_labels``).

Screenshots ``test-artifacts/x1121c_*.png``; values read from the figures and the DOM go to ``test-artifacts/x1121c_values.txt``.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.calibration import Calibration
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _step, _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_1120_labels import DATA as XRD_DATA
from tests.test_visual_xrd_1120_labels import SERIES as XRD_SERIES
from tests.test_visual_xrd_1120_labels import _figure, _to_compare, _top_down
from tests.test_visual_xrd_1120_labels import real_server as xrd_server  # noqa: F401
from tests.test_xps_chemical_states import _fit, _sample
from tests.test_xps_workflow_tools import LIBRARY

pytestmark = [pytest.mark.visual]
VALUES = ARTIFACTS / "x1121c_values.txt"
SRC = "B21_050V_Dch_01"


def _log(text: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    with VALUES.open("a", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")


# ---------------------------------------------------------------------------------------------------------------- XPS project


def _project(tmp_path: Path, ticked: bool) -> Path:
    path = tmp_path / "xps_1121c.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    store = XpsStore(cat)
    src = _sample(store, SRC, "discharged", 0.50)
    _sample(store, SRC, "discharged", 0.50, date="2026 11 10")  # a second file of the same sample: every line has two copies
    ids = [src, _sample(store, "B21_100V_Dch_01", "discharged", 1.00), _sample(store, "B21_prist_01", "pristine", 1.65)]
    for aid in ids:
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
        _fit(store, aid)
    _fit(store, src, names=("Li2S", "P-S-P"))  # the second doublet (165.3 eV calibrated) named P-S-P: its library energy is 166.8 eV
    store.save_state_names(LIBRARY)
    second_c1s = [r.key for r in store.sample_regions(src) if r.line == "C 1s"][1]
    store.set_background(src, second_c1s, BackgroundSpec(method="linear"))
    if ticked:  # the Compare selection kept in the project (Phase 10e): the samples come back ticked when the project opens
        cat.set_meta("compare_selection", json.dumps({"experiments": [], "scans": [], "xps": ids}))
    db.close()
    return path


@pytest.fixture()
def xps_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, ticked=False))
    try:
        yield url
    finally:
        _stop(srv)


@pytest.fixture()
def ticked_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, ticked=True))
    try:
        yield url
    finally:
        _stop(srv)


def _open(page: Page, url: str, name: str = SRC) -> None:
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    _open_row(page, name)


def _open_row(page: Page, name: str) -> None:
    page.locator(".kabal-xps-row").filter(has_text=name).first.locator("button").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-card .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)


def _region(page: Page, line: str) -> None:
    page.mouse.move(3, 3)  # a tooltip left open by the last hover would take the click
    page.wait_for_timeout(300)
    page.locator(".kabal-xps-region .bk-btn").filter(has_text=line).first.click(force=True)
    visual_wait.idle(page)


def _shot(page: Page, css: str, name: str) -> None:
    loc = page.locator(css).first
    loc.scroll_into_view_if_needed()
    page.mouse.move(3, 3)
    loc.screenshot(path=str(ARTIFACTS / name))


def test_visual_this_region_and_acquisition_details(page: Page, xps_server: str) -> None:
    VALUES.write_text("", encoding="utf-8", newline="\n")
    _open(page, xps_server)
    _region(page, "C 1s")
    opts = page.locator(".kabal-xps-source select option").all_inner_texts()
    _log(f"This region, C 1s copies: {json.dumps(opts, ensure_ascii=False)}")
    assert len(opts) == 2 and opts[1].endswith("· background") and not opts[0].endswith("background"), opts
    note = _deep_text(page, ".kabal-xps-source-label")
    assert "Quantify uses the copy chosen" in note
    _region(page, "S 2p")
    s2p = page.locator(".kabal-xps-source select option").all_inner_texts()
    _log(f"This region, S 2p copies: {json.dumps(s2p, ensure_ascii=False)}")
    assert s2p[0].endswith("· ✓ fitted"), s2p
    _shot(page, ".kabal-xps-context", "x1121c_p2_this_region.png")
    page.locator(".kabal-xps-details-btn .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-details-row").count() > 0)
    rows = page.locator(".kabal-xps-details-row").all_inner_texts()
    _log("Acquisition details rows: " + json.dumps([" ".join(r.split()) for r in rows], ensure_ascii=False))
    assert len(rows) == 4 and "Use the same, highest-resolution pass energy for fitting across samples." in _deep_text(page, ".kabal-xps-details")
    _shot(page, ".kabal-xps-details-box", "x1121c_p3_acquisition_details.png")


def test_visual_apply_automatic_shirley_to_all_regions(page: Page, xps_server: str) -> None:
    _open(page, xps_server)
    _region(page, "C 1s")
    _step(page, "② Background").click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-bg-all .bk-btn").first.click()
    visual_wait.idle(page)
    ask = " ".join(_deep_text(page, ".kabal-xps-bg-all-note").split())
    _log(f"Auto Shirley, before: {ask}")
    assert "Replace the backgrounds you set on C 1s" in ask
    _shot(page, ".kabal-xps-step-background", "x1121c_p4_auto_shirley_ask.png")
    page.locator(".kabal-xps-bg-all-go .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Automatic Shirley set on" in _deep_text(page, ".kabal-xps-bg-all-note"))
    done = " ".join(_deep_text(page, ".kabal-xps-bg-all-note").split())
    _log(f"Auto Shirley, after: {done}")
    assert "Automatic Shirley set on 4 regions" in done
    _shot(page, ".kabal-xps-step-background", "x1121c_p4_auto_shirley_done.png")


def _table(page: Page) -> str:
    return _deep_text(page, ".kabal-xps-fit-table")


def test_visual_seed_from_chemical_states_and_far_warning(page: Page, xps_server: str) -> None:
    _open(page, xps_server)
    page.set_viewport_size({"width": 1280, "height": 1800})
    _region(page, "S 2p")
    _step(page, "③ Fit").click()
    visual_wait.idle(page)
    _until(page, lambda: "named P-S-P" in _deep_text(page, ".kabal-xps-fit-metrics"))
    far = " ".join(_deep_text(page, ".kabal-xps-fit-metrics").split())
    _log(f"Fit metrics before seeding: {far}")
    assert "S 2p #2: named P-S-P but centred 1.5 eV away from its library energy (166.8 eV)" in far
    _shot(page, ".kabal-xps-step-fit", "x1121c_p5_far_warning.png")
    page.locator(".kabal-xps-fit-seed .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-detect-replace .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "not significant" in _table(page), tries=100)
    table = _table(page)
    _log("Fit table after seeding: " + " | ".join(" ".join(r.split()) for r in table.splitlines() if r.strip()))
    assert "not significant" in table  # round 1122d: the centre window is in the Status hover and in Constraints ▸
    _shot(page, ".kabal-xps-step-fit", "x1121c_p5_seeded.png")


def test_visual_la_shape_in_the_component_details(page: Page, xps_server: str) -> None:
    _open(page, xps_server)
    page.set_viewport_size({"width": 1280, "height": 1800})
    _region(page, "C 1s")
    _step(page, "③ Fit").click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-add .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-shape .bk-btn").filter(has_text="LA (asymmetric)").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-run .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "LA α" in _table(page), tries=100)
    la = _table(page)
    _log("C 1s with LA: " + " | ".join(" ".join(r.split()) for r in la.splitlines() if r.strip()))
    assert page.locator(".kabal-xps-fit-la").first.is_visible()
    _shot(page, ".kabal-xps-step-fit", "x1121c_p8_la_shape.png")


def _tick_all_in_compare(page: Page, plot: bool = True) -> None:
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-xps-checkbox input", state="attached", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-tick-all-library button").first.click()  # every entry in one step (one refresh of the views)
    visual_wait.idle(page)
    _until(page, lambda: all(b.is_checked() for b in page.locator(".kabal-xps-checkbox input").all()))
    if not plot:
        return
    visual_wait.compare_plot(page, "XPS")
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)


def _start(page: Page, url: str, plot: bool = True) -> None:
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    _tick_all_in_compare(page, plot)


def test_visual_lines_chart_and_apply_model_in_compare(page: Page, xps_server: str) -> None:
    _start(page, xps_server)
    page.locator(".kabal-xps-cmp-view .bk-btn").filter(has_text="Chemical states").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-cmp-chart .bk-btn").filter(has_text="Lines").first.click()
    visual_wait.idle(page)
    plot = page.locator(".kabal-one-plot .js-plotly-plot").first
    _until(page, lambda: plot.evaluate("gd => gd.data.length > 0 && gd.data.every(t => t.type === 'scatter')"), tries=100)
    info = plot.evaluate("""gd => ({types: gd.data.map(t => t.type + ':' + t.mode), names: gd.data.map(t => t.name),
        ticks: gd.layout.xaxis.ticktext, margin_t: gd.layout.margin && gd.layout.margin.t, full_t: gd._fullLayout.margin.t,
        title: gd.layout.title && gd.layout.title.text || ''})""")
    small_edit = page.locator(".kabal-one-plot .kabal-legend-edit").count()
    _log(f"Chemical states, Lines: {json.dumps(info, ensure_ascii=False)}; small ✎ icons beside the legend: {small_edit}")
    assert all(t == "scatter:lines+markers" for t in info["types"]) and not info["title"] and small_edit == 0
    page.mouse.move(3, 3)
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "x1121c_p7_lines_chart.png"))
    page.screenshot(path=str(ARTIFACTS / "x1121c_p7_compare_page.png"))
    # Compare: Apply this fit model to ticked samples (Model from = the first sample)
    page.locator(".kabal-xps-cmp-transfer-preview .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "to:" in _deep_text(page, ".kabal-xps-cmp-transfer-table"))
    prev = " ".join(_deep_text(page, ".kabal-xps-cmp-transfer-table").split())
    _log(f"Compare, Apply fit model preview: {prev}")
    assert "replaces its components" in prev
    _shot(page, ".kabal-xps-cmp-transfer", "x1121c_p6_apply_model_compare.png")


def test_visual_apply_model_in_the_experiment_view(page: Page, ticked_server: str) -> None:
    _open(page, ticked_server)  # the three samples are ticked in the Library (the project's stored Compare selection)
    page.set_viewport_size({"width": 1280, "height": 1800})
    _region(page, "S 2p")
    _step(page, "③ Fit").click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-transfer-preview .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-fit-transfer-apply .bk-btn").first.is_visible())
    page.locator(".kabal-xps-fit-transfer-apply .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Model applied" in _deep_text(page, ".kabal-xps-fit-transfer-table"), tries=150)
    done = " ".join(_deep_text(page, ".kabal-xps-fit-transfer-table").split())
    _log(f"Experiment, Apply fit model result: {done}")
    assert "Model applied and refitted in 2 samples" in done
    _shot(page, ".kabal-xps-fit-transfer", "x1121c_p6_apply_model_experiment.png")


# ---------------------------------------------------------------------------------------------------------------- XRD labels


def test_visual_xrd_cascade_sample_labels(page: Page, xrd_server: str) -> None:  # noqa: F811
    if not all((XRD_DATA / f).exists() for f, _s, _e in XRD_SERIES.values()):
        pytest.skip("the user's local XRD files are not here")
    from kabal.ui import app_style

    app_style.clear_view_looks()
    _to_compare(page, xrd_server, "Cascade")
    before = _top_down(_figure(page))
    page.locator(".kabal-style-tab-btn .bk-btn").first.click()
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)
    page.locator(".kabal-style-text-btn .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-text-plot select").first.select_option(label="XRD cascade")
    visual_wait.idle(page)
    assert not page.locator(".kabal-text-label-mode").first.is_visible()  # the XRD panel's own selector chooses the mode
    page.locator(".kabal-text-labels-btn .bk-btn").first.click()
    visual_wait.idle(page)
    first = page.locator(".kabal-text-sample-label input").first
    placeholder = first.get_attribute("placeholder")
    first.fill("Fresh electrode")
    first.press("Enter")
    visual_wait.idle(page)
    _until(page, lambda: "Fresh electrode" in _top_down(_figure(page)))
    after = _top_down(_figure(page))
    margin = page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate("gd => [gd.layout.margin.t, gd._fullLayout.margin.t]")
    _log(f"XRD cascade ticks before {before}, after typing for '{placeholder}': {after}; top margin (layout, drawn): {margin}")
    assert after[0] == "Fresh electrode" and after[1:] == before[1:]  # the first field is the top scan (the fields read top down)
    page.mouse.move(3, 3)
    page.screenshot(path=str(ARTIFACTS / "x1121c_p1_xrd_cascade_sample_labels.png"))


def test_visual_xrd_heatmap_sample_labels(page: Page, xrd_server: str) -> None:  # noqa: F811
    if not all((XRD_DATA / f).exists() for f, _s, _e in XRD_SERIES.values()):
        pytest.skip("the user's local XRD files are not here")
    _to_compare(page, xrd_server, "Heatmap vs potential")
    page.locator(".kabal-style-tab-btn .bk-btn").first.click()
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)
    page.locator(".kabal-style-text-btn .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-text-plot select").first.select_option(label="XRD heatmap vs potential")
    visual_wait.idle(page)
    page.locator(".kabal-text-labels-btn .bk-btn").first.click()
    visual_wait.idle(page)
    rows = page.locator(".kabal-text-sample-label input").count()
    _log(f"XRD heatmap: {rows} sample-label fields")
    assert rows == len(XRD_SERIES)
    page.mouse.move(3, 3)
    page.screenshot(path=str(ARTIFACTS / "x1121c_p1_xrd_heatmap_sample_labels.png"))
