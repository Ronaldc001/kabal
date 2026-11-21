"""2026-11-21 (second round) at 1280 px: Compare ▸ XPS ▸ Chemical states on synthetic samples with known fits (Li2S : PS4 = 2 : 1).

* S 2p chemical states vs reaction path: P 1.65 V → D 1.00 V → D 0.50 V → C 2.10 V, the sample without a state last (amber); no plot
  title; "5 of 6 samples" and the skipped sample named with why (``x1121b_p3_s2p_reaction_path.png``);
* the y quantity relative to a component (``x1121b_p4_relative.png``);
* an export without a title, named after the description (``x1121b_p1_export.png``, the downloaded PNG itself);
* Style ▸ Titles & labels: a Y title and a typed sample label reach the plot (``x1121b_p2_titles_labels.png``).
Values read from the figure / DOM go to ``test-artifacts/x1121b_values.txt``."""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.calibration import Calibration
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_chemical_states import _fit, _sample

pytestmark = [pytest.mark.visual]
VALUES = ARTIFACTS / "x1121b_values.txt"
FIG_JS = """gd => ({title: gd.layout.title && gd.layout.title.text || '', ticks: gd.layout.xaxis.ticktext || null,
   x_title: gd.layout.xaxis.title && gd.layout.xaxis.title.text, y_title: gd.layout.yaxis.title && gd.layout.yaxis.title.text,
   traces: gd.data.filter(t => t.type === 'bar').map(t => ({name: t.name, y: t.y}))})"""


def _log(text: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    with VALUES.open("a", encoding="utf-8") as f:
        f.write(text + "\n")


@pytest.fixture()
def states_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_states.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    ids = [
        _sample(store, "B21_21V_Ch_01", "charged", 2.10),
        _sample(store, "B21_050V_Dch_01", "discharged", 0.50),
        _sample(store, "B21_prist_01", "pristine", 1.65),
        _sample(store, "B21_100V_Dch_01", "discharged", 1.00),
        _sample(store, "B21_x_01", None, 1.20),
    ]
    _sample(store, "B21_noS_01", "charged", 2.50, s2p=False)
    for aid in ids:
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
        _fit(store, aid)
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _open_states(page: Page, url: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-xps-checkbox input", state="attached", timeout=10000)
    visual_wait.idle(page)
    boxes = page.locator(".kabal-xps-checkbox input")
    for i in range(boxes.count()):
        boxes.nth(i).check()
        visual_wait.idle(page)
    visual_wait.compare_plot(page, "XPS")
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)
    page.locator(".kabal-xps-cmp-view .bk-btn").filter(has_text="Chemical states").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-cmp-shares", state="visible", timeout=15000)


def _plot(page: Page):
    return page.locator(".kabal-one-plot .js-plotly-plot").first


def _fig(page: Page) -> dict:
    return _plot(page).evaluate(FIG_JS)


def test_visual_s2p_chemical_states_vs_reaction_path(page: Page, states_server: str) -> None:
    VALUES.write_text("", encoding="utf-8")
    _open_states(page, states_server)
    _until(page, lambda: (_fig(page).get("ticks") or [None])[0] is not None)
    fig = _fig(page)
    _log(f"reaction path: {json.dumps(fig, ensure_ascii=False)}")
    plain = [t.split(">")[-2].split("<")[0] if "<span" in t else t for t in fig["ticks"]]
    assert plain == ["P 1.65 V", "D 1.00 V", "D 0.50 V", "C 2.10 V", "? 1.20 V"], fig["ticks"]
    assert "#b45309" in fig["ticks"][-1] and not fig["title"] and fig["x_title"] == "Reaction path"
    notes = " ".join(_deep_text(page, ".kabal-xps-cmp-notes").split())
    _log(f"notes: {notes}")
    assert "5 of 6 samples" in notes and "Skipped B21_noS_01: no S 2p region" in notes
    page.mouse.move(5, 995)
    page.locator(".kabal-one-plot").first.scroll_into_view_if_needed()
    page.screenshot(path=str(ARTIFACTS / "x1121b_p3_s2p_reaction_path.png"), full_page=False)
    # Y relative to a component (±1σ)
    page.locator(".kabal-xps-cmp-y-mode select").first.select_option(label="Relative to a component or line")
    visual_wait.idle(page)
    page.locator(".kabal-xps-cmp-y-ref select").first.select_option(label="Component: PS4")
    visual_wait.idle(page)
    _until(page, lambda: "÷" in (_fig(page).get("y_title") or ""))
    rel = _fig(page)
    _log(f"relative to PS4: {json.dumps(rel, ensure_ascii=False)}")
    assert rel["y_title"] == "Area ÷ area of PS<sub>4</sub>"  # typeset (subscript 4)
    page.mouse.move(5, 995)
    page.screenshot(path=str(ARTIFACTS / "x1121b_p4_relative.png"), full_page=False)


def test_visual_an_export_has_no_title_and_is_named_after_the_description(page: Page, states_server: str) -> None:
    _open_states(page, states_server)
    _until(page, lambda: (_fig(page).get("ticks") or [None])[0] is not None)
    page.locator(".kabal-export-btn .bk-btn >> visible=true").first.click()
    page.locator(".kabal-export-dialog").first.wait_for(state="visible", timeout=10000)
    visual_wait.idle(page)
    with page.expect_download(timeout=30000) as dl:
        page.locator(".kabal-export-png .bk-btn").first.click()
    data = Path(dl.value.path()).read_bytes()
    (ARTIFACTS / "x1121b_p1_export.png").write_bytes(data)
    _log(f"export: suggested file name {dl.value.suggested_filename!r}, {len(data)} bytes")
    assert dl.value.suggested_filename == "S2p_chemical-states_vs-reaction-path.png"


def test_visual_titles_and_sample_labels_from_the_style_panel(page: Page, states_server: str) -> None:
    _open_states(page, states_server)
    _until(page, lambda: (_fig(page).get("ticks") or [None])[0] is not None)
    page.locator(".kabal-style-tab-btn .bk-btn").first.click()
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)
    page.locator(".kabal-style-text-btn .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-text-plot select").first.select_option(label="XPS chemical states")
    visual_wait.idle(page)
    y = page.locator(".kabal-text-y-title input").first
    y.fill("S 2p share (%)")
    y.press("Enter")
    visual_wait.idle(page)
    page.locator(".kabal-text-labels-btn .bk-btn").first.click()
    visual_wait.idle(page)
    first = page.locator(".kabal-text-sample-label input").first
    first.fill("Pristine")
    first.press("Enter")
    visual_wait.idle(page)
    _until(page, lambda: _fig(page).get("y_title") == "S 2p share (%)" and "Pristine" in (_fig(page).get("ticks") or []))
    fig = _fig(page)
    _log(f"after Style ▸ Titles & labels: {json.dumps(fig, ensure_ascii=False)}")
    assert fig["ticks"][0] == "Pristine" and fig["ticks"][1] == "D 1.00 V" and not fig["title"]
    page.mouse.move(5, 995)
    page.screenshot(path=str(ARTIFACTS / "x1121b_p2_titles_labels.png"), full_page=False)
