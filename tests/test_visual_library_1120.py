"""Visual (2026-11-20, 1280 px): every Library row is tickable. In Compare the XRD scan and XPS sample rows have their tick; in
"Select to delete" mode (the header's trash icon, soft red while on) they have a selection tick, the select-all box ticks them, and the
dialog lists them. Claims come from the DOM; screenshots ``test-artifacts/lib1120_*.png``, values ``lib1120_values.txt``."""


from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_library_select_all_kinds import build_project
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]


@pytest.fixture()
def kinds_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(build_project(tmp_path / "kinds_visual.batdb"))
    try:
        yield url
    finally:
        _stop(srv)


def _shown(page: Page, css: str) -> int:
    return sum(1 for el in page.locator(css).all() if el.is_visible())


def test_visual_every_row_is_tickable_and_the_trash_header_button(page: Page, kinds_server: str) -> None:
    lines: list[str] = []
    _open_app(page, kinds_server, (1280, 800))
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    n_cmp = (_shown(page, ".kabal-xrd-row .kabal-exp-checkbox input"), _shown(page, ".kabal-xps-row .kabal-exp-checkbox input"))
    lines.append(f"Compare: visible ticks on XRD rows / XPS rows = {n_cmp}")
    assert n_cmp == (1, 1), n_cmp
    page.locator(".kabal-library-list").first.screenshot(path=str(ARTIFACTS / "lib1120_compare_ticks.png"))
    btn = page.locator(".kabal-library-select-btn button").first
    btn.hover()
    page.wait_for_timeout(600)
    tip = page.get_by_text("Select to delete", exact=False).locator("visible=true").count()
    lines.append(f"hover on the header trash: tooltip 'Select to delete' visible = {tip}")
    page.locator(".kabal-library-controls").first.screenshot(path=str(ARTIFACTS / "lib1120_header_trash_off.png"))
    assert tip >= 1
    btn.click()
    visual_wait.idle(page)
    color = btn.evaluate("b => getComputedStyle(b).color")
    bg = btn.evaluate("b => getComputedStyle(b).backgroundColor")
    lines.append(f"selection mode: button colour {color}, background {bg}")
    assert color == "rgb(185, 28, 28)" and bg == "rgb(253, 236, 236)", (color, bg)
    n_sel = (_shown(page, ".kabal-select-scan input"), _shown(page, ".kabal-select-xps input"), _shown(page, ".kabal-exp-row .kabal-select-checkbox input"))
    lines.append(f"selection mode: visible selection ticks scan / xps / all rows = {n_sel}")
    assert n_sel[0] == 1 and n_sel[1] == 1 and n_sel[2] == 3, n_sel
    page.locator(".kabal-library-controls").first.screenshot(path=str(ARTIFACTS / "lib1120_header_trash_on.png"))
    page.locator(".kabal-tick-all-library button").first.click()  # the select-all box (tri-state)
    visual_wait.idle(page)
    count = page.get_by_text("3 selected").locator("visible=true").count()
    lines.append(f"after select all: '3 selected' visible = {count}")
    assert count >= 1
    page.locator(".kabal-library-list").first.screenshot(path=str(ARTIFACTS / "lib1120_select_mode_all.png"))
    page.locator(".kabal-selection-delete button, .kabal-selection-bar button:has-text('Delete')").first.click()
    visual_wait.idle(page)
    found = {t: page.get_by_text(t, exact=False).locator("visible=true").count() for t in ("1 XRD scan", "1 XPS sample", "pristine reagent", "Delete 3 items")}
    lines.append(f"dialog texts visible: {found}")
    assert all(found.values()), found
    page.locator(".kabal-delete-dialog").first.screenshot(path=str(ARTIFACTS / "lib1120_delete_dialog.png"))
    (ARTIFACTS / "lib1120_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
