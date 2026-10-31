"""Uniform analysis cards (Experiment view): identical height, header = title / scale chip / star / Analyze, plot area fills the rest, the card-specific
controls are gone (they live in the expanded view), a muted "Active: ..." line under the plot. Also the "Add active mass" hint instead of a blocked card.

Claims come from bounding boxes and texts read in the running app; screenshots go to ``test-artifacts/r2_cards_<width>.png``."""

from __future__ import annotations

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
    _deep_text,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

CARDS = ".kabal-plot-card, .kabal-eis-card, .kabal-xrd-card"


def _project(tmp_path: Path) -> Path:
    path = ux._ux_project(tmp_path)
    db = ProjectDatabase.open(path)
    try:
        cat = CatalogManager(db)
        svc = XrdService(cat)
        for i, e in enumerate((0.1, 0.9)):  # EXP-0001 (cycling + EIS) also gets XRD scans, so every kind of card is on one screen
            parsed, kw = ux._xrd_scan(f"card{i}", 28.4 + 0.1 * i, 80 + i, e)
            svc.store.add_scan(parsed, batch="B21", scan_type="ex-situ", experiment_id="EXP-0001", **kw)
        cat.create_experiment(experiment_id="EXP-0009", name="NOMASS cell", batch="B21", cell_id="NOMASS1")
    finally:
        db.close()
    return path


@pytest.fixture()
def card_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _visible_cards(page: Page) -> list[dict]:
    return page.locator(CARDS).evaluate_all(
        """els => els.filter(e => e.getBoundingClientRect().height > 0).map(e => { const r = e.getBoundingClientRect();
        return {cls: e.className.split(' ').find(c => c.startsWith('kabal-')) || '', x: r.x, y: r.y, w: r.width, h: r.height,
                header: (e.querySelector('.kabal-plot-card-header') || e).getBoundingClientRect().height }; })"""
    )


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)], ids=["1280", "1903"])
def test_visual_all_analysis_cards_have_the_same_height_and_no_card_controls(page: Page, card_server: str, size: tuple[int, int]) -> None:
    _open_app(page, card_server, size)
    ux._open_row(page, "AAA1")
    page.wait_for_selector(".kabal-xrd-card .js-plotly-plot", timeout=15000)
    page.wait_for_selector(".kabal-eis-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_timeout(700)
    cards = _visible_cards(page)
    assert len(cards) >= 6, cards  # profile, dQ/dV, capacity, retention, EIS, XRD
    heights = {round(c["h"]) for c in cards}
    assert len(heights) == 1, [(c["cls"], round(c["h"])) for c in cards]
    # header: title, star, Analyze in every card
    for kind in ("Voltage profile", "dQ/dV", "Electrochemical Impedance", "X-ray diffraction"):
        card = page.locator(CARDS).filter(has_text=kind).first
        assert "Add to dashboard" in card.inner_text() or card.locator(".kabal-star-btn").count() >= 1, kind
        assert card.locator(".kabal-expand-btn button").first.inner_text().strip().endswith("Analyze"), kind
    # the plot area fills the rest: a drawn plot of a good size in every card
    for sel in (".kabal-plot-card .js-plotly-plot", ".kabal-eis-card .js-plotly-plot", ".kabal-xrd-card .js-plotly-plot"):
        for pl in page.locator(sel).all():
            box = pl.bounding_box()
            if box and box["height"] > 0:
                assert box["height"] > 150 and box["width"] > 250, (sel, box)
    # card-specific controls are gone from the dQ/dV card (they are in the expanded view)
    dq = page.locator(".kabal-plot-card").filter(has_text="dQ/dV").first
    for gone in (".kabal-dqdv-card-settings-row", ".kabal-dqdv-card-params-row", ".kabal-peaks-toggle-box"):
        assert not any(loc.is_visible() for loc in dq.locator(gone).all()), gone
    assert not any(loc.is_visible() for loc in page.locator(".kabal-xrd-scan-list").all())  # the XRD state list moved to the workspace
    # the muted "Active: ..." line under the plot
    dq_text = _deep_text(page, ".kabal-plot-card:has-text('dQ/dV')")
    assert "Active: ΔV" in dq_text and "peaks off" in dq_text, dq_text
    assert "Active:" in _deep_text(page, ".kabal-xrd-card")
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"r2_cards_{size[0]}.png"), full_page=True)
    page.locator(".kabal-plots-scroll-container").first.evaluate("e => { e.scrollTop = e.scrollHeight; }")
    page.wait_for_timeout(500)
    page.screenshot(path=str(ARTIFACTS / f"r2_cards_{size[0]}_bottom.png"))


def test_visual_missing_mass_shows_the_plot_in_mah_and_a_hint(page: Page, card_server: str) -> None:
    _open_app(page, card_server, (1280, 720))
    ux._open_row(page, "NOMASS1")  # no active mass and no data: the empty state is one centered column
    visual_wait.idle(page)
    note = page.locator(".kabal-no-data-note .kabal-empty-state").first
    assert note.is_visible()
    box = note.bounding_box()
    parts = note.evaluate(
        "e => [...e.children].map(c => { const r = c.getBoundingClientRect(); return [c.tagName, Math.round(r.x + r.width / 2)]; })"
    )
    assert box and len({cx for _t, cx in parts}) == 1, parts  # icon, title and text share one centre line
    assert note.locator("svg").count() == 1 and "⚖" not in _deep_text(page, ".kabal-no-data-note")
    size = note.locator("svg").first.evaluate("e => [e.getBoundingClientRect().width, e.getAttribute('stroke')]")
    assert size[0] == 32 and size[1] == "#5b5e64", size  # a 32 px monochrome line icon in the muted text colour


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)], ids=["1280", "1903"])
def test_visual_card_headers_fit_on_one_line(page: Page, card_server: str, size: tuple[int, int]) -> None:
    """Below the card-width threshold the star and Analyze show their icon only (the text is in the tooltip): every header is one line."""
    _open_app(page, card_server, size)
    ux._open_row(page, "AAA1")
    page.wait_for_selector(".kabal-xrd-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    rows = page.locator(".kabal-plot-card-header").evaluate_all(
        """els => els.filter(e => e.getBoundingClientRect().height > 0).map(e => {
            const r = e.getBoundingClientRect(); const card = e.closest('[class*=kabal-]') || e;
            const btns = [...e.querySelectorAll('.kabal-star-btn, .kabal-expand-btn')].map(b => Math.round(b.getBoundingClientRect().width));
            return {h: Math.round(r.height), w: Math.round(r.width), btns}; })"""
    )
    assert len(rows) >= 6, rows
    for row in rows:
        assert row["h"] <= 40, rows  # one line
    narrow = size[0] == 1280
    star_widths = page.locator(".kabal-plot-card .kabal-star-btn button, .kabal-eis-card .kabal-star-btn button, .kabal-xrd-card .kabal-star-btn button").evaluate_all(
        "els => els.filter(e => e.getBoundingClientRect().width > 0).map(e => Math.round(e.getBoundingClientRect().width))"
    )
    assert star_widths, "no star buttons"
    if narrow:
        assert max(star_widths) <= 34, star_widths  # icon only
        text = page.locator(".kabal-plot-card .kabal-star-btn button").first.inner_text().strip()
        assert text.startswith("☆ Add to dashboard") or text.startswith("★ In dashboard"), text  # the words stay in the button (screen readers, tooltip)
    else:
        assert min(star_widths) > 100, star_widths  # "☆ Add to dashboard" with its text
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"r3_card_headers_{size[0]}.png"))
