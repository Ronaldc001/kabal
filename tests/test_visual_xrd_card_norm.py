"""Phase 10a: the "Normalise patterns to" selector in the Experiment XRD card header, at half width (an experiment) and full width (a
sample-only entry). Claims come from bounding boxes and the title's scroll / client width read in the running app; screenshots
``test-artifacts/p10a_card_header_<mode>_<width>.png``."""

from __future__ import annotations

import json
from collections.abc import Generator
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
    _open_app,
    _serve,
    _stop,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]


def _project(tmp_path: Path) -> Path:
    path = tmp_path / "norm.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="B21 xrd", batch="B21", cell_id="ZQ6")
    svc = XrdService(cat)
    for i in range(3):
        parsed, kw = ux._xrd_scan(f"2026_10_13_RC_B21_scan{i}", 28.4 + 0.1 * i, 60 + i, None)
        svc.store.add_scan(parsed, batch="B21", scan_type="ex-situ", experiment_id="EXP-0001", **kw)
    parsed, kw = ux._xrd_scan("2026_10_15_RC_V2S3_reactivo", 28.6, 70, None)
    svc.store.add_scan(parsed, scan_type="ex-situ", **kw)  # a sample-only entry: its card is full width
    db.close()
    return path


@pytest.fixture()
def norm_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _header(page: Page) -> dict:
    """Boxes of the card header parts and whether the title text is cut (scrollWidth > clientWidth)."""
    page.wait_for_selector(".kabal-xrd-card .kabal-xrd-card-norm select", state="visible", timeout=10000)
    h2 = page.locator(".kabal-xrd-card .kabal-xrd-card-title h2").first
    sel = page.locator(".kabal-xrd-card .kabal-xrd-card-norm select").first
    star = page.locator(".kabal-xrd-card .kabal-star-btn button").first
    expand = page.locator(".kabal-xrd-card .kabal-xrd-expand button").first
    card = page.locator(".kabal-xrd-card").first
    return {
        "card": card.bounding_box(),
        "title": h2.bounding_box(),
        "title_cut": h2.evaluate("e => e.scrollWidth > e.clientWidth + 1"),
        "title_text_px": h2.evaluate("e => e.scrollWidth"),
        "title_text": h2.evaluate("e => e.innerText.trim()"),
        "title_tip": h2.get_attribute("title"),
        "select": sel.bounding_box(),
        "select_value": sel.evaluate("e => e.options[e.selectedIndex].text"),
        "star": star.bounding_box(),
        "expand": expand.bounding_box(),
    }


def _check(h: dict) -> None:
    t, s, st, ex, c = h["title"], h["select"], h["star"], h["expand"], h["card"]
    assert h["select_value"] == "Maximum", h
    assert not h["title_cut"] and h["title_tip"] == "X-ray diffraction (XRD)", h  # never an ellipsis: the short name when narrow
    # one row, left to right, no overlap, all inside the card
    assert t["x"] + t["width"] <= s["x"] + 1 and s["x"] + s["width"] <= st["x"] + 1 and st["x"] + st["width"] <= ex["x"] + 1, h
    centres = [b["y"] + b["height"] / 2 for b in (s, st, ex)]
    assert max(centres) - min(centres) <= 3, h
    assert ex["x"] + ex["width"] <= c["x"] + c["width"] + 1, h


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)], ids=["1280", "1903"])
def test_visual_card_header_with_the_normalisation_selector(page: Page, norm_server: str, size: tuple[int, int]) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    report = {}
    _open_app(page, norm_server, size)
    ux._open_row(page, "ZQ6")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    visual_wait.idle(page)
    half = _header(page)
    _check(half)
    # a half-width card under 600 px shows "XRD" (the full name in the tooltip), a wider one the full name
    assert half["title_text"] == ("XRD" if half["card"]["width"] <= 600 else "X-ray diffraction (XRD)"), half
    page.screenshot(path=str(ARTIFACTS / f"p10a_card_header_half_{size[0]}.png"), clip=half["card"])
    report["half"] = half
    # the sample-only entry: the card alone, full width
    page.locator(".kabal-xrd-row").filter(has_text="reactivo").first.locator("button").first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    full = _header(page)
    _check(full)
    assert full["title_text"] == "X-ray diffraction (XRD)", full
    page.screenshot(path=str(ARTIFACTS / f"p10a_card_header_full_{size[0]}.png"), clip=full["card"])
    report["full"] = full
    (ARTIFACTS / f"p10a_card_header_{size[0]}.json").write_text(json.dumps(report, indent=1), encoding="utf-8", newline="\n")
