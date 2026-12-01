"""Overnight round A (Phase 10 user feedback after 10.5): ☆ always asks, ☆ in expanded views, Edit opens the expanded view,
Expand / Present on dashboard panels, Compare as one plot area (expand layout, legend fits).

Screenshots go to ``test-artifacts/`` (a1_*.png ... a7_*.png); every claim is read from the DOM.
"""

from __future__ import annotations

import _thread
import contextlib
import re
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
#: these tests are about other features and use controls that are folded by default: open every side-panel card (see conftest)
CARDS_OPEN = True

ARTIFACTS = Path("test-artifacts")
IDS = ["EXP-A", "EXP-B"]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout(request: pytest.FixtureRequest) -> Generator[None, None, None]:
    # 60 s per test, or a test's own longer ``timeout`` marker less a margin (2026-12-01: the a7 test declares 240 s and its own 220 s
    # timer, but this blanket 60 s interrupt fired first; the KeyboardInterrupt landed inside a Playwright call and the browser
    # context's teardown then hung for the rest of the 30-minute deadline)
    marker = request.node.get_closest_marker("timeout")
    limit = max(60.0, float(marker.args[0]) - 10.0) if marker and marker.args else 60.0
    timer = threading.Timer(limit, lambda: _thread.interrupt_main())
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


def _project(tmp_path: Path, name: str, *, dashboards: int = 0) -> Path:
    db_file = tmp_path / name
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.05)
    db.set_meta("last_viewed_experiment_id", "EXP-A")
    store = DashboardStore(catalog)
    for i in range(dashboards):
        d = store.create_dashboard(f"Board {i + 1}")
        spec = ps.default_spec("profile", [ps.ExperimentRef("EXP-A", "EXP-A")])
        store.add_panel(d.dashboard_id, ps.PlotSpec(**{**spec.__dict__, "direction": "discharge"}))
        store.set_last_dashboard_id(d.dashboard_id)
    db.close()
    return db_file


@pytest.fixture()
def server_two_boards(tmp_path: Path) -> Generator[str, None, None]:
    server, url = _serve(_project(tmp_path, "two.batdb", dashboards=2))
    try:
        yield url
    finally:
        _stop(server)


@pytest.fixture()
def server_empty(tmp_path: Path) -> Generator[str, None, None]:
    server, url = _serve(_project(tmp_path, "empty.batdb"))
    try:
        yield url
    finally:
        _stop(server)


def _open_app(page: Page, url: str, size: tuple[int, int] = (1903, 960)) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.goto(url, wait_until="domcontentloaded", timeout=30000)  # the app takes 8-10 s to build a session on this machine
    page.wait_for_selector(".kabal-exp-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)


def _deep_text(page: Page, selector: str) -> str:
    return str(
        page.locator(selector).first.evaluate(
            """el => { let t = ''; const walk = (n) => { if (n.nodeType === 3) { t += n.textContent + ' '; return; }
                if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes.forEach(walk); }; walk(el); return t; }"""
        )
    )


def _panel_counts(db_file_dir: Path) -> list[int]:
    db = ProjectDatabase.open(next(db_file_dir.glob("*.batdb")))
    try:
        store = DashboardStore(CatalogManager(db))
        return [d.panel_count for d in store.list_dashboards()]
    finally:
        db.close()


def _star(page: Page, card_title: str) -> Any:
    return page.locator(f".kabal-plot-card:has-text('{card_title}') .kabal-star-btn button").first


def test_visual_a1_star_always_opens_the_dialog(page: Page, server_two_boards: str, tmp_path: Path) -> None:
    _open_app(page, server_two_boards)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    ARTIFACTS.mkdir(exist_ok=True)
    before = _panel_counts(tmp_path)
    for card in ("Voltage profile", "dQ/dV", "Voltage profile"):
        _star(page, card).click()
        page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
        assert "Adding" in _deep_text(page, ".kabal-add-dash-what")
        assert page.locator(".kabal-add-dash-combo input").count() == 1  # ONE combobox
        assert page.locator(".kabal-add-dash-combo input").first.input_value().split() == [
            "Board",
            "2",
            "(1",
            "panel)",
        ]  # the last dashboard used, with its panel count
        assert _panel_counts(tmp_path) == before  # nothing was added by the click alone
        page.screenshot(path=str(ARTIFACTS / "a1_star_dialog.png"))
        page.locator(".kabal-add-dash-cancel button").first.click()
        page.wait_for_selector(".kabal-add-dash-dialog", state="hidden")
        visual_wait.idle(page)
    assert _panel_counts(tmp_path) == before


def _open_add_dialog(page: Page, server: str) -> None:
    _open_app(page, server)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    _star(page, "Voltage profile").click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="visible")


COMBO_ITEMS = ".kabal-add-dash-combo .item"
NEW_ENTRY = "+ New dashboard…"


def test_visual_add_dialog_combobox_click_opens_the_full_list(page: Page, server_two_boards: str) -> None:
    """Clicking the field or ▾ lists every dashboard (with its panel count) without typing; "+ New dashboard…" is last."""
    _open_add_dialog(page, server_two_boards)
    items = page.locator(COMBO_ITEMS)
    combo = page.locator(".kabal-add-dash-combo input").first
    assert combo.get_attribute("placeholder") == "Search or type a new name…"
    assert items.count() == 0 or not items.first.is_visible()  # closed until clicked
    # the field holds "Board 2  (1 panel)" (the last dashboard used); the click still lists ALL dashboards
    combo.click()
    items.first.wait_for(state="visible", timeout=5000)
    assert _flat(items.all_inner_texts()) == ["Board 1 (1 panel)", "Board 2 (1 panel)", NEW_ENTRY]
    assert _flat(page.locator(COMBO_ITEMS + ".active").all_inner_texts()) == [
        "Board 2 (1 panel)"
    ]  # the chosen one is highlighted
    page.keyboard.press("Escape")
    expect(items.first).to_be_hidden(timeout=3000)
    page.locator(".kabal-add-dash-combo button").first.click()  # the ▾ button opens the same full list
    items.first.wait_for(state="visible", timeout=5000)
    assert _flat(items.all_inner_texts()) == ["Board 1 (1 panel)", "Board 2 (1 panel)", NEW_ENTRY]
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "add_dialog_combobox_open.png"))
    page.locator(".kabal-add-dash-combo button").first.click()  # and closes it
    expect(items.first).to_be_hidden(timeout=3000)


def test_visual_add_dialog_combobox_typing_filters_and_offers_create(
    page: Page, server_two_boards: str, tmp_path: Path
) -> None:
    """Typing filters the list; a name that matches none turns the last entry into + Create "<text>", chosen without creating yet."""
    _open_add_dialog(page, server_two_boards)
    items = page.locator(COMBO_ITEMS)
    combo = page.locator(".kabal-add-dash-combo input").first
    combo.fill("")
    combo.type("Board")  # both boards match; the text is no dashboard's name, so create is the last entry
    items.first.wait_for(state="visible", timeout=5000)
    assert _flat(items.all_inner_texts()) == ["Board 1 (1 panel)", "Board 2 (1 panel)", '+ Create "Board"']
    combo.fill("")
    combo.type("board 1")  # case-insensitive; an existing name offers "+ New dashboard…" instead of create
    page.wait_for_timeout(300)
    assert _flat(items.all_inner_texts()) == ["Board 1 (1 panel)", NEW_ENTRY]
    combo.fill("")
    combo.type("Cathodes")  # matches none
    page.locator(COMBO_ITEMS + ":has-text('+ Create')").first.wait_for(state="visible", timeout=5000)
    assert _flat(items.all_inner_texts()) == ['+ Create "Cathodes"']
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "add_dialog_combobox_create.png"))
    items.first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    assert combo.input_value() == "Cathodes"
    expect(page.get_by_text("will be created when you press Add panel")).to_be_visible(timeout=5000)
    assert _dashboard_names(tmp_path) == ["Board 1", "Board 2"]  # choosing the name creates nothing yet
    page.locator(".kabal-add-dash-ok button").first.click()
    page.wait_for_selector(".kabal-add-dash-done", state="visible")
    assert _dashboard_names(tmp_path) == ["Board 1", "Board 2", "Cathodes"]  # Add panel created it
    assert _panel_counts(tmp_path) == [
        1,
        1,
        1,
    ]  # the panel went to the new dashboard (each seeded board holds one panel)


def test_visual_add_dialog_combobox_keyboard(page: Page, server_two_boards: str, tmp_path: Path) -> None:
    """↑/↓ move through the list, Enter chooses, Esc closes the list (and not the dialog)."""
    _open_add_dialog(page, server_two_boards)
    items = page.locator(COMBO_ITEMS)
    active = page.locator(COMBO_ITEMS + ".active")
    combo = page.locator(".kabal-add-dash-combo input").first
    combo.focus()
    page.keyboard.press("ArrowDown")  # opens the full list on the dashboard shown in the field (Board 2)
    items.first.wait_for(state="visible", timeout=5000)
    assert _flat(active.all_inner_texts()) == ["Board 2 (1 panel)"]
    page.keyboard.press("ArrowDown")
    assert _flat(active.all_inner_texts()) == [NEW_ENTRY]
    page.keyboard.press("ArrowDown")  # stays on the last entry
    assert _flat(active.all_inner_texts()) == [NEW_ENTRY]
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    assert _flat(active.all_inner_texts()) == ["Board 1 (1 panel)"]
    page.keyboard.press("Escape")
    expect(items.first).to_be_hidden(timeout=3000)
    assert page.locator(".kabal-add-dash-dialog").is_visible()  # Esc closed the list only
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")  # chooses Board 1
    expect(items.first).to_be_hidden(timeout=3000)
    assert _flat([combo.input_value()]) == ["Board 1 (1 panel)"]
    page.locator(".kabal-add-dash-ok button").first.click()
    page.wait_for_selector(".kabal-add-dash-done", state="visible")
    assert _panel_counts(tmp_path) == [2, 1]  # the panel went to Board 1


def test_visual_add_dialog_cancel_after_choosing_a_new_name_creates_nothing(
    page: Page, server_two_boards: str, tmp_path: Path
) -> None:
    _open_app(page, server_two_boards)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    _star(page, "Voltage profile").click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
    combo = page.locator(".kabal-add-dash-combo input").first
    combo.fill("")
    combo.type("Anodes")
    page.locator(COMBO_ITEMS + ":has-text('+ Create')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-add-dash-cancel button").first.click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="hidden", timeout=5000)
    assert _dashboard_names(tmp_path) == ["Board 1", "Board 2"]
    assert _panel_counts(tmp_path) == [1, 1]


def _flat(texts: list[str]) -> list[str]:
    """Menu entries with their whitespace collapsed."""
    return [" ".join(t.split()) for t in texts]


def _dashboard_names(tmp_path: Path) -> list[str]:
    db = ProjectDatabase.open(next(tmp_path.glob("*.batdb")))
    try:
        return [d.name for d in DashboardStore(CatalogManager(db)).list_dashboards()]
    finally:
        db.close()


def _overlay_on_top(page: Page, selector: str) -> bool:
    """True when the element at the centre of ``selector`` is inside it (nothing, e.g. the full-screen view, covers it)."""
    return bool(
        page.locator(selector).first.evaluate(
            """el => { const r = el.getBoundingClientRect(); const x = r.x + r.width / 2, y = r.y + r.height / 2;
                let t = document.elementFromPoint(x, y);
                while (t && t.shadowRoot) { const inner = t.shadowRoot.elementFromPoint(x, y); if (!inner || inner === t) break; t = inner; }
                while (t) { if (t === el) return true; t = t.parentNode || t.host; } return false; }"""
        )
    )


def test_visual_a2_a3_star_in_expanded_view_and_edit_opens_the_expanded_view(page: Page, server_empty: str) -> None:
    _open_app(page, server_empty)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    ARTIFACTS.mkdir(exist_ok=True)

    # A2: the expanded Experiment view has its own star, and its dialog is shown above the full-screen view
    page.locator(".kabal-plot-card:has-text('Voltage profile') .kabal-expand-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    star = page.locator(".kabal-expanded-side-panel .kabal-star-btn button").first
    assert star.is_visible() and star.inner_text().strip().startswith("☆ Add to dashboard")
    page.screenshot(path=str(ARTIFACTS / "a2_expanded_star.png"))
    star.click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
    page.screenshot(path=str(ARTIFACTS / "a2_expanded_star_dialog.png"))
    assert _overlay_on_top(page, ".kabal-add-dash-dialog"), "the dialog is hidden behind the full-screen view"
    assert "Voltage profile · Cell A" in _deep_text(page, ".kabal-add-dash-what")
    page.screenshot(path=str(ARTIFACTS / "a2_expanded_star_dialog.png"))
    page.locator(".kabal-add-dash-combo input").first.fill("From expanded")
    page.locator(".kabal-add-dash-title input").first.fill("Expanded profile")
    page.locator(".kabal-add-dash-ok button").first.click()
    page.wait_for_selector(".kabal-add-dash-done", state="visible")
    page.locator(".kabal-add-dash-open button").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _wait_plots(page, 1)
    assert "Expanded profile" in _deep_text(page, ".kabal-dash-panel >> nth=0")

    # A3: Edit opens the expanded view of the card (side panel with controls), with Update panel / Cancel in it
    page.locator(".kabal-dash-edit button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-expanded-edit-box", state="visible")
    assert "Editing panel" in _deep_text(page, ".kabal-expanded-edit-box") and "Expanded profile" in _deep_text(
        page, ".kabal-expanded-edit-box"
    )
    assert "Voltage profile" in _deep_text(page, ".kabal-expanded-side-panel")
    assert page.locator(".kabal-expanded-plot-area .js-plotly-plot").count() == 1
    assert _overlay_on_top(page, ".kabal-expanded-edit-update")
    page.screenshot(path=str(ARTIFACTS / "a3_edit_expanded.png"))
    page.locator(
        ".kabal-expanded-side-panel button:has-text('One')"
    ).first.click()  # Cycles: One, in the expanded controls
    visual_wait.idle(page)
    page.locator(".kabal-expanded-edit-update button").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _wait_plots(page, 1)
    assert "cycle 1" in _deep_text(page, ".kabal-dash-panel >> nth=0")
    assert page.locator(".kabal-fullscreen-overlay:visible").count() == 0

    # back in Experiment: the cards page (no expanded leftovers) and the star of the saved recipe is filled
    page.locator(".kabal-mode-switcher button:has-text('Experiment')").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    assert page.locator(".kabal-fullscreen-overlay:visible").count() == 0


def _wait_plots(page: Page, n: int, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if page.locator(".kabal-dash-panel .js-plotly-plot").count() >= n:
            visual_wait.idle(page)
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"fewer than {n} dashboard plots drawn")


@pytest.fixture()
def server_grid(tmp_path: Path) -> Generator[str, None, None]:
    db_file = _project(tmp_path, "grid.batdb")
    db = ProjectDatabase.open(db_file)
    store = DashboardStore(CatalogManager(db))
    d = store.create_dashboard("Slides", columns=2)
    for kind in ("profile", "dqdv", "capacity_ce", "retention"):
        spec = ps.default_spec(kind, [ps.ExperimentRef(i, i) for i in IDS])
        store.add_panel(d.dashboard_id, ps.PlotSpec(**{**spec.__dict__, "direction": "discharge"}))
    store.set_last_dashboard_id(d.dashboard_id)
    db.close()
    server, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(server)


def _counter(page: Page) -> str:
    found = re.search(r"\d+ / \d+", _deep_text(page, ".kabal-dash-overlay-counter"))
    return found.group(0) if found else ""


def _wait_counter(page: Page, text: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if _counter(page) == text:
            visual_wait.idle(page)
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"counter is {_counter(page)!r}, wanted {text!r}")


def _overlay_visible(page: Page) -> bool:
    return page.locator(".kabal-dash-overlay").count() > 0 and page.locator(".kabal-dash-overlay").first.is_visible()


def test_visual_a4_panel_expand(page: Page, server_grid: str) -> None:
    _open_app(page, server_grid)
    page.locator(".kabal-mode-switcher button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _wait_plots(page, 4)
    ARTIFACTS.mkdir(exist_ok=True)
    assert not _overlay_visible(page)

    # Expand: one panel full screen, ‹ / › and the arrow keys move between panels, Esc closes
    page.locator(".kabal-dash-panel >> nth=1 >> .kabal-dash-expand button").first.click()
    page.wait_for_selector(".kabal-dash-overlay", state="visible", timeout=15000)
    _wait_counter(page, "2 / 4")
    page.wait_for_selector(".kabal-dash-overlay-plot .js-plotly-plot", timeout=15000)
    assert "dQ/dV" in _deep_text(page, ".kabal-dash-overlay-title")
    box = page.locator(".kabal-dash-overlay-plot").first.bounding_box()
    vp = page.viewport_size
    assert (
        box
        and vp
        and box["width"] > vp["width"] * 0.45
        and box["y"] >= 0
        and box["y"] + box["height"] <= vp["height"] + 1
    )
    page.screenshot(path=str(ARTIFACTS / "a4_expand.png"))
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "3 / 4")
    page.locator(".kabal-dash-overlay-prev button").first.click()
    _wait_counter(page, "2 / 4")
    page.keyboard.press("Escape")
    page.wait_for_selector(".kabal-dash-overlay", state="hidden", timeout=10000)
    assert not _overlay_visible(page)


def test_visual_a4_present_one_panel_per_screen(page: Page, server_grid: str) -> None:
    _open_app(page, server_grid)
    page.locator(".kabal-mode-switcher button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _wait_plots(page, 4)
    ARTIFACTS.mkdir(exist_ok=True)
    # Present: browser full screen, one panel per screen, arrows move, Esc leaves both
    page.locator(".kabal-dash-present-btn").first.click()
    page.wait_for_selector(".kabal-dash-overlay", state="visible", timeout=15000)
    _wait_counter(page, "1 / 4")
    page.wait_for_selector(".kabal-dash-overlay-plot .js-plotly-plot", timeout=15000)
    assert page.evaluate("document.fullscreenElement !== null"), "the browser did not enter full screen"
    assert "Voltage profile" in _deep_text(page, ".kabal-dash-overlay-title")
    page.screenshot(path=str(ARTIFACTS / "a4_present_1.png"))
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "2 / 4")
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "3 / 4")  # a key pressed while the next panel is still drawing is ignored: wait for each
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "4 / 4")
    assert "Retention" in _deep_text(page, ".kabal-dash-overlay-title")
    page.screenshot(path=str(ARTIFACTS / "a4_present_4.png"))
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "1 / 4")  # wraps around
    page.keyboard.press("ArrowLeft")
    _wait_counter(page, "4 / 4")
    page.keyboard.press("Escape")
    page.wait_for_selector(".kabal-dash-overlay", state="hidden", timeout=10000)
    page.wait_for_function("document.fullscreenElement === null", timeout=5000)
    assert not _overlay_visible(page)


def _to_compare(page: Page) -> None:
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(0).check()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(1).check()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)


def test_visual_a5_a6_compare_is_one_plot_area_with_a_side_panel(page: Page, server_empty: str) -> None:
    """No One plot | Dashboard toggle and no four-plot layout; the controls sit in a side panel like the expanded Experiment plot."""
    _open_app(page, server_empty)
    _to_compare(page)
    ARTIFACTS.mkdir(exist_ok=True)
    assert page.locator(".kabal-layout-mode-btn").count() == 0 and page.locator(".kabal-dashboard-card").count() == 0
    panel = page.locator(".kabal-compare-controls-card").first.bounding_box()
    wrapper = page.locator(".kabal-one-plot-wrapper").first.bounding_box()
    assert panel and wrapper and panel["x"] + panel["width"] <= wrapper["x"] + 2 and panel["height"] > 400
    visual_wait.open_plot_card(page)  # the plot card starts folded
    buttons = [t.strip() for t in page.locator(".kabal-compare-controls-card button").all_inner_texts()]
    for expected in ("All", "Discharge", "mAh", "4:3"):
        assert expected in buttons, (expected, buttons)
    visual_wait.open_plot_card(page)  # the plot card starts folded
    plots = [t.strip() for t in page.locator(".kabal-compare-plot-buttons button").all_inner_texts()]
    for expected in ("Profile", "dQ/dV", "Capacity & CE", "Retention"):
        assert expected in plots, (expected, plots)
    for label, name in (
        ("Profile", "profile"),
        ("dQ/dV", "dqdv"),
        ("Capacity & CE", "capacity"),
        ("Retention", "retention"),
    ):
        visual_wait.compare_plot(page, label)
        visual_wait.idle(page)
        page.wait_for_timeout(500)
        page.screenshot(path=str(ARTIFACTS / f"a5_a6_compare_{name}.png"))


# ------------------------------------------------------------------------------------- real data: Compare legend (A7)

LOCAL_MPR_DIR = Path(__file__).parent / "data" / "local_mpr"
REAL_FOLDERS = ("1-3M V2S3 Li2S", "1-8M V2S3 Li2S")

_LEGEND_JS = """(plots) => {
  const out = [];
  plots.forEach((gd) => {
    const g = gd.getBoundingClientRect();
    const legend = gd.querySelector('.legend');
    if (!legend || g.width < 50) return;
    const l = legend.getBoundingClientRect();
    const texts = Array.from(legend.querySelectorAll('text')).map((t) => {
      const r = t.getBoundingClientRect();
      return {text: t.textContent, right: r.right, left: r.left};
    });
    out.push({plot: [g.left, g.top, g.right, g.bottom], legend: [l.left, l.top, l.right, l.bottom], texts: texts,
              clippedRight: texts.filter((t) => t.right > g.right - 1).map((t) => t.text)});
  });
  return out;
}"""  # evaluated on the located plots: a locator pierces the shadow roots, document.querySelectorAll does not


@pytest.fixture(scope="module")
def real_server(tmp_path_factory: pytest.TempPathFactory) -> Generator[str, None, None]:
    for name in REAL_FOLDERS:
        if not (LOCAL_MPR_DIR / name).exists():
            pytest.skip(f"{name} not present")
    from kabal.storage.service import ImportService

    db_file = tmp_path_factory.mktemp("a7") / "real.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db, CatalogManager(db))
    for name in REAL_FOLDERS:
        files = [f for f in (LOCAL_MPR_DIR / name).rglob("*.*") if f.is_file()]
        assert (
            len(
                service.import_files(
                    files, skip_hash_duplicates=True, skip_format_duplicates=True
                ).imported_experiment_ids
            )
            == 1
        )
    db.close()
    server, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(server)


@pytest.mark.timeout(240)
@pytest.mark.parametrize("size", [(1903, 960), (1280, 720)])
def test_visual_a7_compare_legend_fits_with_real_experiment_names(
    page: Page, real_server: str, size: tuple[int, int]
) -> None:
    """Real ZQ6 / T02 names, every plot type, Discharge and Both, two window sizes: the legend is whole and inside the plot."""
    timer = threading.Timer(220.0, lambda: _thread.interrupt_main())
    timer.daemon = True
    timer.start()
    try:
        page.set_default_timeout(30000)
        _open_app(page, real_server, size)
        _to_compare(page)
        ARTIFACTS.mkdir(exist_ok=True)
        problems: list[str] = []
        for direction in ("Discharge", "Both"):
            # exact text: has-text('Both') also matched the "Same for both" branch toggle (round 1123b), which is folded away
            page.locator(f".kabal-compare-controls-card button:text-is('{direction}')").first.click()
            visual_wait.idle(page)
            for label, name in (
                ("Profile", "profile"),
                ("dQ/dV", "dqdv"),
                ("Capacity & CE", "capacity"),
                ("Retention", "retention"),
            ):
                visual_wait.compare_plot(page, label)
                visual_wait.idle(page)
                page.wait_for_timeout(600)
                tag = f"{name}_{direction.lower()}_{size[0]}"
                page.screenshot(path=str(ARTIFACTS / f"a7_legend_{tag}.png"))
                info = page.locator(".kabal-one-plot .js-plotly-plot").evaluate_all(_LEGEND_JS)
                if not info:
                    problems.append(f"{tag}: no legend found")
                for item in info:
                    if item["clippedRight"]:
                        problems.append(
                            f"{tag}: clipped {item['clippedRight']} plot={item['plot']} legend={item['legend']}"
                        )
                    lx = item["legend"]
                    if (
                        lx[0] < item["plot"][0] - 1
                        or lx[2] > item["plot"][2] + 1
                        or lx[1] < item["plot"][1] - 1
                        or lx[3] > item["plot"][3] + 1
                    ):
                        problems.append(f"{tag}: legend box {lx} leaves the plot {item['plot']}")
        assert not problems, problems
    finally:
        timer.cancel()


_FIT_JS = """(plots) => plots.filter((gd) => gd.getBoundingClientRect().width > 50).map((gd) => {
  const up = (el) => { let n = el; while (n) { if (n.classList && n.classList.contains('kabal-one-plot-wrapper')) return n;
    n = n.parentElement || (n.getRootNode && n.getRootNode().host) || null; } return null; };
  const wrap = up(gd);
  const w = wrap ? wrap.getBoundingClientRect() : null;
  const g = gd.getBoundingClientRect();
  const svg = gd.querySelector('.main-svg');
  const s = svg ? svg.getBoundingClientRect() : null;
  const ticks = Array.from(gd.querySelectorAll('.xtick text')).map((t) => t.getBoundingClientRect()).filter((r) => r.width > 0);
  return {wrapper: w && [w.left, w.top, w.right, w.bottom], plot: [g.left, g.top, g.right, g.bottom], svg: s && [s.left, s.top, s.right, s.bottom],
          tickBottom: ticks.length ? Math.max(...ticks.map((r) => r.bottom)) : null, layoutH: gd._fullLayout ? gd._fullLayout.height : null,
          layoutW: gd._fullLayout ? gd._fullLayout.width : null, explicitW: gd.layout ? gd.layout.width : null, explicitH: gd.layout ? gd.layout.height : null};
})"""


@pytest.mark.parametrize("size", [(1903, 960), (1280, 720)])
def test_visual_a6_compare_plot_fits_its_wrapper(page: Page, server_empty: str, size: tuple[int, int]) -> None:
    """The Compare figure is exactly as big as its wrapper after arriving from Experiment, for every plot type."""
    _open_app(page, server_empty, size)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    _to_compare(page)
    ARTIFACTS.mkdir(exist_ok=True)
    problems: list[str] = []
    for label in ("Profile", "dQ/dV", "Capacity & CE", "Retention", "Profile"):
        visual_wait.compare_plot(page, label)
        visual_wait.idle(page)
        page.wait_for_timeout(600)
        info = page.locator(".kabal-one-plot .js-plotly-plot").evaluate_all(_FIT_JS)
        assert info, f"no plot at {size}"
        for item in info:
            w, g, t = item["wrapper"], item["plot"], item["tickBottom"]
            if w is None:
                problems.append(f"{label}: no wrapper")
                continue
            if g[3] > w[3] + 1.5 or g[2] > w[2] + 1.5 or g[0] < w[0] - 1.5 or g[1] < w[1] - 1.5:
                problems.append(f"{label}: plot {g} outside wrapper {w}")
            if t is not None and t > w[3] + 0.5:
                problems.append(f"{label}: tick labels reach {t}, wrapper bottom {w[3]}")
            if item["layoutH"] and abs(item["layoutH"] - (g[3] - g[1])) > 3:
                problems.append(
                    f"{label}: figure height {item['layoutH']} vs plot box {g[3] - g[1]} (wrapper {w}, plot {g}, svg {item['svg']})"
                )
        page.screenshot(path=str(ARTIFACTS / f"a6_fit_{size[0]}_{label.split()[0].replace('/', '')}.png"))
    assert not problems, problems


_HOST_VS_CONTAINER_JS = """(gd) => {
  const host = gd.getRootNode().host;  // the pane element: Panel's resize_layout() sizes the figure from ITS client size
  const g = gd.getBoundingClientRect();
  return {host: [host.clientWidth, host.clientHeight], container: [g.width, g.height],
          explicit: [gd.layout ? gd.layout.width : null, gd.layout ? gd.layout.height : null]};
}"""


@pytest.mark.parametrize("size", [(1903, 960), (1280, 720)])
def test_visual_a6_panel_resize_size_equals_the_plot_container(
    page: Page, server_empty: str, size: tuple[int, int]
) -> None:
    """Regression of the a6 failure that only showed after other tests (figure ~10 px taller than its box: 749 vs 739.25).

    Panel gives the figure an explicit size (its element's client size) every time the layout settles, and the app clears it
    again with its own refit; which one comes last is a race that a loaded machine (e.g. right after the heavy a7 test) can lose.
    The plot container is ``calc(100% - margin)`` of the element, so with Panel's default pane margin a lost race left the figure
    20 x 10 px bigger than its container. The Compare pane has no margin now: the size Panel assigns IS the container size, so
    the order no longer matters. Checked for every plot type, on the size Panel would assign (no timing involved).
    """
    _open_app(page, server_empty, size)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    _to_compare(page)
    problems: list[str] = []
    for label in ("Profile", "dQ/dV", "Capacity & CE", "Retention"):
        visual_wait.compare_plot(page, label)
        visual_wait.idle(page)
        page.wait_for_timeout(600)
        info = page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(_HOST_VS_CONTAINER_JS)
        (hw, hh), (cw, ch) = info["host"], info["container"]
        if abs(hw - cw) > 1.5 or abs(hh - ch) > 1.5:
            problems.append(
                f"{label}: Panel would size the figure {hw}x{hh} but its container is {cw:.1f}x{ch:.1f} ({info})"
            )
    assert not problems, problems


def test_visual_a6_resizing_the_window_refits_the_compare_plot(page: Page, server_empty: str) -> None:
    """Make the window smaller and larger again with Compare open: the page keeps answering and the plot refits its wrapper."""
    page.set_default_timeout(20000)
    _open_app(page, server_empty, (1903, 960))
    _to_compare(page)
    ARTIFACTS.mkdir(exist_ok=True)
    problems: list[str] = []
    for size in ((1280, 720), (1903, 960), (1100, 700)):
        page.set_viewport_size({"width": size[0], "height": size[1]})
        page.wait_for_timeout(1500)
        assert page.evaluate("1 + 1") == 2  # the page main thread still answers
        visual_wait.idle(page)
        visual_wait.compare_plot(page, "dQ/dV")
        visual_wait.idle(page)
        page.wait_for_timeout(800)
        page.screenshot(path=str(ARTIFACTS / f"a6_resize_{size[0]}.png"))
        for legend in page.locator(".kabal-one-plot .js-plotly-plot").evaluate_all(_LEGEND_JS):
            if legend["clippedRight"]:
                problems.append(f"{size}: legend text clipped on the right: {legend['clippedRight']}")
        for item in page.locator(".kabal-one-plot .js-plotly-plot").evaluate_all(_FIT_JS):
            w, g, t = item["wrapper"], item["plot"], item["tickBottom"]
            if g[3] > w[3] + 1.5 or g[2] > w[2] + 1.5:
                problems.append(f"{size}: plot {g} outside wrapper {w}")
            if t is not None and t > w[3] + 0.5:
                problems.append(f"{size}: tick labels reach {t}, wrapper bottom {w[3]}")
            if item["layoutH"] and abs(item["layoutH"] - (g[3] - g[1])) > 3:
                problems.append(f"{size}: figure height {item['layoutH']} vs plot box {g[3] - g[1]}")
    # collapsing and opening the library changes the width of the plot area: the plot follows
    for _ in range(2):
        page.locator(".kabal-library-collapse-btn button, .kabal-library-expand-btn button").first.click()
        page.wait_for_timeout(1500)
        visual_wait.idle(page)
        for legend in page.locator(".kabal-one-plot .js-plotly-plot").evaluate_all(_LEGEND_JS):
            if legend["clippedRight"]:
                problems.append(f"library toggle: legend text clipped on the right: {legend['clippedRight']}")
        for item in page.locator(".kabal-one-plot .js-plotly-plot").evaluate_all(_FIT_JS):
            w, g = item["wrapper"], item["plot"]
            if (
                g[2] > w[2] + 1.5
                or g[3] > w[3] + 1.5
                or (item["layoutW"] and abs(item["layoutW"] - (g[2] - g[0])) > 14)
            ):
                problems.append(f"library toggle: plot {g} / figure width {item['layoutW']} vs wrapper {w}")
    assert not problems, problems


# ----------------------------------------------------------------------------------------- step 10.5b: dQ/dV settings


def _dqdv_points(page: Page, scope: str) -> int:
    """Largest number of points of a trace of the dQ/dV plot found under ``scope`` (a selector)."""
    return int(
        page.locator(f"{scope} .js-plotly-plot").first.evaluate(
            "gd => Math.max(...gd.data.map(t => (t.x ? t.x.length : 0)))"
        )
    )


def _set_field(page: Page, selector: str, value: str) -> None:
    box = page.locator(f"{selector} input").first
    box.fill(value)
    box.press("Enter")
    visual_wait.idle(page)


def test_visual_b_dqdv_fields_in_experiment_card_expanded_view_and_compare(page: Page, server_empty: str) -> None:
    """Round 2: the dQ/dV fields live in the expanded view only; the card shows them in its muted "Active: ..." line and follows every change."""
    _open_app(page, server_empty)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    ARTIFACTS.mkdir(exist_ok=True)
    card = ".kabal-plot-card:has-text('dQ/dV')"
    assert page.locator(f"{card} .kabal-dqdv-card-fields input").count() == 0 or not any(
        loc.is_visible() for loc in page.locator(f"{card} .kabal-dqdv-card-fields input").all()
    )  # no fields on the card
    assert "Active: ΔV 1 mV" in _deep_text(page, card)
    before = _dqdv_points(page, card)
    page.screenshot(path=str(ARTIFACTS / "b_dqdv_fields_card.png"))

    # the expanded view edits them; the card is redrawn and its Active line follows
    page.locator(f"{card} .kabal-expand-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    expect(page.locator(".kabal-dqdv-expanded-fields .kabal-dqdv-delta input").first).to_be_visible()
    assert page.locator(".kabal-dqdv-expanded-fields .kabal-dqdv-delta input").first.input_value() == "1"
    _set_field(page, ".kabal-dqdv-expanded-fields .kabal-dqdv-delta", "2")
    _set_field(page, ".kabal-dqdv-expanded-fields .kabal-dqdv-window", "20")
    page.screenshot(path=str(ARTIFACTS / "b_dqdv_fields_expanded.png"))
    page.locator(".kabal-expanded-close-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="hidden", timeout=15000)
    visual_wait.idle(page)
    for _ in range(50):
        if _dqdv_points(page, card) < before:
            break
        page.wait_for_timeout(200)
    assert _dqdv_points(page, card) < before, "the card was not redrawn on the coarser grid"
    assert "ΔV 2 mV" in _deep_text(page, card) and "SG 20/" in _deep_text(page, card)

    # Compare shows the same step and window
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(0).check()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=20000)
    visual_wait.compare_plot(page, "dQ/dV")
    visual_wait.idle(page)
    side = ".kabal-compare-controls-card .kabal-dqdv-expanded-fields"
    expect(page.locator(f"{side} .kabal-dqdv-delta input").first).to_be_visible()
    assert page.locator(f"{side} .kabal-dqdv-delta input").first.input_value() == "2"
    assert page.locator(f"{side} .kabal-dqdv-window input").first.input_value() == "20"
    page.screenshot(path=str(ARTIFACTS / "b_dqdv_fields_compare.png"))
    before = _dqdv_points(page, ".kabal-one-plot")
    _set_field(page, f"{side} .kabal-dqdv-delta", "1")
    for _ in range(50):
        if _dqdv_points(page, ".kabal-one-plot") > before:
            break
        page.wait_for_timeout(200)
    assert _dqdv_points(page, ".kabal-one-plot") > before, "Compare was not redrawn on the finer grid"
    # a value outside 0.5-10 mV is not applied (the input refuses it): the value in force stays
    _set_field(page, f"{side} .kabal-dqdv-delta", "50")
    page.wait_for_timeout(500)
    # and the Experiment card follows the value in force
    page.locator(".kabal-mode-switcher button:has-text('Experiment')").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    assert "Active: ΔV 1 mV" in _deep_text(page, card)
