"""UX round 4 visual tests: CIFs added in Compare, the searchable measured-reference picker, cascade with CIF + measured reference.
Claims are read from the DOM; screenshots go to ``test-artifacts/`` (ux4_*.png)."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xrd import phases as ph
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    _plot_info,
    _serve,
    _stop,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_ux import _tick, _xrd_scan

pytestmark = [pytest.mark.visual]


def _project(tmp_path: Path) -> Path:
    db_file = tmp_path / "ux4.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="MIX one", batch="B21", cell_id="MIX1")
    svc = XrdService(cat)
    parsed, kw = _xrd_scan("op0", 28.4, 41, 0.5)
    svc.store.add_scan(parsed, batch="B21", scan_type="ex-situ", experiment_id="EXP-0001", **kw)
    for i, (name, batch) in enumerate((("pristine reagent", None), ("precursor", "B21"))):
        parsed, _ = _xrd_scan(name, 28.2 + 0.05 * i, 50 + i)
        svc.store.add_scan(parsed, batch=batch, scan_type="pristine", name=name)
    db.close()
    return db_file


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


@pytest.fixture()
def cif_file(tmp_path: Path) -> Path:
    from tests.test_xrd_phases import SI_CIF

    path = tmp_path / "Si.cif"
    path.write_text(SI_CIF, encoding="utf-8")
    return path


def _to_cascade(page: Page) -> None:
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "MIX1")
    visual_wait.compare_plot(page, "XRD cascade")
    _wait_count(page, ".kabal-one-plot .js-plotly-plot", 1)
    visual_wait.idle(page)


def _upload_cif(page: Page, cif: Path, name: str) -> None:
    page.locator(".kabal-xrd-cmp-ref-file input[type=file]").first.set_input_files(str(cif))
    page.locator(".kabal-xrd-cmp-ref-name input").first.fill(name)
    page.locator(".kabal-xrd-cmp-ref-add button").first.click()
    deadline = 15.0
    while deadline > 0 and "Added" not in _deep_text(page, ".kabal-xrd-cmp-ref-msg"):
        page.wait_for_timeout(200)
        deadline -= 0.2
    # one file added: "Added 1 reference to the library: 'name'." (wording of 9dda96d, several files at once)
    assert f"Added 1 reference to the library: '{name}'." in _deep_text(page, ".kabal-xrd-cmp-ref-msg")
    visual_wait.idle(page)


def test_visual_a_cif_added_in_compare_is_listed_in_compare_and_in_the_experiment_phases_tab(
    page: Page, server: str, cif_file: Path
) -> None:
    assert ph.cif_available()
    _open_app(page, server)
    ARTIFACTS.mkdir(exist_ok=True)
    _to_cascade(page)
    assert "Si standard" not in _deep_text(page, ".kabal-xrd-cmp-refs")
    _upload_cif(page, cif_file, "Si standard")
    assert "Si standard" in _deep_text(page, ".kabal-xrd-cmp-ref-checks")  # listed at once in Compare
    page.screenshot(path=str(ARTIFACTS / "ux4_compare_cif_added.png"), full_page=True)
    # the Experiment view: a sample-only scan, its workspace, the Phases tab: the same library
    page.locator(".kabal-mode-switcher button:has-text('Experiment')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xrd-row").filter(has_text="pristine reagent").first.locator("button").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-tabs").get_by_text("Phases", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    visual_wait.open_section(page, "kabal-xrd-sec-refs")
    assert "Si standard" in _deep_text(page, ".kabal-xrd-refs")
    page.screenshot(path=str(ARTIFACTS / "ux4_experiment_phases_lists_it.png"), full_page=True)


def _meas_items(page: Page) -> list[str]:
    return [t.strip() for t in page.locator(".kabal-xrd-meas-combo .item:visible").all_inner_texts()]


def test_visual_measured_reference_picker_searches_and_cascade_draws_cif_and_measured_reference(
    page: Page, server: str, cif_file: Path
) -> None:
    _open_app(page, server)
    ARTIFACTS.mkdir(exist_ok=True)
    _to_cascade(page)
    _upload_cif(page, cif_file, "Si standard")
    page.locator(".kabal-xrd-cmp-ref-checks label", has_text="Si standard").first.locator("input").check()
    visual_wait.idle(page)
    assert _plot_info(page, ".kabal-one-plot")["traces"] == 2  # the pattern + the CIF band
    combo = page.locator(".kabal-xrd-meas-combo input").first
    combo.click()  # a click shows the FULL list (like the dashboard picker)
    page.wait_for_selector(".kabal-xrd-meas-combo .item", state="visible", timeout=10000)
    full = _meas_items(page)
    assert (
        len(full) == 3
        and any("pristine reagent" in t for t in full)
        and any("precursor" in t for t in full)
        and any("op0" in t for t in full)
    ), full
    combo.fill("prec")  # typing filters
    page.wait_for_timeout(200)
    assert len(_meas_items(page)) == 1 and "precursor" in _meas_items(page)[0], _meas_items(page)
    page.screenshot(path=str(ARTIFACTS / "ux4_measured_picker_filtered.png"))
    page.keyboard.press("Enter")
    visual_wait.idle(page)
    _wait_count(page, ".kabal-xrd-meas-chip", 1)
    assert "precursor" in _deep_text(page, ".kabal-xrd-meas-list")
    info = _plot_info(page, ".kabal-one-plot")
    assert (
        info["traces"] == 3
        and "Si standard" in info["names"]
        and any((n or "") == "precursor" for n in info["names"])  # 1123e: the display name, no "(measured)"
    ), info
    # a second measured reference: the list opens in full again, the chosen scan is still offered
    combo.click()
    page.wait_for_selector(".kabal-xrd-meas-combo .item", state="visible", timeout=10000)
    assert len(_meas_items(page)) == 3
    page.locator(".kabal-xrd-meas-combo .item", has_text="pristine reagent").first.click()
    visual_wait.idle(page)
    _wait_count(page, ".kabal-xrd-meas-chip", 2)
    assert _plot_info(page, ".kabal-one-plot")["traces"] == 4
    page.screenshot(path=str(ARTIFACTS / "ux4_cascade_cif_and_measured_sticks.png"), full_page=True)
    # as the scaled pattern: the measured references become lines with many points (sticks have 3 points per line)
    page.locator(".kabal-xrd-meas-mode button", has_text="profile").first.click()  # 1123j: "Draw as profile" is an opt-in (sticks by default)
    visual_wait.idle(page)
    sizes = page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(
        "gd => gd.data.filter(d => d.meta && d.meta.kabal_ref).map(d => [d.name, d.x.length])"
    )
    by_name = dict(sizes)
    assert (
        by_name["precursor"] > 100
        and by_name["pristine reagent"] > 100
        and by_name["Si standard"] < 100
    ), by_name
    page.screenshot(path=str(ARTIFACTS / "ux4_cascade_cif_and_measured_pattern.png"), full_page=True)
    # remove one
    page.locator(".kabal-xrd-meas-chip").first.locator("button").first.click()
    visual_wait.idle(page)
    _wait_count(page, ".kabal-xrd-meas-chip", 1)
    assert _plot_info(page, ".kabal-one-plot")["traces"] == 3
