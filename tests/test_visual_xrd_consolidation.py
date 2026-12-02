"""Consolidation run, visual: the stacked Difference figure and the redesigned Phase evolution, read back from the running app.

Claims come from the Plotly figure in the DOM; screenshots go to ``test-artifacts/`` (xrd_consol_*.png)."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests import test_visual_xrd_ux as _ux
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _no_page_scroll,
    _open_app,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_ux import _tick

ux_server = _ux.ux_server  # the fixture, re-exported so it applies here

# 180 s per test instead of the ini's 60 s (2026-12-02, only for this file and three other visual files): the file's total time
# matches the run of 2026-11-23; its tests only tip over 60 s on a loaded machine. The last-resort interrupt timer follows this
# marker (visual_wait.interrupt_limit).
pytestmark = [pytest.mark.visual, pytest.mark.timeout(180)]

_FIG = """gd => ({
    traces: gd.data.map(d => ({name: d.name, n: (d.x || []).length, symbol: d.marker ? d.marker.symbol : null, y: d.y ? Array.from(d.y).slice(0, 8) : null})),
    yr: Object.keys(gd.layout).filter(k => /^yaxis\\d*$/.test(k)).map(k => ({k: k, range: gd.layout[k].range || null, title: gd.layout[k].title ? gd.layout[k].title.text : null})),
    zero_lines: (gd.layout.shapes || []).filter(s => s.y0 === 0 && s.y1 === 0).length,
    labels: (gd.layout.annotations || []).map(a => a.text),
    h: gd.getBoundingClientRect().height, w: gd.getBoundingClientRect().width})"""


def _open_xrd_compare(page: Page, url: str) -> None:
    _open_app(page, url)
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "BBB1")  # the XRD-only experiment: three scans
    visual_wait.compare_plot(page, "XRD cascade")
    page.wait_for_selector(".kabal-xrd-compare-controls", timeout=10000)
    _wait_count(page, ".kabal-compare-main-container .js-plotly-plot", 1)
    visual_wait.idle(page)


def _fig(page: Page) -> dict:
    return dict(page.locator(".kabal-compare-main-container .js-plotly-plot").first.evaluate(_FIG))


def test_visual_difference_is_a_stacked_pair_per_scan_with_a_zero_line_and_a_common_scale(
    page: Page, ux_server: str
) -> None:
    _open_xrd_compare(page, ux_server)
    page.locator(".kabal-xrd-view-select select").first.select_option(label="Difference")
    visual_wait.idle(page)
    f = _fig(page)
    names = [t["name"] for t in f["traces"]]
    assert len(names) == 6 and sum("−" in n for n in names) == 2, (
        names
    )  # three scans: the reference is not subtracted from itself
    assert f["zero_lines"] == 2, f["zero_lines"]  # one zero line under each scan's difference
    axes = {a["k"]: a for a in f["yr"]}
    diff_axes = [axes["yaxis2"], axes["yaxis4"]]
    assert all(a["range"] and abs(a["range"][0] + a["range"][1]) < 1e-9 for a in diff_axes), (
        diff_axes
    )  # symmetric about zero
    assert diff_axes[0]["range"] == diff_axes[1]["range"]  # the same y scale for every scan
    assert axes["yaxis"]["range"] == axes["yaxis3"]["range"]  # and the overlays share theirs
    assert f["h"] > 420 and f["w"] > 500, (f["h"], f["w"])
    assert not any("Δ2θ" in str(t) for t in f["labels"])  # not aligned: no shift in the labels
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-diff")
    page.locator(".kabal-xrd-diff-align input").first.check()
    visual_wait.idle(page)
    f2 = _fig(page)
    assert sum("Δ2θ = " in str(t) for t in f2["labels"]) == 2, f2["labels"]  # the shift found is part of each label
    page.screenshot(path=str(ARTIFACTS / "xrd_consol_difference.png"), full_page=True)
    _no_page_scroll(page)


def test_visual_phase_evolution_marks_detections_not_detected_and_the_order_of_measurement(
    page: Page, ux_server: str
) -> None:
    _open_xrd_compare(page, ux_server)
    page.locator(".kabal-xrd-view-select select").first.select_option(label="Phase evolution")
    visual_wait.idle(page)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-refs")
    page.locator(".kabal-xrd-cmp-ref-checks input").first.check()
    visual_wait.idle(page)
    _wait_count(page, ".kabal-compare-main-container .js-plotly-plot", 1)
    f = _fig(page)
    line = next(t for t in f["traces"] if (t["name"] or "").startswith("Si list"))
    assert line["name"].startswith("Si list · 28."), line[
        "name"
    ]  # a peak list has no Miller indices; a CIF phase would show {hkl}
    assert all(v is None or v >= 0 for v in line["y"]), line["y"]  # never a negative area
    keys = [t["name"] for t in f["traces"]]
    assert {"charge", "discharge", "not detected (hollow, at 0)", "overlapped (no area)"} <= set(keys), keys
    notes = _deep_text(page, ".kabal-xrd-notes")
    assert "Hollow = not detected" in notes and "order of measurement" in notes, notes
    page.screenshot(path=str(ARTIFACTS / "xrd_consol_phase_evolution.png"), full_page=True)
