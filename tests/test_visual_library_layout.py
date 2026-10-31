"""The Library is a flex column: search, Group by, Technique and a collapsible Filters panel on top, the list below with its own scroll.

With many experiments the Filters panel used to overlap the list and hide items. Claims come from bounding boxes read in the running app;
screenshots go to ``test-artifacts/step6_library_*.png`` (git-ignored)."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

SIZE = (1280, 720)
N_EXPERIMENTS = 34


def _many(tmp_path: Path) -> Path:
    path = tmp_path / "many.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    for i in range(1, N_EXPERIMENTS + 1):
        cat.create_experiment(
            experiment_id=f"EXP-{i:04d}",
            name=f"Cell {i:02d}",
            batch=f"B{(i % 4) + 1:02d}",
            cell_id=f"JJ{i}",
            composition=("V2S3-Li2S_1-1M", "V2S3-Li2S_1-3M", "")[i % 3],
        )
    db.close()
    return path


@pytest.fixture()
def many_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_many(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _box(page: Page, selector: str) -> dict:
    box = page.locator(selector).first.bounding_box()
    assert box, f"{selector} has no layout box"
    return box


def _toggle_filters(page: Page) -> None:
    page.locator(".kabal-library-filters-card").first.get_by_text("Filters", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    page.wait_for_timeout(300)


def _check_layout(page: Page, tag: str) -> None:
    """Nothing overlays the list, the panel fits the window, and the last row can be scrolled into the list's box."""
    panel, lst, controls = _box(page, ".kabal-lib-expanded"), _box(page, ".kabal-library-list"), _box(page, ".kabal-library-controls")
    filters = _box(page, ".kabal-library-filters-card")
    height = page.evaluate("window.innerHeight")
    assert panel["y"] + panel["height"] <= height + 1, (tag, panel, height)  # the panel never grows past the window
    assert controls["y"] + controls["height"] <= lst["y"] + 1, (tag, controls, lst)  # the list starts under the controls
    assert filters["y"] + filters["height"] <= lst["y"] + 1, (tag, filters, lst)  # Filters pushes the list down, it does not cover it
    assert lst["height"] > 120, (tag, lst)  # the list keeps real room
    # no two rows overlap (the old bug squeezed the rows of a group over each other)
    boxes = page.locator(".kabal-lib-expanded .kabal-exp-row").evaluate_all(
        "els => els.map(e => { const r = e.getBoundingClientRect(); return [r.y, r.height]; })"
    )
    ordered = sorted(boxes)
    assert all(ordered[i][0] + ordered[i][1] <= ordered[i + 1][0] + 1.5 for i in range(len(ordered) - 1)), (tag, ordered[:6])
    assert all(h >= 40 for _y, h in boxes), (tag, min(h for _y, h in boxes))  # no row is squeezed
    # the list scrolls by itself and its last row is reachable
    info = page.locator(".kabal-library-list").first.evaluate(
        "e => ({scrollable: e.scrollHeight > e.clientHeight + 4, top: e.scrollTop, sh: e.scrollHeight, ch: e.clientHeight})"
    )
    assert info["scrollable"], (tag, info)
    page.locator(".kabal-library-list").first.evaluate("e => { e.scrollTop = e.scrollHeight; }")
    page.wait_for_timeout(200)
    lst = _box(page, ".kabal-library-list")
    rows = page.locator(".kabal-lib-expanded .kabal-exp-row")
    last = rows.last.bounding_box()
    assert last, tag
    assert last["y"] >= lst["y"] - 1 and last["y"] + last["height"] <= lst["y"] + lst["height"] + 1, (tag, last, lst)
    top_after = page.locator(".kabal-library-list").first.evaluate("e => e.scrollTop")
    assert top_after > 0, (tag, top_after)
    page.locator(".kabal-library-list").first.evaluate("e => { e.scrollTop = 0; }")


def test_visual_library_list_scrolls_under_fixed_controls_with_filters_open_and_closed(page: Page, many_server: str) -> None:
    _open_app(page, many_server, SIZE)
    ARTIFACTS.mkdir(exist_ok=True)
    assert page.locator(".kabal-lib-expanded .kabal-exp-row").count() >= N_EXPERIMENTS
    for group in ("None", "Batch"):
        page.locator(".kabal-group-by-select select").first.select_option(label=group)
        visual_wait.idle(page, start_timeout_ms=300)
        _check_layout(page, f"{group}/filters closed")
        _toggle_filters(page)
        _check_layout(page, f"{group}/filters open")
        if group == "None":
            page.screenshot(path=str(ARTIFACTS / "step6_library_filters_open.png"))
        _toggle_filters(page)
        _check_layout(page, f"{group}/filters closed again")
