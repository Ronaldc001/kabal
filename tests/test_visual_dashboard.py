"""Phase 10 step 10.4 visual tests: the Dashboard view in a real browser (picker, grid sizes, empty state, library).

Every claim is read from the DOM; screenshots go to ``test-artifacts/`` (dashboard_empty.png, dashboard_grid.png,
dashboard_grid_1280.png, dashboard_resized.png).
"""

from __future__ import annotations

import _thread
import contextlib
import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import panel as pn
import pytest
from playwright.sync_api import Page, expect

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.evolution_fixtures import create_evolution_experiment

pytestmark = [pytest.mark.visual]

ARTIFACTS = Path("test-artifacts")
IDS = ["EXP-A", "EXP-B"]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout() -> Generator[None, None, None]:
    timer = threading.Timer(60.0, lambda: _thread.interrupt_main())
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@pytest.fixture(autouse=True)
def configure_page(page: Page) -> None:
    page.set_default_timeout(10000)
    page.set_default_navigation_timeout(10000)
    visual_wait.install(page)


def _serve(db_file: Path) -> tuple[Any, str]:
    port = _free_port()
    server = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port, show=False, threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )  # fmt: skip
    time.sleep(1.0)
    return server, f"http://127.0.0.1:{port}"


def _stop(server: Any) -> None:
    with contextlib.suppress(Exception):
        server.stop()
        if hasattr(server, "join"):
            server.join(timeout=3.0)


def _project(tmp_path: Path, name: str) -> Path:
    db_file = tmp_path / name
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.05)
    db.set_meta("last_viewed_experiment_id", "EXP-A")
    db.close()
    return db_file


def _spec(kind: str) -> ps.PlotSpec:
    spec = ps.default_spec(kind, [ps.ExperimentRef(i, i) for i in IDS])
    return ps.PlotSpec(**{**spec.__dict__, "direction": "discharge"})


@pytest.fixture()
def empty_server(tmp_path: Path) -> Generator[str, None, None]:
    server, url = _serve(_project(tmp_path, "empty.batdb"))
    try:
        yield url
    finally:
        _stop(server)


@pytest.fixture()
def grid_server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = _project(tmp_path, "grid.batdb")
    db = ProjectDatabase.open(db_file)
    store = DashboardStore(CatalogManager(db))
    other = store.create_dashboard("Second one")
    store.add_panel(other.dashboard_id, _spec("retention"))
    d = store.create_dashboard("V2S3 cathodes", columns=2)
    for kind, (w, h) in (("profile", (1, 1)), ("dqdv", (1, 1)), ("capacity_ce", (2, 1)), ("retention", (2, 2))):
        store.add_panel(d.dashboard_id, _spec(kind), w=w, h=h)
    store.set_last_dashboard_id(d.dashboard_id)
    db.close()
    server, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(server)


def _open_app(page: Page, url: str, size: tuple[int, int] = (1903, 960)) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.goto(url, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    visual_wait.idle(page, start_timeout_ms=1000)


def _to_dashboard(page: Page) -> None:
    page.locator(".kabal-mode-switcher button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)


def _wait_count(page: Page, selector: str, n: int, *, exact: bool = False, timeout_s: float = 20.0) -> None:
    """Wait until the locator (it pierces shadow roots) matches ``n`` elements (at least ``n`` unless ``exact``)."""
    deadline = time.monotonic() + timeout_s
    count = 0
    while time.monotonic() < deadline:
        count = page.locator(selector).count()
        if count == n if exact else count >= n:
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"{selector}: {count} elements, wanted {'exactly ' if exact else 'at least '}{n}")


def _boxes(page: Page) -> list[dict[str, float]]:
    out = []
    for i in range(page.locator(".kabal-dash-panel").count()):
        box = page.locator(".kabal-dash-panel").nth(i).bounding_box()
        assert box is not None
        out.append({"x": box["x"], "y": box["y"], "w": box["width"], "h": box["height"]})
    return out


def _deep_text(page: Page, selector: str) -> str:
    return str(
        page.locator(selector).first.evaluate(
            """el => { let t = ''; const walk = (n) => { if (n.nodeType === 3) { t += n.textContent + ' '; return; }
                if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes.forEach(walk); }; walk(el); return t; }"""
        )
    )


def _drawn(page: Page, n: int) -> None:
    _wait_count(page, ".kabal-dash-panel .js-plotly-plot", n)
    visual_wait.idle(page)


def test_visual_mode_switch_empty_state_and_creating_a_dashboard(page: Page, empty_server: str) -> None:
    _open_app(page, empty_server)
    labels = [t.replace("✓", "").strip() for t in page.locator(".kabal-mode-switcher button").all_inner_texts()]
    assert labels == ["Experiment", "Compare", "Dashboard"], labels
    box = page.locator(".kabal-mode-switcher").first.bounding_box()
    assert box is not None and box["width"] >= 300  # the three buttons fit

    collapse_before = page.locator(".kabal-library-collapse-btn").count()
    assert collapse_before == 1  # the library is open
    _to_dashboard(page)
    assert "No dashboards yet" in _deep_text(page, ".kabal-dash-empty")
    assert "Add panels with ☆ in Experiment or Compare" in _deep_text(page, ".kabal-dash-empty")
    expect(page.locator(".kabal-dash-empty-new button").first).to_be_visible()
    assert page.locator(".kabal-dash-panel").count() == 0
    assert page.locator(".kabal-library-collapse-btn").count() == 0 and page.locator(".kabal-library-expand-btn").count() == 1  # collapsed
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "dashboard_empty.png"))

    page.locator(".kabal-dash-empty-new button").first.click()
    page.wait_for_selector(".kabal-dash-dialog", state="visible")
    page.locator(".kabal-dash-dialog-ok button").first.click()  # empty name: an error, the dialog stays
    _wait_count(page, ".kabal-dash-dialog-error", 1)
    page.wait_for_timeout(300)
    assert "Enter a name" in _deep_text(page, ".kabal-dash-dialog-error")
    page.locator(".kabal-dash-name input").first.fill("DRT evolution ZQ6")
    page.locator(".kabal-dash-dialog-ok button").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-dash-dialog", state="hidden")
    assert "is empty" in _deep_text(page, ".kabal-dash-empty")
    assert "Add panels with ☆ in Experiment or Compare." in _deep_text(page, ".kabal-dash-empty")
    assert "DRT evolution ZQ6" in page.locator(".kabal-dash-picker select").first.inner_text()

    page.locator(".kabal-mode-switcher button:has-text('Experiment')").first.click()
    visual_wait.idle(page)
    assert page.locator(".kabal-library-collapse-btn").count() == collapse_before  # the library is back
    assert page.locator(".kabal-dashboard-view").count() == 0 or not page.locator(".kabal-dashboard-view").first.is_visible()


@pytest.mark.parametrize("size", [(1903, 960), (1280, 720)])
def test_visual_grid_places_panels_by_size_and_draws_every_plot(page: Page, grid_server: str, size: tuple[int, int]) -> None:
    _open_app(page, grid_server, size)
    _to_dashboard(page)
    _drawn(page, 4)
    assert page.locator(".kabal-dash-panel").count() == 4
    b = _boxes(page)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "horizontal scroll"
    # 1x1 + 1x1 share a row; 2x1 and 2x2 take the full grid width on their own rows
    gap = b[1]["x"] - (b[0]["x"] + b[0]["w"])
    assert abs(b[0]["y"] - b[1]["y"]) < 2 and gap >= 0
    full = b[2]["w"]
    assert abs(full - (b[0]["w"] + b[1]["w"] + gap)) < 3  # 2x1 = both cells + the gap
    assert b[2]["y"] >= b[0]["y"] + b[0]["h"] - 1 and b[3]["y"] >= b[2]["y"] + b[2]["h"] - 1 and abs(b[3]["w"] - full) < 3
    # the plot aspect follows the size: (4w):(3h)
    for i, (w, h) in enumerate(((1, 1), (1, 1), (2, 1), (2, 2))):
        p = page.locator(".kabal-dash-panel").nth(i).locator(".js-plotly-plot").first.bounding_box()
        assert p is not None and abs(p["width"] / p["height"] - (4 * w) / (3 * h)) < 0.08, (w, h, p)
    first = _deep_text(page, ".kabal-dash-panel >> nth=0")
    assert "Voltage profile · Cell A, Cell B" in first and "all cycles · discharge · mAh" in first
    assert "dQ/dV" in _deep_text(page, ".kabal-dash-panel >> nth=1")
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / ("dashboard_grid.png" if size[0] > 1500 else "dashboard_grid_1280.png")), full_page=True)


def test_visual_size_menu_picker_and_columns(page: Page, grid_server: str) -> None:
    _open_app(page, grid_server)
    _to_dashboard(page)
    _drawn(page, 4)
    before = _boxes(page)
    page.locator(".kabal-dash-panel >> nth=0 >> .kabal-dash-size select").first.select_option("2×1")
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    after = _boxes(page)
    assert after[0]["w"] > before[0]["w"] * 1.8, (before[0], after[0])  # the card now spans both columns
    _drawn(page, 4)
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "dashboard_resized.png"), full_page=True)

    # the size was stored: it survives a reload
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(".kabal-exp-row")
    visual_wait.idle(page, start_timeout_ms=1000)
    _to_dashboard(page)
    _drawn(page, 4)
    assert _boxes(page)[0]["w"] > before[0]["w"] * 1.8

    # picker: the other dashboard has one panel; back again keeps the layout
    page.locator(".kabal-dash-picker select").first.select_option(label="Second one")
    visual_wait.idle(page)
    _wait_count(page, ".kabal-dash-panel", 1, exact=True)
    page.locator(".kabal-dash-picker select").first.select_option(label="V2S3 cathodes")
    visual_wait.idle(page)
    _wait_count(page, ".kabal-dash-panel", 4, exact=True)
    _drawn(page, 4)

    # columns: 3 columns makes the 1x1 cards narrower
    narrow = _boxes(page)[1]["w"]
    page.locator(".kabal-dash-columns button:has-text('3')").first.click()
    visual_wait.idle(page)
    _drawn(page, 4)
    assert _boxes(page)[1]["w"] < narrow


# --------------------------------------------------------------------------------------------- step 10.5: ☆ and Edit


def _star(page: Page, card_title: str) -> Any:
    return page.locator(f".kabal-plot-card:has-text('{card_title}') .kabal-star-btn button").first


def test_visual_star_dialog_dashboard_and_edit_round_trip(page: Page, empty_server: str) -> None:
    _open_app(page, empty_server)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)

    # the star sits in the header of the cycling cards, inside the card and clear of the Expand button
    card = page.locator(".kabal-plot-card:has-text('Voltage profile')").first
    star = _star(page, "Voltage profile")
    expect(star).to_be_visible()
    sb, eb, cb = star.bounding_box(), card.locator(".kabal-expand-btn").first.bounding_box(), card.bounding_box()
    assert sb and eb and cb and sb["x"] >= cb["x"] and sb["x"] + sb["width"] <= eb["x"] + 1 and sb["x"] + sb["width"] <= cb["x"] + cb["width"]
    assert star.inner_text().strip() == "☆"

    star.click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
    assert "Voltage profile · Cell A" in _deep_text(page, ".kabal-add-dash-what")
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "dashboard_add_dialog.png"))
    page.locator(".kabal-add-dash-new-name input").first.fill("V2S3 cathodes")
    page.locator(".kabal-add-dash-title input").first.fill("Cell A profile")
    page.locator(".kabal-add-dash-ok button").first.click()
    page.wait_for_selector(".kabal-add-dash-done", state="visible")
    assert "Added to" in _deep_text(page, ".kabal-add-dash-done") and "V2S3 cathodes" in _deep_text(page, ".kabal-add-dash-done")
    page.locator(".kabal-add-dash-open button").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _drawn(page, 1)
    assert page.locator(".kabal-dash-panel").count() == 1
    assert "Cell A profile" in _deep_text(page, ".kabal-dash-panel >> nth=0")
    page.screenshot(path=str(ARTIFACTS / "dashboard_added.png"))

    # Edit: the Experiment view opens with the panel's state and an edit banner
    page.locator(".kabal-dash-edit button").first.click()
    page.wait_for_selector(".kabal-edit-banner", state="visible", timeout=15000)
    visual_wait.idle(page)
    assert "Editing panel" in _deep_text(page, ".kabal-edit-banner") and "Cell A profile" in _deep_text(page, ".kabal-edit-banner")
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    page.screenshot(path=str(ARTIFACTS / "dashboard_edit_banner.png"))
    page.locator(".kabal-exp-controls-bar button:has-text('One')").first.click()  # Cycles: One
    visual_wait.idle(page)
    page.locator(".kabal-edit-update button").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _drawn(page, 1)
    assert _deep_text(page, ".kabal-edit-banner").strip() == "" or not page.locator(".kabal-edit-banner").first.is_visible()
    assert "cycle 1" in _deep_text(page, ".kabal-dash-panel >> nth=0")  # the panel now shows one cycle
    page.screenshot(path=str(ARTIFACTS / "dashboard_updated.png"))

    # back in Experiment the card shows the filled star for the recipe that is in the dashboard (Cycles: One, as saved)
    page.locator(".kabal-mode-switcher button:has-text('Experiment')").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    assert _star(page, "Voltage profile").inner_text().strip() == "★"


def test_visual_compare_cards_and_one_plot_have_a_star(page: Page, empty_server: str) -> None:
    _open_app(page, empty_server)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(0).check()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(1).check()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=20000)
    assert page.locator(".kabal-dashboard-card .kabal-star-btn button").count() >= 4
    first = page.locator(".kabal-dashboard-card .kabal-star-btn button").first
    expect(first).to_be_visible()
    card = page.locator(".kabal-dashboard-card").first
    sb, eb, cb = first.bounding_box(), card.locator("button:has-text('Expand')").first.bounding_box(), card.bounding_box()
    assert sb and eb and cb and sb["x"] + sb["width"] <= eb["x"] + 1 and sb["x"] >= cb["x"]
    page.locator(".kabal-layout-mode-btn button:has-text('One plot')").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=15000)
    one_star = page.locator(".kabal-controls-card .kabal-star-btn button, .kabal-star-btn button:visible").first
    expect(one_star).to_be_visible()
    first_dash = page.locator(".kabal-dashboard-container .kabal-star-btn button")
    assert first_dash.count() == 0 or not first_dash.first.is_visible()  # the Dashboard layout's stars are hidden in One plot
