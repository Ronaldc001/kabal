"""Visual: the automatic tick count of the Experiment cards, the Analyze view and Compare follows the real plot size (2026-11-19), like
a Dashboard panel: a size probe measures each plot area in the browser and the potential axis of the voltage profile gets the tick
count that fits it (``core.ticks.target_count``). Without a measured size that axis has no tick count at all (Plotly's own choice).

On the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent). Saved images (``test-artifacts/``):
``auto_ticks_experiment.png``, ``auto_ticks_analyze.png``, ``auto_ticks_compare.png``; ``auto_ticks_*_values.txt`` list the measured
sizes and tick counts read from the DOM.
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import Page

from kabal.core.ticks import target_count
from kabal.ui.plot_probe import quantised
from tests import visual_wait
from tests.test_visual_current_note import _open_rate_cell, pytestmark, server  # noqa: F401  (fixture and skip marks)
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    configure_page,
    enforce_test_timeout,
)

#: what the browser reports of a plot: its plot-area size, the potential axis's tick font and the tick count the figure carries
_READ = """
(host) => {
    const deep = (root, s) => { const out = []; const walk = (r) => { r.querySelectorAll(s).forEach((e) => out.push(e));
        r.querySelectorAll('*').forEach((e) => { if (e.shadowRoot) walk(e.shadowRoot); }); }; walk(root); return out; };
    if (!host) return null;
    const gd = deep(host.shadowRoot || host, '.js-plotly-plot').find((g) => g._fullLayout && g.getBoundingClientRect().width > 0)
        || (host.classList.contains('js-plotly-plot') ? host : null);
    if (!gd || !gd._fullLayout || !gd._fullLayout._size) return null;
    const ya = gd._fullLayout.yaxis;
    return { w: gd._fullLayout._size.w, h: gd._fullLayout._size.h, font: ya.tickfont.size, nticks: gd.layout.yaxis.nticks ?? null,
             title: (gd.layout.yaxis.title && gd.layout.yaxis.title.text) || '' };
}
"""


def _read(page: Page, selector: str) -> dict[str, Any] | None:
    loc = page.locator(selector).first
    return loc.evaluate(_READ) if loc.count() else None


def _settled(page: Page, selector: str, *, smaller_than: float | None = None) -> dict[str, Any]:
    """The plot's reading once its tick count fits its measured size (the probe has reported and the plot was drawn again);
    ``smaller_than``: also wait until the plot area is lower than that (px). At most 20 s."""
    last: dict[str, Any] | None = None
    for _ in range(100):  # a redraw may change the margins a little: wait until two readings agree
        visual_wait.idle(page)
        now = _read(page, selector)
        ready = now is not None and now["nticks"] is not None and (smaller_than is None or now["h"] < smaller_than)
        if ready and now == last:
            return now
        last = now if ready else None
        page.wait_for_timeout(200)
    raise AssertionError(f"{selector}: the tick count never settled; last reading {now!r}")


def _check(reading: dict[str, Any], where: str, lines: list[str]) -> None:
    _w, h = quantised([reading["w"], reading["h"]])
    want = target_count(h, float(reading["font"]), horizontal=False)
    lines.append(f"{where}: plot area {reading['w']:.0f} x {reading['h']:.0f} px, y tick font {reading['font']} px, "
                 f"y nticks {reading['nticks']} (expected {want} for {h} px); y title {reading['title']!r}")  # fmt: skip
    # one quantisation step of tolerance: the last re-measure after the redraw may sit on the other side of a 20 px step
    near = {target_count(h + d, float(reading["font"]), horizontal=False) for d in (-20, 0, 20)}
    assert reading["nticks"] in near, (where, reading, want)


CARD = ".kabal-plot-card:has-text('Voltage profile') .kabal-plot-wrapper"


def _card_reading(page: Page, url: str, lines: list[str]) -> dict[str, Any]:
    _open_rate_cell(page, url)
    page.locator(CARD).first.wait_for(state="visible", timeout=20000)
    small = _settled(page, CARD)
    _check(small, "experiment card", lines)
    return small


def test_visual_experiment_card_tick_count_follows_the_measured_size(page: Page, server: str) -> None:  # noqa: F811
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []
    _card_reading(page, server, lines)
    page.mouse.move(5, 5)
    page.locator(".kabal-plot-card:has-text('Voltage profile')").first.screenshot(path=str(ARTIFACTS / "auto_ticks_experiment.png"))
    (ARTIFACTS / "auto_ticks_experiment_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_visual_analyze_tick_count_follows_the_measured_size(page: Page, server: str) -> None:  # noqa: F811
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []
    small = _card_reading(page, server, lines)
    page.locator(".kabal-plot-card:has-text('Voltage profile') .kabal-expand-btn button").first.click()
    visual_wait.idle(page)
    big = _settled(page, ".kabal-expanded-plot-wrapper")
    _check(big, "analyze", lines)
    assert big["h"] > small["h"] and big["nticks"] > small["nticks"], (small, big)  # a bigger plot gets more ticks
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    page.screenshot(path=str(ARTIFACTS / "auto_ticks_analyze.png"))
    (ARTIFACTS / "auto_ticks_analyze_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_visual_compare_tick_count_follows_the_measured_size(page: Page, server: str) -> None:  # noqa: F811
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []
    _open_app(page, server, (1600, 1000))
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(0).check()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=20000)
    reading = _settled(page, ".kabal-one-plot-wrapper")
    _check(reading, "compare (1600 x 1000 window)", lines)
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    page.locator(".kabal-one-plot-card").first.screenshot(path=str(ARTIFACTS / "auto_ticks_compare.png"))
    page.set_viewport_size({"width": 1100, "height": 700})  # a smaller window: a smaller plot, fewer ticks
    smaller = _settled(page, ".kabal-one-plot-wrapper", smaller_than=reading["h"] - 40)
    _check(smaller, "compare (1100 x 700 window)", lines)
    assert smaller["nticks"] <= reading["nticks"], (reading, smaller)
    (ARTIFACTS / "auto_ticks_compare_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
