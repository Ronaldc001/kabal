"""The XRD Experiment card (workspace) in the layout of docs/ui_style.md: title with the star, chips, tab bar, ONE grouped toolbar, muted active line, plot.

Claims come from bounding boxes and computed styles read in the running app. ``test_visual_step6_xrd_card_screenshot`` saves
``test-artifacts/step6_xrd_card_<suffix>.png`` (suffix from ``KABAL_SHOT_SUFFIX``, default ``after``); the same test was run against the layout before
this step to get the ``before`` image."""

from __future__ import annotations

import os
import re
from collections.abc import Generator
from itertools import pairwise
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from tests import test_visual_xrd_ux as ux
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    _serve,
    _stop,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

#: the user's naming: date, initials, batch, composition, state, potential
SCANS = [
    ("2026_10_13_RC_B21_V2S3Li2S_1-1M_pristine", "pristine", None),
    ("2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V", "discharged", -0.13),
    ("2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p40V", "discharged", -0.40),
    ("2026_10_13_RC_B21_V2S3Li2S_1-1M_Chargeat_1p6V", "charged", 1.6),
]


def _project(tmp_path: Path) -> Path:
    path = tmp_path / "card.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="B21 xrd", batch="B21", cell_id="ZQ6")
    svc = XrdService(cat)
    for i, (name, state, e) in enumerate(SCANS):
        parsed, kw = ux._xrd_scan(name, 28.4 + 0.1 * i, 60 + i, e)
        parsed.acquired_at = f"2026-10-13T1{i}:00:00"
        extra: dict = {"composition": "V2S3Li2S_1-1M", "state": state}
        try:
            svc.store.add_scan(parsed, batch="B21", scan_type="ex-situ", experiment_id="EXP-0001", **kw, **extra)
        except TypeError:  # the layout before composition / state existed (used to take the "before" screenshot)
            svc.store.add_scan(parsed, batch="B21", scan_type="ex-situ", experiment_id="EXP-0001", **kw)
    db.close()
    return path


@pytest.fixture()
def card_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _open_workspace(page: Page, url: str, size: tuple[int, int]) -> None:
    _open_app(page, url, size)
    ux._open_row(page, "ZQ6")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    _wait_count(page, ".kabal-xrd-ws-main .js-plotly-plot", 1)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-ws-scan select").first.select_option(index=1)  # the first discharge scan
    visual_wait.idle(page)
    page.wait_for_timeout(500)


def test_visual_step6_xrd_card_screenshot(page: Page, card_server: str) -> None:
    suffix = os.environ.get("KABAL_SHOT_SUFFIX", "after")
    _open_workspace(page, card_server, (1280, 720))
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"step6_xrd_card_{suffix}.png"))


def _box(page: Page, selector: str) -> dict:
    box = page.locator(selector).first.bounding_box()
    assert box, f"{selector} has no layout box"
    return box


def test_visual_xrd_card_layout_follows_the_style_guide(page: Page, card_server: str) -> None:
    _open_workspace(page, card_server, (1903, 960))
    main = _deep_text(page, ".kabal-xrd-ws-main")
    # title with the star on the right; chips under it
    title, star = _box(page, ".kabal-xrd-title-row .kabal-xrd-header"), _box(page, ".kabal-xrd-title-row .kabal-star-btn")
    assert star["x"] > title["x"] + 300, (title, star)
    assert page.locator(".kabal-xrd-title-row .kabal-star-btn button").first.inner_text().strip() == "☆ Add to dashboard"
    chips = [c.strip() for c in page.locator(".kabal-xrd-chip").all_inner_texts()]
    assert chips[0] == "ex-situ" and "B21" in chips and "V2S3Li2S_1-1M" in chips, chips
    assert any(re.fullmatch(r"Cu Kα1 1\.5\d+ Å", c) for c in chips) and "2026-10-13" in chips, chips
    assert "−0.13 V" in chips, chips  # a real minus sign
    # the state as a word and the cycle, as the two clickable chips at the end of the line
    assert "Discharged" in page.locator(".kabal-xrd-state-chip button").first.inner_text()
    assert "C1" in page.locator(".kabal-xrd-cycle-chip button").first.inner_text()
    # no duplicate "Pattern" heading: the tab is the only place the word appears as a heading
    assert page.locator(".kabal-xrd-plot-head").count() == 0 and page.locator(".kabal-xrd-sec-pattern").count() == 0
    assert len(re.findall(r"\bPattern\b", main)) <= 2, main  # the tab label (+ the "Processed pattern" is lower case)
    # the vertical order: tab bar, toolbar, active line, plot
    tabs, tb = _box(page, ".kabal-xrd-tabs"), _box(page, ".kabal-xrd-toolbar")
    active, plot = _box(page, ".kabal-xrd-active-processing"), _box(page, ".kabal-xrd-ws-main .js-plotly-plot")
    # round 1128 (9a9ed83): the status line ("Version: …") moved above the view toolbar, which is attached to the plot
    assert title["y"] < tabs["y"] < active["y"] < tb["y"] < plot["y"], (title, tabs, tb, active, plot)
    # tab style: the active tab is bold with an accent underline, the others are not underlined; a hairline separates the bar
    style = page.locator(".kabal-xrd-tabs button").evaluate_all(
        "els => els.map(e => { const s = getComputedStyle(e); return [e.innerText.trim(), s.fontWeight, s.borderBottomColor, s.borderBottomWidth]; })"
    )
    by = {name: (w, c, bw) for name, w, c, bw in style}
    assert by["Pattern"][1] == "rgb(31, 58, 95)" and by["Pattern"][2] == "3px", by
    assert int(by["Pattern"][0]) >= 700 and all(int(by[n][0]) >= 600 for n in by), by
    assert by["Peaks"][2] == "3px" and by["Peaks"][1] == "rgba(0, 0, 0, 0)", by
    _assert_one_toolbar_row(page)
    for label in ("View", "Window", "Data"):
        assert label in _deep_text(page, ".kabal-xrd-toolbar"), label
    assert "Processed pattern" not in _deep_text(page, ".kabal-xrd-toolbar") and page.locator(".kabal-xrd-toolbar .kabal-xrd-version-select").count() == 0
    # the version is chosen in the muted status line: "Version: [Active processing ▾] · no baseline · Kα2 off"
    status = " ".join(_deep_text(page, ".kabal-xrd-status-line").split())
    assert status.startswith("Version:") and "Active processing" in status and "· no baseline · Kα2 off" in status, status
    # Export is an icon button (⬇, tooltip "Export CSV") in the title row, just left of the star
    exp = page.locator(".kabal-xrd-title-row .kabal-xrd-export-pattern button").first
    assert exp.inner_text().strip() == "⬇", exp.inner_text()
    eb, sb = exp.bounding_box(), star
    assert eb and eb["x"] + eb["width"] <= sb["x"] and abs(eb["y"] - sb["y"]) <= 4, (eb, sb)
    assert float(exp.evaluate("e => parseFloat(getComputedStyle(e).fontSize)")) >= 16  # icons are never smaller than 16 px
    exp.hover()
    page.wait_for_timeout(300)
    host = page.locator(".kabal-xrd-title-row .kabal-xrd-export-pattern").first
    tip = host.evaluate("e => [getComputedStyle(e, '::after').content, getComputedStyle(e, '::after').display]")
    assert tip[0] == '"Export CSV"' and tip[1] != "none", tip  # the tooltip names the action while hovered
    page.screenshot(path=str(ARTIFACTS / "xrd_export_tooltip.png"), clip={"x": 1300, "y": 60, "width": 600, "height": 160})
    # the full range is in the Window tooltip, not as text beside the buttons
    tip = page.locator(".kabal-xrd-win-label").first.evaluate("e => (e.shadowRoot ? e.shadowRoot.querySelector('[title]') : e.querySelector('[title]')).title")
    assert "full range of the data 20.00 – 59.98°" in tip or "full range of the data" in tip, tip
    # the active line is small and muted
    color, size = page.locator(".kabal-xrd-active-processing .kabal-xrd-active").first.evaluate(
        "e => [getComputedStyle(e).color, getComputedStyle(e).fontSize]"
    )
    assert color == "rgb(91, 94, 100)" and size == "12px", (color, size)


def _assert_one_toolbar_row(page: Page) -> None:
    """View │ Window │ Data on ONE line; 16 px (+ the 1 px divider) between groups, 8 px between the controls inside a group."""
    groups = page.locator(".kabal-xrd-toolbar [class*='kabal-xrd-tb-']").evaluate_all(
        "els => els.filter(e => e.offsetParent !== null).map(e => { const r = e.getBoundingClientRect(); "
        "return [e.className.split(' ').find(c => c.startsWith('kabal-xrd-tb')), r.x, r.y + r.height / 2, r.width]; })"
    )
    names = [g[0] for g in groups]
    assert names == ["kabal-xrd-tb-view", "kabal-xrd-tb-divider", "kabal-xrd-tb-window", "kabal-xrd-tb-divider", "kabal-xrd-tb-data"], names
    centres = [g[2] for g in groups]
    assert max(centres) - min(centres) <= 2, groups  # one row
    for left, div, right in ((groups[0], groups[1], groups[2]), (groups[2], groups[3], groups[4])):
        gap_l, gap_r = div[1] - (left[1] + left[3]), right[1] - (div[1] + div[3])
        assert abs(gap_l - 8) <= 1 and abs(gap_r - 8) <= 1, (left, div, right)  # 8 + 1 + 8 between groups
    chains = [
        ["kabal-xrd-axis", "kabal-xrd-logy", "kabal-xrd-grid"],
        ["kabal-xrd-win-prev", "kabal-xrd-win-width", "kabal-xrd-win-next", "kabal-xrd-win-full"],
        ["kabal-xrd-pattern-view", "kabal-xrd-showpeaks"],
    ]
    inside = []
    for chain in chains:
        boxes = [page.locator(f".kabal-xrd-toolbar .{c}").first.bounding_box() for c in chain]
        assert all(boxes), (chain, boxes)
        inside += [round(b["x"] - (a["x"] + a["width"]), 1) for a, b in pairwise(boxes)]  # type: ignore[index]
    assert all(abs(g - 8) <= 1 for g in inside), inside


def test_visual_star_turns_gold_only_when_the_plot_is_in_a_dashboard(page: Page, card_server: str) -> None:
    _open_workspace(page, card_server, (1280, 720))
    btn = page.locator(".kabal-xrd-title-row .kabal-star-btn button").first
    assert btn.inner_text().strip() == "☆ Add to dashboard"
    border = btn.evaluate("e => getComputedStyle(e).borderTopColor")
    assert border != "rgb(166, 124, 0)"  # gold is not the normal state
    h = btn.bounding_box()["height"]
    assert 30 <= h <= 34, h  # the M button size
    btn.click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
    page.locator(".kabal-add-dash-combo input").first.fill("B21 patterns")
    page.locator(".kabal-add-dash-ok button").first.click()
    page.wait_for_selector(".kabal-add-dash-done", state="visible")
    page.locator(".kabal-add-dash-close button").first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    btn = page.locator(".kabal-xrd-title-row .kabal-star-btn button").first
    assert btn.inner_text().strip() == "★ In dashboard"
    assert btn.evaluate("e => getComputedStyle(e).borderTopColor") == "rgb(166, 124, 0)"
    assert btn.evaluate("e => getComputedStyle(e, '::first-letter').color") == "rgb(166, 124, 0)"
    assert btn.evaluate("e => parseFloat(getComputedStyle(e, '::first-letter').fontSize)") >= 16  # icon size
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "step6_star_in_dashboard.png"))


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)], ids=["1280", "1903"])
def test_visual_toolbar_controls_share_one_height_and_are_centered(page: Page, card_server: str, size: tuple[int, int]) -> None:
    """One control height (32 px) for dropdowns, inputs, buttons and the segmented control; checkboxes and group labels centered on the control
    line; separators as tall as the controls. Screenshots: ``test-artifacts/r2_toolbar_<width>.png``."""
    _open_workspace(page, card_server, size)
    rows = page.locator(
        ".kabal-xrd-toolbar select, .kabal-xrd-toolbar input[type=number], .kabal-xrd-toolbar .kabal-xrd-win-prev button, "
        ".kabal-xrd-toolbar .kabal-xrd-win-next button, .kabal-xrd-toolbar .kabal-xrd-win-full button, .kabal-xrd-toolbar .kabal-xrd-pattern-view button"
    ).evaluate_all("els => els.map(e => { const r = e.getBoundingClientRect(); return [e.tagName + '.' + (e.className || '').toString().split(' ')[0], r.height, r.y + r.height / 2]; })")
    assert rows, "no toolbar controls found"
    for name, h, _cy in rows:
        assert abs(h - 32) <= 1.5, (name, h, rows)
    # on every line of the toolbar the controls, checkbox boxes, labels and dividers share one centre line
    items = page.locator(
        ".kabal-xrd-toolbar select, .kabal-xrd-toolbar .kabal-xrd-logy input, .kabal-xrd-toolbar .kabal-xrd-grid input, "
        ".kabal-xrd-toolbar .kabal-xrd-win-prev button, .kabal-xrd-toolbar .kabal-xrd-win-label span, .kabal-xrd-toolbar .kabal-xrd-tb-divider div"
    ).evaluate_all("els => els.map(e => { const r = e.getBoundingClientRect(); return [e.tagName, Math.round(r.height), r.y + r.height / 2]; })")
    first_line = [it for it in items if abs(it[2] - items[0][2]) < 20]  # the controls of the first toolbar line
    assert len(first_line) >= 5, items
    centres = [c for _t, _h, c in first_line]
    assert max(centres) - min(centres) <= 2.0, first_line
    dividers = [it for it in first_line if it[0] == "DIV"]
    assert dividers and all(abs(h - 32) <= 1.5 for _t, h, _c in dividers), dividers
    _assert_one_toolbar_row(page)  # one row at 1280 px too
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"r2_toolbar_{size[0]}.png"))

