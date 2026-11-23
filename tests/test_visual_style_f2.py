"""Visual (Phase 8d F2) at 1280 px: the default template reproduces today's look, the Style panel, curve colours and a restyle.

Saved images (``test-artifacts/``):

* ``f2_experiment_default.png`` / ``f2_experiment_bypassed.png``: the Experiment view with the restyle on (``Kabal (screen)``) and with the
  template's own restyle bypassed (``_restyle_template``; the app-wide rules of the styled pane, automatic ticks, typesetting and
  margins, apply in both since 2026-11-19/21). The two must be the same bytes: the default template changes nothing on screen.
* ``f2_tab_closed.png``: the page with the drawer closed (the STYLE tab on the right edge).
* ``f2_style_panel.png``: the Style drawer open over the Experiment view; ``f2_curve_colours.png``: its curve-colour editor;
  ``f2_cycle1_recoloured.png``: Cycle 1 of the voltage profile set to magenta from the editor.
* ``f2_slide_template.png``: the Experiment view after choosing ``Slide 16:9`` in the panel.
* ``f2_dashboard_style.png``: the Dashboard with the Style drawer and its panel list.

``f2_values.txt`` lists the values read from the Plotly figures in the browser.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.ui import app_style
from kabal.ui.app_style import AppStyle
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    _project,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

SIZE = (1280, 800)
CANVAS = ".kabal-canvas-container"


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    app_style.set_active_style(AppStyle(), refresh=False)
    app_style.clear_view_curve_colors()
    srv, url = _serve(_project(tmp_path, "f2.batdb", with_dashboard=True))
    try:
        yield url
    finally:
        _stop(srv)
        app_style.set_active_style(AppStyle(), refresh=False)
        app_style.clear_view_curve_colors()


def _open_experiment(page: Page, url: str) -> None:
    _open_app(page, url, SIZE)
    page.locator(".kabal-exp-row").first.locator("button").first.click()
    visual_wait.idle(page)
    page.locator(f"{CANVAS} .js-plotly-plot").nth(2).wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    page.mouse.move(SIZE[0] - 60, SIZE[1] - 5)
    page.wait_for_timeout(800)


def _profile_info(page: Page) -> dict:
    return page.locator(f"{CANVAS} .js-plotly-plot").first.evaluate(
        """gd => ({tick: gd.layout.xaxis.tickfont && gd.layout.xaxis.tickfont.size,
                   title: gd.layout.xaxis.title && gd.layout.xaxis.title.font && gd.layout.xaxis.title.font.size,
                   colours: gd.data.map(t => (t.line && t.line.color) || null), names: gd.data.map(t => t.name || '')})"""
    )


def _plot_shots(page: Page) -> list[bytes]:
    """PNG bytes of every Plotly plot of the canvas (the claim is about the plots, not about the page around them)."""
    plots = page.locator(f"{CANVAS} .js-plotly-plot")
    shots = [plots.nth(i).screenshot() for i in range(plots.count()) if plots.nth(i).is_visible()]
    page.mouse.move(SIZE[0] - 60, SIZE[1] - 5)
    return shots


def _pixel_diff(a: Path, b: Path) -> str:
    """How many pixels of two screenshots differ (Pillow is only used when it happens to be installed)."""
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return "Pillow not installed: not measured"
    d = ImageChops.difference(Image.open(a).convert("RGB"), Image.open(b).convert("RGB"))
    n = sum(1 for v in d.get_flattened_data() if v != (0, 0, 0)) if hasattr(d, "get_flattened_data") else -1
    return f"bbox {d.getbbox()}, {n} differing pixels"


def _button(page: Page, text: str):
    return page.locator(".bk-btn", has_text=text).first


def test_visual_default_template_reproduces_todays_look_and_the_style_panel(page: Page, server: str, monkeypatch: pytest.MonkeyPatch) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []

    _open_experiment(page, server)
    page.locator(CANVAS).first.screenshot(path=str(ARTIFACTS / "f2_experiment_default.png"))
    default_plots = _plot_shots(page)
    default_info = _profile_info(page)
    lines.append(f"default template, profile plot: {default_info}")

    # A new session draws every pane without the template's own restyle. Since 2026-11-19/21 the styled pane also applies app-wide
    # rules that are not the template (automatic ticks from the measured size, typesetting, the top margin); before, this bypass
    # replaced the whole pane by a plain Plotly pane, which then differed by those rules, not by the template.
    with monkeypatch.context() as m:
        m.setattr(app_style, "_restyle_template", lambda *_a, **_k: None)
        _open_experiment(page, server)
        page.locator(CANVAS).first.screenshot(path=str(ARTIFACTS / "f2_experiment_bypassed.png"))
        bypassed_plots = _plot_shots(page)
        bypassed_info = _profile_info(page)
    lines.append(f"restyle bypassed, profile plot: {bypassed_info}")
    same = [a == b for a, b in zip(default_plots, bypassed_plots, strict=True)]
    lines.append(f"{len(same)} plot screenshots, byte-identical: {same}")
    lines.append(f"whole canvas: {_pixel_diff(ARTIFACTS / 'f2_experiment_default.png', ARTIFACTS / 'f2_experiment_bypassed.png')}")
    assert default_info == bypassed_info
    assert len(default_plots) >= 2 and all(same), "the default template changed the look of a plot"
    (ARTIFACTS / "f2_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def test_visual_the_style_panel_recolours_previews_and_follows_the_dashboard(page: Page, server: str) -> None:
    """The second half of the F2 check (split on 2026-11-11: one test opened the app three times and passed 60 s)."""
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []
    _open_experiment(page, server)
    default_info = _profile_info(page)
    page.screenshot(path=str(ARTIFACTS / "f2_tab_closed.png"))
    tab = page.locator(".kabal-style-tab-btn .bk-btn").first.bounding_box()
    lines.append(f"STYLE tab box: {tab}")
    assert tab is not None and tab["width"] <= 32 and tab["height"] <= 90 and tab["x"] + tab["width"] >= SIZE[0] - 2
    _button(page, "STYLE").click()
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "f2_style_panel.png"))
    _button(page, "Curves: colours & lines").click()  # renamed in the review of 2026-11-10
    visual_wait.idle(page)
    page.locator(".kabal-style-curves select").first.select_option(label="Voltage profile")
    visual_wait.idle(page)
    # a plot coloured by cycle shows its gradient first; its single curves are under "Customise individual curves…"
    if page.locator(".kabal-style-customise-btn .bk-btn").first.is_visible():
        page.locator(".kabal-style-customise-btn .bk-btn").first.click()
        visual_wait.idle(page)
    page.locator(".kabal-drawer-sheet-style .kabal-series-rows input[type=color]").first.wait_for(state="attached", timeout=10000)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "f2_curve_colours.png"))
    sheet_text = _deep_text(page, ".kabal-drawer-sheet-style")
    lines.append(f"style drawer text: {' '.join(sheet_text.split())}")
    assert "Template" in sheet_text and "Palette" in sheet_text and "Cycle 1" in sheet_text

    picker = page.locator(".kabal-drawer-sheet-style .kabal-series-rows input[type=color]").first
    picker.evaluate("el => { el.value = '#ff00ff'; el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); }")
    for _ in range(50):
        if "#FF00FF" in [str(c).upper() for c in _profile_info(page)["colours"]]:
            break
        page.wait_for_timeout(100)
    recoloured = _profile_info(page)
    lines.append(f"after Cycle 1 -> magenta: {recoloured}")
    assert "#FF00FF" in [str(c).upper() for c in recoloured["colours"]]
    page.screenshot(path=str(ARTIFACTS / "f2_cycle1_recoloured.png"))

    page.locator(".kabal-style-panel select").first.select_option(label="Slide 16:9")
    for _ in range(50):
        if _profile_info(page)["tick"] != default_info["tick"]:
            break
        page.wait_for_timeout(100)
    slide = _profile_info(page)
    lines.append(f"Slide 16:9 template, profile plot: {slide}")
    assert slide["tick"] > default_info["tick"]
    visual_wait.idle(page)
    page.screenshot(path=str(ARTIFACTS / "f2_slide_template.png"))
    page.locator(".kabal-style-panel select").first.select_option(label="★ Kabal (screen)")  # back to the project default (Slide was a preview)
    visual_wait.idle(page)

    page.locator(".kabal-mode-switcher .bk-btn", has_text="Dashboard").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-dash-panel .js-plotly-plot").first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    if not page.locator(".kabal-drawer-sheet-style").first.is_visible():
        _button(page, "STYLE").click()
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    page.screenshot(path=str(ARTIFACTS / "f2_dashboard_style.png"))
    dash_text = _deep_text(page, ".kabal-drawer-sheet-style")
    lines.append(f"dashboard style drawer text: {' '.join(dash_text.split())}")
    assert "Plots of Dashboard" in dash_text and "No plot with curves" not in dash_text  # the panels are listed
    with (ARTIFACTS / "f2_values.txt").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
