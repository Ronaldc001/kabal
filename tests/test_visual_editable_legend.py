"""Visual: the legend is editable on the plot (2026-11-19). Dragging the legend box moves it and the position is stored in the plot's
look (it survives a redraw); clicking a legend name opens Plotly's text editor and the new name is stored as that curve's legend name.
The test server runs in this process, so the stored look is read directly. Saved: ``test-artifacts/legend_dragged.png``,
``legend_renamed.png``; values in ``legend_values.txt``."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from kabal.core.linking import format_base_experiment_label
from kabal.ui import app_style
from tests import visual_wait
from tests.test_visual_export_f3 import _open_experiment, server  # noqa: F401  (the synthetic project and its server)
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]
CARD = ".kabal-plot-card:has-text('Capacity & efficiency')"
#: the experiment the test opens (the first Library row of ``test_visual_export_f3._project``), as stored there
EXP_0001 = {"experiment_id": "EXP-0001", "name": "Cell 1", "batch": "B21", "cell_id": "ZQ6"}


def _legend_box(page: Page) -> dict[str, float]:
    box = page.locator(f"{CARD} .legend .bg").first.bounding_box()
    assert box is not None, "no legend box"
    return box


def _wait_for(cond, timeout_s: float = 10.0, page: Page | None = None) -> bool:
    import time

    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if cond():
            return True
        if page is not None:
            page.wait_for_timeout(100)
    return bool(cond())


def test_visual_drag_the_legend_and_edit_a_name_on_the_plot(page: Page, server: str) -> None:  # noqa: F811
    app_style.clear_view_looks()
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []
    _open_experiment(page, server)
    page.locator(CARD).first.scroll_into_view_if_needed()
    page.locator(f"{CARD} .legend .bg").first.wait_for(state="attached", timeout=15000)
    visual_wait.idle(page)
    # normal mode: the toggle reads "✎ Edit legend"; the legend is not draggable (no edits in the plot's config)
    toggle = page.locator(f"{CARD} .kabal-legend-mode").first
    toggle.wait_for(state="visible", timeout=10000)
    assert "Edit legend" in (toggle.text_content() or "")
    cfg = lambda: page.locator(f"{CARD} .js-plotly-plot").first.evaluate("gd => JSON.stringify((gd._context || {}).edits || {})")
    lines.append(f"normal mode: button {toggle.text_content()!r}, edits {cfg()}")
    assert "legendPosition\":true" not in cfg()
    page.locator(CARD).first.screenshot(path=str(ARTIFACTS / "legend_mode_normal.png"))
    toggle.click()
    assert _wait_for(lambda: "Done" in (toggle.text_content() or "") and "legendPosition\":true" in cfg(), page=page), cfg()
    lines.append(f"edit mode: button {toggle.text_content()!r}, edits {cfg()}")
    page.locator(CARD).first.screenshot(path=str(ARTIFACTS / "legend_mode_editing.png"))
    visual_wait.idle(page)
    before = _legend_box(page)
    plot = page.locator(f"{CARD} .js-plotly-plot").first.bounding_box()
    # drag the legend box by its frame: 40 % of the plot to the left and a little down
    sx, sy = before["x"] + 4, before["y"] + before["height"] / 2
    page.mouse.move(sx, sy)
    page.mouse.down()
    for k in range(1, 11):
        page.mouse.move(sx - plot["width"] * 0.4 * k / 10, sy + 40 * k / 10)
        page.wait_for_timeout(20)
    page.mouse.up()
    stored = lambda: app_style.view_look("experiment", "capacity_ce").legend_layout
    assert _wait_for(lambda: "x" in stored(), page=page), "the dragged position was not stored"
    lines.append(f"legend dragged: stored {stored()}")
    visual_wait.idle(page)
    after = _legend_box(page)
    lines.append(f"legend box before {before['x']:.0f},{before['y']:.0f} after {after['x']:.0f},{after['y']:.0f}")
    assert after["x"] < before["x"] - plot["width"] * 0.25, (before, after)
    page.mouse.move(5, 5)
    page.locator(CARD).first.screenshot(path=str(ARTIFACTS / "legend_dragged.png"))

    # the position survives a redraw (Show grid redraws every card)
    app_style.refresh_panes()
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    again = _legend_box(page)
    assert abs(again["x"] - after["x"]) < 3 and abs(again["y"] - after["y"]) < 3, (after, again)

    # click a legend name: Plotly's editor opens; the typed name is stored as that curve's legend name
    # the curve's entry (not a Charge / CE key), found by its experiment: the label the app gives EXP-0001 of the fixture (since the
    # display-name round of 2026-11-19 a name read from a file, "Cell 1", is not a display name: the label is "B21 · ZQ6")
    label = format_base_experiment_label(EXP_0001)
    text = page.locator(f"{CARD} .legend .legendtext", has_text=label).first
    old = text.text_content()
    text.click()
    editor = page.locator(".plugin-editable.editable").first
    editor.wait_for(state="visible", timeout=5000)
    page.keyboard.press("Control+A")
    page.keyboard.type("Renamed cell")
    page.mouse.click(5, 5)  # leaving the editor commits the text
    legends = lambda: app_style.view_look("experiment", "capacity_ce").legends
    assert _wait_for(lambda: "Renamed cell" in legends().values(), page=page), legends()
    lines.append(f"legend name {old!r} -> stored {legends()}")
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    assert "Renamed cell" in [t.text_content() for t in page.locator(f"{CARD} .legend .legendtext").all()]
    vis = page.locator(f"{CARD} .js-plotly-plot").first.evaluate("gd => gd.data.map(t => [t.name, t.visible === undefined ? true : t.visible])")
    lines.append(f"traces after the edit (name, visible): {vis}")
    page.locator(CARD).first.screenshot(path=str(ARTIFACTS / "legend_renamed.png"))
    assert all(v is True for _n, v in vis), vis  # editing a name never hides a curve

    # "✓ Done": back to normal; a click on an entry hides its curve again (Plotly's standard)
    toggle = page.locator(f"{CARD} .kabal-legend-mode").first
    toggle.click()
    assert _wait_for(lambda: "Edit legend" in (toggle.text_content() or "") and "legendPosition\":true" not in cfg(), page=page), cfg()
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    # in normal mode Plotly's toggle rectangle lies over the entry (its standard click target): click at the text's place
    page.locator(f"{CARD} .legend .legendtext", has_text="Renamed cell").first.click(force=True)
    hidden = lambda: page.locator(f"{CARD} .js-plotly-plot").first.evaluate(
        "gd => gd.data.filter(t => t.visible === 'legendonly').map(t => t.name)"
    )
    assert _wait_for(lambda: bool(hidden()), page=page), "a click in normal mode did not hide the curve"
    lines.append(f"after Done, click on 'Renamed cell': hidden traces {hidden()}")
    page.locator(CARD).first.screenshot(path=str(ARTIFACTS / "legend_mode_done_click.png"))
    (ARTIFACTS / "legend_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    app_style.clear_view_looks()
