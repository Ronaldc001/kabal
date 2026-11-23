"""Timing of the Compare One-plot DRT views on the local real data (ZQ6 = 1-3M and T02 = 1-8M), cold and cached.

A measurement, not a regression test: it prints how long each step takes (pytest -s) and only asserts that the views
appear. It is skipped without ``tests/data/local_mpr``. It imports the files, so it runs far longer than the 60 s limit
of the other visual tests; its own limits are set below (a deliberate, documented exception to the 60 s rule).
"""

from __future__ import annotations

import _thread
import contextlib
import threading
import time
from collections.abc import Generator
from pathlib import Path

import panel as pn
import pytest
from playwright.sync_api import Page, expect

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.test_visual_drt import _free_port
from tests.test_visual_drt_evolution import (  # noqa: F401
    _cmp_plot,
    _cmp_view,
    _Marks,
    configure_page_timeouts,
)

LOCAL_MPR_DIR = Path(__file__).parent / "data" / "local_mpr"
FOLDERS = ("1-3M V2S3 Li2S", "1-8M V2S3 Li2S")
LIMIT_S = 600.0

#: this test is about other features and uses controls that are folded by default: open every side-panel card (see conftest)
CARDS_OPEN = True

pytestmark = [
    pytest.mark.visual,
    pytest.mark.timeout(LIMIT_S),
    pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present"),
]


@pytest.fixture(autouse=True)
def enforce_test_timeout() -> Generator[None, None, None]:
    """Replaces the 60 s limit of the other visual tests (this test imports real files)."""
    timer = threading.Timer(LIMIT_S, lambda: _thread.interrupt_main())
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@pytest.fixture()
def real_server(tmp_path: Path) -> Generator[tuple[str, float], None, None]:
    """App server on a project with the real ZQ6 and T02 experiments; also yields the import time (s)."""
    for name in FOLDERS:
        if not (LOCAL_MPR_DIR / name).exists():
            pytest.skip(f"{name} not present")
    db_file = tmp_path / "real_compare.batdb"
    db = ProjectDatabase.create_new(db_file)
    t0 = time.perf_counter()
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)
    for name in FOLDERS:
        files = [f for f in (LOCAL_MPR_DIR / name).rglob("*.*") if f.is_file()]
        res = service.import_files(files, skip_hash_duplicates=True, skip_format_duplicates=True)
        assert len(res.imported_experiment_ids) == 1
    imported_s = time.perf_counter() - t0
    db.close()
    port = _free_port()
    server = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port, show=False, threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )  # fmt: skip
    time.sleep(1.0)
    try:
        yield f"http://127.0.0.1:{port}", imported_s
    finally:
        with contextlib.suppress(Exception):
            server.stop()
            if hasattr(server, "join"):
                server.join(timeout=3.0)


def _wait_idle(page: Page) -> None:
    """Idle again (no busy indicator); generous limit because the cold DRT compute of 19 spectra takes a while."""
    page.wait_for_timeout(300)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=240_000)
    # a Compare load runs without the overlay (b700a56) and marks the page as working: a plot chosen meanwhile is drawn after it
    page.wait_for_selector("body:not(.kabal-working)", timeout=240_000)


def _round(page: Page, url: str, marks: _Marks, tag: str) -> None:
    """Open Compare with both experiments, One plot, DRT, Compute, then Cascade, Heatmap and Peak tracking."""
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector(".kabal-exp-row")
    page.wait_for_selector("body:not(.kabal-busy)")
    marks.mark(f"{tag}: load the app")
    page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-main-container")
    boxes = page.locator(".kabal-exp-row input[type='checkbox']")
    for i in range(boxes.count()):
        if not boxes.nth(i).is_checked():
            boxes.nth(i).check()
            page.wait_for_timeout(100)
    _wait_idle(page)
    marks.mark(f"{tag}: Compare, select both experiments")
    _wait_idle(page)
    visual_wait.compare_plot(page, "DRT")
    _wait_idle(page)
    card = page.locator(".kabal-one-drt-card").first
    expect(card).to_be_visible()
    marks.mark(f"{tag}: One plot, DRT card")
    card.locator("button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-compare-main-container .js-plotly-plot")
    _wait_idle(page)
    marks.mark(f"{tag}: Compute DRT, overlay shown")
    plot = _cmp_plot(page)

    def until(js: str, what: str) -> None:
        """Wait (polling the figure in the browser) until ``js`` is true for the plot."""
        waited = 0
        while not plot.evaluate(f"gd => !!({js})"):
            page.wait_for_timeout(100)
            waited += 100
            state = plot.evaluate(
                "gd => ({ n: gd.data.length, types: Array.from(new Set(gd.data.map(t => t.type + ':' + t.mode))), ann: (gd.layout.annotations || []).map(a => a.text).slice(0, 5) })"
            )
            assert waited < 120_000, f"{what}: not shown after 120 s; figure now: {state}"

    _cmp_view(page, card, "Cascade")
    until("(gd.layout.annotations || []).some(a => a.text && /^(After|Before)/.test(a.text))", "cascade")
    marks.mark(f"{tag}: Cascade")
    _cmp_view(page, card, "Heatmap")
    until("gd.data.some(t => t.type === 'heatmap')", "heatmap")
    marks.mark(f"{tag}: Heatmap")
    _cmp_view(page, card, "Peak tracking")
    until(
        "!gd.data.some(t => t.type === 'heatmap') && (gd.data.some(t => t.mode === 'markers+text' || t.mode === 'markers')"
        " || (gd.layout.annotations || []).some(a => a.text && /No named|No tracks/.test(a.text)))",
        "peak tracking",
    )
    marks.mark(f"{tag}: Peak tracking")
    _cmp_view(page, card, "Overlay")
    marks.mark(f"{tag}: back to Overlay")


def test_compare_one_plot_timing_on_real_jj6_and_r02_cold_and_cached(
    page: Page, real_server: tuple[str, float]
) -> None:
    url, imported_s = real_server
    page.set_default_timeout(180_000)
    page.set_default_navigation_timeout(180_000)
    page.set_viewport_size({"width": 1903, "height": 960})
    marks = _Marks()
    try:
        _round(page, url, marks, "cold (no DRT results stored)")
        _round(page, url, marks, "cached (results in the project)")
    finally:
        marks.report(
            f"Compare One plot on real ZQ6 + T02 (import into the project took {imported_s:.1f} s, not counted)"
        )
