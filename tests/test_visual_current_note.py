"""Visual: the current as a muted footer note on the cycling cards, in their Analyze views, in Compare (one line per cell) and on dashboard
panels, on the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent) plus one constant-current cell.

The note sits below the plot, never inside it: read from the DOM, its box starts below the plot's box and inside the card.
Saved images (``test-artifacts/``): ``current_note_cards.png``, ``current_note_analyze.png``, ``current_note_compare.png``,
``current_note_dashboard.png``; ``current_note_values.txt`` lists the texts read from the DOM.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

DATA = Path("tests/data/rate_bcd")
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"
XCL08 = Path("tests/data/2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr")

pytestmark = [
    pytest.mark.visual,
    pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/"),
]

ALL_STEPS = "Currents: 2, 5, 10, 20, 1 µA (C/290–C/14)"
CARDS = {"Voltage profile": "profile", "dQ/dV": "dqdv", "Capacity & efficiency": "capacity", "Retention": "retention"}


@pytest.fixture
def server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = tmp_path / "note.batdb"
    db = ProjectDatabase.create_new(db_file)
    try:
        catalog = CatalogManager(db)
        res = ImportService(db, catalog).import_files(sorted(p for p in DATA.iterdir() if p.is_file()), skip_format_duplicates=True)
        assert not res.failed_files, res.failed_files
        if XCL08.is_file():
            assert not ImportService(db, catalog).import_files([XCL08], skip_format_duplicates=True).failed_files
        catalog.set_composition_capacities({"LFP": 170.0})
    finally:
        db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def _deep_text(page: Page, selector: str) -> str:
    return " ".join(
        str(
            page.locator(selector).first.evaluate(
                """el => { let t = ''; const walk = (n) => { if (n.nodeName === 'STYLE') return; if (n.nodeType === 3) { t += n.textContent + ' '; return; }
                    if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes.forEach(walk); }; walk(el); return t; }"""
            )
        ).split()
    )


def _open_rate_cell(page: Page, url: str) -> None:
    _open_app(page, url, (1600, 1000))
    page.locator(".kabal-exp-row:has-text('PROJA')").first.locator("button").first.click()
    visual_wait.idle(page)
    page.mouse.move(1590, 990)
    page.locator(".kabal-card-current-line").first.wait_for(state="attached", timeout=20000)


def test_visual_cards_analyze_and_dashboard_name_the_current(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []
    _open_rate_cell(page, server)
    page.locator(".kabal-plot-card:has-text('Voltage profile')").first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)

    # 1) every cycling card: the note is in the footer, below its plot and inside the card; the rate card has none
    for title in CARDS:
        card = page.locator(f".kabal-plot-card:has-text('{title}')").first
        text = _deep_text(page, f".kabal-plot-card:has-text('{title}') .kabal-card-current-line")
        lines.append(f"card {title}: {text!r}")
        assert text == ALL_STEPS, (title, text)
        cb = card.bounding_box()
        nb = card.locator(".kabal-card-current-line").first.bounding_box()
        pb = card.locator(".js-plotly-plot").first.bounding_box()
        assert cb and nb and pb
        assert nb["y"] >= pb["y"] + pb["height"] - 1, (title, nb, pb)  # below the plot, not over it
        assert nb["y"] + nb["height"] <= cb["y"] + cb["height"] + 1 and nb["x"] >= cb["x"], (title, nb, cb)  # inside the card
    assert page.locator(".kabal-rate-card .kabal-card-current-line").count() == 0
    # no plot carries the text
    in_plot = page.evaluate(
        "() => [...document.querySelectorAll('.js-plotly-plot')].filter(gd => (gd.innerText || '').includes('Current')).length"
    )
    assert in_plot == 0
    page.mouse.move(1590, 990)
    page.locator(".kabal-plot-card:has-text('Voltage profile')").first.scroll_into_view_if_needed()
    page.screenshot(path=str(ARTIFACTS / "current_note_cards.png"))

    # 2) the Current chips narrow what the note says
    page.locator(".kabal-exp-controls-bar .kabal-current-bar-chips .bk-btn", has_text="5 µA").first.click()
    visual_wait.idle(page)
    one = _deep_text(page, ".kabal-plot-card:has-text('Voltage profile') .kabal-card-current-line")
    lines.append(f"after choosing 5 µA: {one!r}")
    assert one == "Current: 5 µA · C/58", one
    page.locator(".kabal-exp-controls-bar .kabal-current-bar-chips .bk-btn", has_text="5 µA").first.click()  # back to every step
    visual_wait.idle(page)

    # 3) the Analyze view of the voltage profile: the note under the plot, the 4:3 box unchanged
    box_before = page.locator(".kabal-plot-card:has-text('Voltage profile') .kabal-plot-wrapper").first.bounding_box()
    assert box_before
    page.locator(".kabal-plot-card:has-text('Voltage profile') .kabal-expand-btn button").first.click()
    visual_wait.idle(page)
    note = page.locator(".kabal-expanded-current-line:visible").first
    note.wait_for(state="visible", timeout=20000)
    text = _deep_text(page, ".kabal-expanded-current-line:visible")
    lines.append(f"analyze (profile): {text!r}")
    assert text == ALL_STEPS, text
    wrapper = page.locator(".kabal-expanded-plot-wrapper").first.bounding_box()
    plot = page.locator(".kabal-expanded-plot-wrapper .js-plotly-plot").first.bounding_box()
    nb = note.bounding_box()
    assert wrapper and plot and nb
    assert nb["y"] >= plot["y"] + plot["height"] - 1 and nb["y"] + nb["height"] <= wrapper["y"] + wrapper["height"] + 1, (nb, plot, wrapper)
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    page.screenshot(path=str(ARTIFACTS / "current_note_analyze.png"))

    # 4) a dashboard panel made with the star carries the same note in its footer
    page.locator(".kabal-expanded-chrome .kabal-star-btn button, .kabal-expanded-side-panel .kabal-star-btn button").first.click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
    page.locator(".kabal-add-dash-combo input").first.fill("Currents")
    page.locator(".kabal-add-dash-ok button").first.click()
    page.wait_for_selector(".kabal-add-dash-done", state="visible")
    page.locator(".kabal-add-dash-open button").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-dash-panel .js-plotly-plot").first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    foot = _deep_text(page, ".kabal-dash-panel .kabal-dash-footnote")
    lines.append(f"dashboard panel footer: {foot!r}")
    assert foot == ALL_STEPS, foot
    panel = page.locator(".kabal-dash-panel").first
    fb = panel.locator(".kabal-dash-footnote").first.bounding_box()
    pb = panel.locator(".js-plotly-plot").first.bounding_box()
    assert fb and pb and fb["y"] >= pb["y"] + pb["height"] - 1, (fb, pb)
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    panel.screenshot(path=str(ARTIFACTS / "current_note_dashboard.png"))
    (ARTIFACTS / "current_note_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.skipif(not XCL08.is_file(), reason="second sample file not present")
def test_visual_compare_names_the_current_of_each_cell(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _open_app(page, server, (1600, 1000))
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(0).check()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(1).check()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=20000)
    page.locator(".kabal-compare-current-note .kabal-current-note").first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    texts = page.locator(".kabal-compare-current-note .kabal-current-note").all_inner_texts()
    texts = [" ".join(t.split()) for t in texts]
    (ARTIFACTS / "current_note_compare_values.txt").write_text("\n".join(texts) + "\n", encoding="utf-8")
    assert len(texts) == 2, texts
    assert any(t.endswith(ALL_STEPS) and " — " in t for t in texts), texts
    assert any(" — Current: " in t for t in texts), texts
    card = page.locator(".kabal-one-plot-card").first.bounding_box()
    nb = page.locator(".kabal-compare-current-note").first.bounding_box()
    pb = page.locator(".kabal-one-plot .js-plotly-plot").first.bounding_box()
    assert card and nb and pb and nb["y"] >= pb["y"] + pb["height"] - 1, (nb, pb)
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    page.locator(".kabal-one-plot-card").first.screenshot(path=str(ARTIFACTS / "current_note_compare.png"))
