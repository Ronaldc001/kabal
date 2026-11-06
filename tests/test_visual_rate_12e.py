"""Visual (Phase 12e) on the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent): the Rate capability card
with its new controls (Exclude, Retention), its ☆, and the panel it makes on a Dashboard.

Saved images (``test-artifacts/``): ``rate_12e_card.png`` (the card row: plot + Rate steps with the controls, retention vs first step),
``rate_12e_card_within.png`` (Retention: vs each step's first cycle, cycle 1 excluded), ``rate_12e_dashboard_panel.png`` (the panel on
the Dashboard). ``rate_12e_values.txt`` lists the values read from the DOM and the Plotly figures in the browser."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_rate_12b import (  # noqa: F401  (fixture re-exported)
    DATA,
    ROOT,
    _open_experiment,
    _wait_figure,
    server,
)
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [
    pytest.mark.visual,
    pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/"),
]

RATE = ".kabal-rate-card"
STEPS = ".kabal-rate-steps-card"


def _deep_text(page: Page, selector: str) -> str:
    return str(
        page.locator(selector).first.evaluate(
            """el => { let t = ''; const walk = (n) => { if (n.nodeName === 'STYLE') return; if (n.nodeType === 3) { t += n.textContent + ' '; return; }
                if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes.forEach(walk); }; walk(el); return t; }"""
        )
    )


def _row_shot(page: Page, name: str) -> None:
    card = page.locator(RATE).first
    card.scroll_into_view_if_needed()
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    a, b = card.bounding_box(), page.locator(STEPS).first.bounding_box()
    assert a and b
    x0, y0 = min(a["x"], b["x"]), min(a["y"], b["y"])
    x1, y1 = max(a["x"] + a["width"], b["x"] + b["width"]), max(a["y"] + a["height"], b["y"] + b["height"])
    page.screenshot(path=str(ARTIFACTS / name), clip={"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0})


def test_visual_rate_card_controls_star_and_dashboard_panel(page: Page, server: str) -> None:  # noqa: F811
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []
    _open_experiment(page, server)
    page.locator(RATE).first.scroll_into_view_if_needed()
    _wait_figure(page, RATE, "gd.data && gd.data.length > 0")
    visual_wait.idle(page)
    table = _deep_text(page, STEPS)
    assert "Exclude" in table and "Retention" in table and "vs first step" in table and "vs each step's first cycle" in table
    assert "step mean ÷ mean of the first rate step" in table
    ticks = page.locator(f"{RATE} .js-plotly-plot").first.evaluate("gd => gd.layout.xaxis.ticktext")
    lines.append(f"card x ticks: {ticks}")
    _row_shot(page, "rate_12e_card.png")

    # exclude cycle 1, and retention within each step
    box = page.locator(f"{STEPS} .kabal-rate-exclude-input input").first
    box.fill("1")
    box.press("Enter")
    visual_wait.idle(page)
    page.locator(f"{STEPS} .kabal-rate-retention-btn button:has-text(\"vs each step's first cycle\")").first.click()
    visual_wait.idle(page)
    table = _deep_text(page, STEPS)
    assert "excluded 1" in table and "last ÷ first included cycle of each step" in table, table
    ret_name = page.locator(f"{RATE} .js-plotly-plot").first.evaluate(
        "gd => gd.data.filter(t => t.name && t.name.startsWith('Retention')).map(t => t.name)"
    )
    legend = page.locator(f"{RATE} .js-plotly-plot").first.evaluate("gd => gd.data.filter(t => t.showlegend !== false).map(t => t.name)")
    lines.append(f"card legend after the change: {legend}; retention traces: {ret_name}")
    assert any("Retention within the step" in str(n) for n in legend), legend
    _row_shot(page, "rate_12e_card_within.png")

    # ☆ on the card -> a new dashboard -> the panel
    star = page.locator(f"{RATE} .kabal-star-btn button").first
    assert star.inner_text().strip().startswith("☆ Add to dashboard")
    star.click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
    what = _deep_text(page, ".kabal-add-dash-what")
    lines.append(f"star dialog: {what.strip()}")
    assert "Rate capability" in what
    page.locator(".kabal-add-dash-combo input").first.fill("Rate tests")
    page.locator(".kabal-add-dash-ok button").first.click()
    page.wait_for_selector(".kabal-add-dash-done", state="visible")
    page.locator(".kabal-add-dash-open button").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    panel = page.locator(".kabal-dash-panel").first
    panel.locator(".js-plotly-plot").first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    text = _deep_text(page, ".kabal-dash-panel")
    lines.append(f"panel text: {' '.join(text.split())}")
    assert "Rate capability" in text and "retention within each step" in text, text
    dash_ticks = panel.locator(".js-plotly-plot").first.evaluate("gd => gd.layout.xaxis.ticktext")
    lines.append(f"panel x ticks: {dash_ticks}")
    assert list(dash_ticks) == list(ticks)
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    panel.screenshot(path=str(ARTIFACTS / "rate_12e_dashboard_panel.png"))
    (ARTIFACTS / "rate_12e_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
