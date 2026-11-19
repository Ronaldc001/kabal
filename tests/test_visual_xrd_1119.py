"""Visual checks of the XRD round of 2026-11-19 at 1280 px: heatmap saturation and two-scale colour bar (Part 1), the scan-order
selector (Part 3) and Identify peaks (Part 4). Claims come from the DOM and the figure data; screenshots go to
``test-artifacts/xrd1119_*.png`` and the values read to ``xrd1119_values_<part>.txt``."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_ux import _tick, ux_server  # noqa: F401

pytestmark = [pytest.mark.visual]


def _choose_view(page: Page, label: str) -> None:
    page.locator(".kabal-xrd-view-select select").first.select_option(label=label)
    visual_wait.idle(page)


def _visible(page: Page, css: str) -> bool:
    loc = page.locator(css)
    return loc.count() > 0 and loc.first.is_visible()


def _to_compare_xrd(page: Page, server: str, view: str) -> None:
    _open_app(page, server, (1280, 900))
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "BBB1")
    visual_wait.open_plot_card(page)
    page.wait_for_selector(".kabal-xrd-view-select select", timeout=10000)
    _choose_view(page, view)


def _heatmap(page: Page) -> dict:
    return page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(
        """gd => { const h = gd.data.find(t => t.type === 'heatmap') || {};
                   const notes = (gd.layout.annotations || []).filter(a => (a.name || '').startsWith('kabal-hm-')).map(a => a.text);
                   const shapes = (gd.layout.shapes || []).filter(s => (s.name || '') === 'kabal-hm-split').length;
                   return {zmin: h.zmin, zmax: h.zmax, ncolours: Array.isArray(h.colorscale) ? h.colorscale.length : String(h.colorscale),
                           marks: notes, split_lines: shapes}; }"""
    )


def _set_slider(page: Page, css: str, value: float, lo: float, hi: float) -> None:
    """Click a Panel slider's track at the place of ``value``."""
    base = page.locator(f"{css} .noUi-base").first
    base.scroll_into_view_if_needed()
    box = base.bounding_box()
    assert box is not None
    page.mouse.click(box["x"] + box["width"] * (value - lo) / (hi - lo), box["y"] + box["height"] / 2)
    visual_wait.idle(page)


def test_visual_heatmap_saturation_and_two_scales(page: Page, ux_server: str) -> None:
    lines: list[str] = []
    _to_compare_xrd(page, ux_server, "Heatmap vs potential")
    for css in (".kabal-xrd-hm-saturate", ".kabal-xrd-hm-colour-mode"):
        assert _visible(page, css), css
    assert not _visible(page, ".kabal-xrd-hm-split")
    before = _heatmap(page)
    lines.append(f"default: {json.dumps(before)}")
    assert before["marks"] == []
    _set_slider(page, ".kabal-xrd-hm-saturate", 50.0, 5.0, 100.0)
    page.wait_for_timeout(600)
    visual_wait.idle(page)
    sat = _heatmap(page)
    lines.append(f"saturated: {json.dumps(sat)}")
    assert any(m.startswith("≥ ") and m.endswith(" %") for m in sat["marks"]), sat
    assert abs(sat["zmax"] - before["zmax"]) > 1e-6  # the manual top replaces the percentile clip
    page.locator(".kabal-xrd-cmp-sec-heatmap").first.screenshot(path=str(ARTIFACTS / "xrd1119_heatmap_saturate_controls.png"))
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1119_heatmap_saturated.png"))
    page.get_by_role("button", name="Two scales", exact=True).first.click()
    visual_wait.idle(page)
    assert _visible(page, ".kabal-xrd-hm-split")
    page.wait_for_timeout(600)
    visual_wait.idle(page)
    two = _heatmap(page)
    lines.append(f"two scales: {json.dumps(two)}")
    assert two["split_lines"] == 1 and "20 %" in two["marks"] and isinstance(two["ncolours"], int) and two["ncolours"] > 10, two
    # the "20 %" label lies right of the plot area (review of 2026-11-20), measured on screen
    gap = page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(
        """gd => { const bg = gd.querySelector('.nsewdrag') || gd.querySelector('.bglayer rect');
                   const plotRight = bg.getBoundingClientRect().right;
                   const lab = [...gd.querySelectorAll('.annotation')].find(a => (a.textContent || '').trim() === '20 %');
                   return lab ? lab.getBoundingClientRect().left - plotRight : null; }"""
    )
    lines.append(f"split label left edge - plot right edge: {gap} px")
    assert gap is not None and gap >= 0, gap
    assert page.locator(".kabal-xrd-hm-clip input").first.is_disabled()  # saturation is in effect: the clip is greyed out
    note = page.locator(".kabal-xrd-hm-top-note div").first.inner_text()
    lines.append(f"note: {note}")
    assert "In effect: saturation" in note
    page.locator(".kabal-xrd-cmp-sec-heatmap").first.screenshot(path=str(ARTIFACTS / "xrd1119_heatmap_two_scale_controls.png"))
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1119_heatmap_two_scale.png"))
    page.screenshot(path=str(ARTIFACTS / "xrd1119_heatmap_page_1280.png"), full_page=True)
    (ARTIFACTS / "xrd1119_values_part1.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_visual_scan_order_selector(page: Page, ux_server: str) -> None:
    """Part 3: "Order scans by" in the cascade, "vs state of charge" and the heatmap; Reaction path labels read from the figure."""
    lines: list[str] = []
    _to_compare_xrd(page, ux_server, "Cascade")
    plot = ".kabal-one-plot .js-plotly-plot"
    for view, shot in (("Cascade", "cascade"), ("vs state of charge", "soc"), ("Heatmap vs potential", "heatmap")):
        _choose_view(page, view)
        assert _visible(page, ".kabal-xrd-scan-order"), view
        page.locator(".kabal-xrd-scan-order select").first.select_option(label="Reaction path")
        visual_wait.idle(page)
        page.wait_for_timeout(500)
        got = page.locator(plot).first.evaluate(
            """gd => ({
                 labels: (gd.layout.annotations || []).filter(a => ['kabal-cascade-label', 'kabal-soc-label'].includes(a.name)).map(a => [a.text, a.font && a.font.color]),
                 ticks: Object.keys(gd.layout).filter(k => k.startsWith('yaxis')).map(k => gd.layout[k].ticktext).filter(t => t && t.length)
               })"""
        )
        lines.append(f"{view} / Reaction path: {json.dumps(got, ensure_ascii=False)}")
        assert got["labels"] or got["ticks"], (view, got)
        page.locator(".kabal-xrd-cmp-sec-view").first.screenshot(path=str(ARTIFACTS / f"xrd1119_order_{shot}_control.png"))
        page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / f"xrd1119_order_{shot}_path.png"))
        page.locator(".kabal-xrd-scan-order select").first.select_option(label="Potential")  # back to the default for the next view
        visual_wait.idle(page)
    (ARTIFACTS / "xrd1119_values_part3.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_visual_several_reference_files_at_once(page: Page, ux_server: str, tmp_path) -> None:
    """Part 2: the Compare upload takes several files in one pick; each is added to the library under its file name."""
    lines: list[str] = []
    _to_compare_xrd(page, ux_server, "Cascade")
    files = []
    for name, d in (("PhaseA_1119.csv", 3.12), ("PhaseB_1119.csv", 2.71)):
        p = tmp_path / name
        p.write_text(f"d,I\n{d},100\n{d / 1.6:.4f},40\n", encoding="ascii")
        files.append(str(p))
    inp = page.locator(".kabal-xrd-cmp-ref-file input[type=file]").first
    assert inp.get_attribute("multiple") is not None
    inp.set_input_files(files)
    page.wait_for_timeout(1500)  # the browser sends the files' bytes to the server
    visual_wait.idle(page)
    page.locator(".kabal-xrd-cmp-ref-add button").first.click()
    visual_wait.idle(page)
    added = page.get_by_text("Added 2 references", exact=False).locator("visible=true").first
    try:
        added.wait_for(state="visible", timeout=10000)
    finally:
        page.locator(".kabal-xrd-cmp-sec-refs").first.screenshot(path=str(ARTIFACTS / "xrd1119_refs_multi_upload.png"))
    msg = added.inner_text()
    lines.append(f"message: {msg}")
    assert "Added 2 references" in msg and "PhaseA_1119" in msg and "PhaseB_1119" in msg, msg
    page.locator(".kabal-xrd-cmp-sec-refs").first.screenshot(path=str(ARTIFACTS / "xrd1119_refs_multi_upload.png"))
    (ARTIFACTS / "xrd1119_values_part2.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
