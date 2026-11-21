"""2026-11-21 at 1280 px: named XPS analyses in the running app, on the user's real file 149 (``tests/data/xps/``, git-ignored; skipped when
absent). The Analysis bar of the card header: Default ★, ⧉ Duplicate, a calibration changed in the copy, switching back restores it,
+ New asks for a name, 🗑 Delete asks for "yes". Claims come from the DOM; values go to ``test-artifacts/x1121_p5_values.txt``, the card
header to ``x1121_p5_*.png``."""

# ruff: noqa: F811

from __future__ import annotations

from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xps import _open_xps_row, _until
from tests.test_visual_xps_guide import _calibrate_c1s, guide_server, pytestmark  # noqa: F401
from tests.test_visual_xps_layout import _overlaps
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    configure_page,
    enforce_test_timeout,
)


def _options(page: Page) -> list[str]:
    return page.locator(".kabal-xps-analysis select").first.evaluate("s => [...s.options].map(o => o.textContent)")


def _selected(page: Page) -> str:
    return page.locator(".kabal-xps-analysis select").first.evaluate("s => s.options[s.selectedIndex].textContent")


def _shot(page: Page, name: str) -> None:
    page.mouse.move(5, 5)
    bar = page.locator(".kabal-xps-card").first.bounding_box()
    page.screenshot(path=str(ARTIFACTS / name), clip={"x": bar["x"], "y": bar["y"], "width": bar["width"], "height": 330})


def test_visual_analysis_bar_duplicate_switch_new_delete(page: Page, guide_server: str) -> None:
    lines: list[str] = []

    def log(text: str) -> None:
        lines.append(text)
        (ARTIFACTS / "x1121_p5_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    _open_xps_row(page, guide_server, "B25_prist_01", (1280, 900))
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="S 2p").first.click()
    visual_wait.idle(page)
    log(f"start: options {_options(page)!r}, selected {_selected(page)!r}")
    assert _options(page) == ["★ Default"]
    _calibrate_c1s(page)  # Default: calibrated with C 1s
    chip_default = _deep_text(page, ".kabal-xps-cal-chip").strip()
    log(f"Default calibration chip: {chip_default!r}")
    _shot(page, "x1121_p5_default.png")
    # ⧉ Duplicate: the copy is shown
    page.locator(".kabal-xps-an-dup .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: len(_options(page)) == 2)
    log(f"after Duplicate: options {_options(page)!r}, selected {_selected(page)!r}")
    assert _options(page) == ["★ Default", "Default (copy)"] and _selected(page) == "Default (copy)"
    _shot(page, "x1121_p5_duplicated.png")
    # the copy goes back to "as measured" (Method: None in the popover); Default keeps its calibration
    page.locator(".kabal-xps-cal-chip .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-ref select").first.select_option(label="None (as measured)")
    visual_wait.idle(page)
    page.locator(".kabal-xps-cal-done .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: _deep_text(page, ".kabal-xps-cal-chip").strip() != chip_default)
    chip_copy = _deep_text(page, ".kabal-xps-cal-chip").strip()
    log(f"copy calibration chip: {chip_copy!r}")
    assert chip_copy != chip_default
    # switching back to Default restores its calibration
    page.locator(".kabal-xps-analysis select").first.select_option(label="★ Default")
    visual_wait.idle(page)
    _until(page, lambda: _deep_text(page, ".kabal-xps-cal-chip").strip() == chip_default)
    log(f"back to Default: chip {_deep_text(page, '.kabal-xps-cal-chip').strip()!r}")
    assert _deep_text(page, ".kabal-xps-cal-chip").strip() == chip_default
    # + New asks for a name
    page.locator(".kabal-xps-an-new .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-an-name input").first.fill("Three doublets")
    _shot(page, "x1121_p5_new_name.png")
    page.locator(".kabal-xps-an-name-ok .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Three doublets" in _options(page))
    log(f"after New: options {_options(page)!r}, selected {_selected(page)!r}")
    # 🗑 Delete asks for "yes"
    page.locator(".kabal-xps-an-delete .bk-btn").first.click()
    visual_wait.idle(page)
    assert "Three doublets" in _deep_text(page, ".kabal-xps-an-delete-note")
    _shot(page, "x1121_p5_delete_confirm.png")
    page.locator(".kabal-xps-an-delete-confirm input").first.fill("yes")
    page.locator(".kabal-xps-an-delete-ok .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Three doublets" not in _options(page))
    log(f"after Delete: options {_options(page)!r}, selected {_selected(page)!r}")
    _leaves, bad = _overlaps(page)
    log(f"card overlaps: {bad!r}")
    assert not bad
