"""Phase 9b.1 visual tests (Playwright): KK view, DRT card with peaks, Expand criterion curve, Compare overlay.

Every claim is read from the DOM / the Plotly figure of the running app; screenshots are saved to
``test-artifacts/`` (kk_view.png, kk_options.png, drt_card.png, drt_expanded.png, drt_compare.png).
"""

from __future__ import annotations

import _thread
import contextlib
import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import panel as pn
import pytest
from playwright.sync_api import Page, expect

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.app import KabalApp
from tests.test_eis_ui import _create_mock_eis_experiment

pytestmark = [pytest.mark.visual]

ARTIFACTS = Path("test-artifacts")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout() -> Generator[None, None, None]:
    """Hard per-test limit of 60 s."""
    timer = threading.Timer(60.0, lambda: _thread.interrupt_main())
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@pytest.fixture(autouse=True)
def configure_page_timeouts(page: Page) -> None:
    page.set_default_timeout(10000)
    page.set_default_navigation_timeout(10000)


@pytest.fixture(scope="module")
def drt_server(tmp_path_factory: pytest.TempPathFactory) -> Generator[str, None, None]:
    """App server with two synthetic EIS experiments (A has one KK-inconsistent point)."""
    db_file = tmp_path_factory.mktemp("drt_visual") / "drt_visual.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    _, spectra_a = _create_mock_eis_experiment(catalog, "EXP-DRT-A", "Cell DRT A", n_spectra=2)
    _create_mock_eis_experiment(catalog, "EXP-DRT-B", "Cell DRT B", n_spectra=2)
    catalog.con.execute(
        "UPDATE eis_points SET z_re_Ohm = z_re_Ohm * 1.5 WHERE spectrum_id = ? AND point_index = 10",
        [spectra_a[0].spectrum_id],
    )
    db.set_meta("last_viewed_experiment_id", "EXP-DRT-A")
    db.close()

    port = _free_port()
    server = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port,
        show=False,
        threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )
    time.sleep(1.0)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        with contextlib.suppress(Exception):
            server.stop()
            if hasattr(server, "join"):
                server.join(timeout=3.0)

def _deep_text(locator: Any) -> str:
    """Visible text of an element including its shadow-DOM descendants."""
    return str(
        locator.evaluate(
            """el => { let t = ''; const walk = (n) => {
                if (n.nodeType === 3) { t += n.textContent + ' '; return; }
                if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk);
                n.childNodes.forEach(walk); };
                walk(el); return t; }"""
        )
    )


def _open_experiment(page: Page, url: str, name: str = "Cell DRT A") -> None:
    page.goto(url, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    page.locator(f".kabal-exp-row:has-text('{name}')").first.click()
    page.wait_for_timeout(300)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    page.wait_for_selector(".kabal-eis-card .js-plotly-plot", timeout=10000)


def _wait_idle(page: Page) -> None:
    page.wait_for_timeout(300)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=15000)


#: Plotly figure facts + clipping checks read from the DOM (axis titles and plot inside the wrapper).
_FIG_JS = """(gd) => {
    const wrapCls = ['kabal-eis-wrapper', 'kabal-dashboard-plot-wrapper', 'kabal-expanded-plot-wrapper'];
    let wrap = null, el = gd, hops = 0;
    while (el && !wrap && hops++ < 60) {
        if (el.classList && wrapCls.some(c => el.classList.contains(c))) wrap = el;
        else el = el.parentElement || (el.getRootNode && el.getRootNode().host) || null;
    }
    if (!wrap) throw new Error('plot wrapper not found');
    const wr = wrap.getBoundingClientRect();
    const inside = (r) => r.left >= wr.left - 1.5 && r.right <= wr.right + 1.5 && r.top >= wr.top - 1.5 && r.bottom <= wr.bottom + 1.5;
    const titles = Array.from(gd.querySelectorAll('.g-xtitle, .g-ytitle, .g-x2title, .g-y2title, .g-xtitle text'))
        .map(el => { const r = el.getBoundingClientRect(); return { cls: el.getAttribute('class'), w: r.width, inside: r.width === 0 || inside(r), text: el.textContent }; });
    const L = gd._fullLayout;
    const out = { gd: inside(gd.getBoundingClientRect()), titles: titles,
        xr: L.xaxis ? L.xaxis.range : null, yr: L.yaxis ? L.yaxis.range : null,
        x2r: L.xaxis2 ? L.xaxis2.range : null, x2title: L.xaxis2 && L.xaxis2.title ? L.xaxis2.title.text : null,
        x2tickvals: L.xaxis2 ? L.xaxis2.tickvals : null, x2ticktext: L.xaxis2 ? L.xaxis2.ticktext : null,
        xtitle: L.xaxis && L.xaxis.title ? L.xaxis.title.text : null, ytitle: L.yaxis && L.yaxis.title ? L.yaxis.title.text : null,
        y2title: L.yaxis2 && L.yaxis2.title ? L.yaxis2.title.text : null,
        traces: gd.data.length, shapes: (gd.layout.shapes || []).length };
    let outside = 0;
    for (const tr of gd.data) {
        if (!tr.x || !tr.y || !(tr.mode || '').includes('lines')) continue;
        for (let i = 0; i < tr.x.length; i++) {
            const x = tr.x[i], y = tr.y[i];
            if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
            const xr = (tr.xaxis === 'x2' ? L.xaxis2 : L.xaxis).range, yr = ((tr.yaxis || 'y') === 'y2' ? L.yaxis2 : L.yaxis).range;
            const xv = (L.xaxis.type === 'log') ? Math.log10(x) : x;
            const lo = Math.min(xr[0], xr[1]) - 1e-6, hi = Math.max(xr[0], xr[1]) + 1e-6;
            if (xv < lo || xv > hi || y < Math.min(yr[0], yr[1]) - 1e-6 || y > Math.max(yr[0], yr[1]) + 1e-6) outside++;
        }
    }
    out.outside = outside;
    const leg = gd.querySelector('.legend');
    const lr = leg ? leg.getBoundingClientRect() : null;
    const gr = gd.getBoundingClientRect();
    out.fill = Math.min(gr.width / wr.width, gr.height / wr.height);
    out.legendInside = !lr || lr.width === 0 || inside(lr);
    const topRects = Array.from(gd.querySelectorAll('.x2tick text, .g-x2title')).map(e => e.getBoundingClientRect()).filter(r => r.width > 0);
    const hit = (a, b) => !(a.right <= b.left || a.left >= b.right || a.bottom <= b.top || a.top >= b.bottom);
    out.legendOverlapsTopAxis = !!lr && lr.width > 0 && topRects.some(r => hit(lr, r));
    const plotRect = gd.querySelector('.nsewdrag') ? gd.querySelector('.nsewdrag').getBoundingClientRect() : null;
    out.legendCoversPlot = !!lr && lr.width > 0 && !!plotRect && hit(lr, plotRect);
    return out;
}"""



def _see(scope: Any, text: str, exact: bool = False) -> None:
    """The text is rendered AND visible (Playwright pierces shadow DOM and checks visibility)."""
    expect(scope.get_by_text(text, exact=exact).first).to_be_visible()


def _not_see(scope: Any, text: str, exact: bool = True) -> None:
    expect(scope.get_by_text(text, exact=exact).first).to_be_hidden()


def _big_viewport(page: Page) -> None:
    page.set_viewport_size({"width": 1700, "height": 1500})


def _boxes(page: Page) -> dict[str, dict[str, float]]:
    out = {}
    for name, sel in (("eis", ".kabal-eis-card"), ("drt", ".kabal-drt-card")):
        box = page.locator(sel).first.bounding_box()
        assert box is not None, f"{sel} has no bounding box"
        out[name] = box
    return out


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)])
def test_visual_eis_and_drt_cards_do_not_overlap(page: Page, drt_server: str, size: tuple[int, int]) -> None:
    """The EIS and DRT cards sit side by side without overlapping (before and after computing)."""
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _open_experiment(page, drt_server)
    for stage in ("before compute", "after compute"):
        if stage == "after compute":
            page.locator(".kabal-drt-card button:has-text('Compute DRT')").first.click()
            page.wait_for_selector(".kabal-drt-card .js-plotly-plot", timeout=20000)
            _wait_idle(page)
        b = _boxes(page)
        e, d = b["eis"], b["drt"]
        x_overlap = not (e["x"] + e["width"] <= d["x"] + 1 or d["x"] + d["width"] <= e["x"] + 1)
        y_overlap = not (e["y"] + e["height"] <= d["y"] + 1 or d["y"] + d["height"] <= e["y"] + 1)
        assert not (x_overlap and y_overlap), f"EIS and DRT cards overlap {stage} at {size}: eis={e} drt={d}"
        # every header control of each card lies inside its own card (none spills under the neighbour)
        for card_name, sel in (("eis", ".kabal-eis-card"), ("drt", ".kabal-drt-card")):
            box = b[card_name]
            for btn in page.locator(f"{sel} .kabal-plot-card-header button").all():
                bb = btn.bounding_box()
                assert bb is not None
                assert bb["x"] >= box["x"] - 1 and bb["x"] + bb["width"] <= box["x"] + box["width"] + 1, (
                    f"{card_name} header button {btn.inner_text()!r} spills out of its card {stage} at {size}: "
                    f"button={bb} card={box}"
                )


def test_visual_kk_view_and_options(page: Page, drt_server: str) -> None:
    """KK view: residual axes, +-threshold lines, summary text, hollow flagged points, options panel."""
    _big_viewport(page)
    _open_experiment(page, drt_server)
    card = page.locator(".kabal-eis-card").first
    card.locator("button:has-text('KK')").first.click()
    _wait_idle(page)
    plot = card.locator(".js-plotly-plot").first
    expect(plot).to_be_visible()

    info = plot.evaluate(_FIG_JS)
    assert info["ytitle"] == "Re residual (%)" and info["y2title"] == "Im residual (%)"
    assert info["shapes"] >= 4, info  # +-threshold on both subplots (+ zero lines)
    assert info["gd"], "KK plot not inside its wrapper"
    assert all(t["inside"] for t in info["titles"]), f"axis titles clipped: {info['titles']}"
    assert info["outside"] == 0, f"{info['outside']} residual points outside the axis ranges"
    assert info["legendInside"], info
    symbols = plot.evaluate("gd => Array.from(gd.data[0].marker.symbol || [])")
    assert "circle-open" in symbols, "KK-flagged points are not hollow"

    _see(card, "points pass in total")
    _see(card, "of 51 points pass")

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    card.screenshot(path=str(ARTIFACTS / "kk_view.png"))
    assert (ARTIFACTS / "kk_view.png").exists()

    # Options: threshold choices, exclusion toggle, fit type, series C0 with the Auto evidence
    card.locator("button:has-text('Options')").first.click()
    page.wait_for_timeout(300)
    opts = page.locator(".kabal-kk-options").first
    expect(opts).to_be_visible()
    for needle in ("0.5 %", "1 %", "2 %", "5 %", "Custom", "Exclude KK-flagged points", "Fit type", "Auto", "Series C0 decision", "phase ratio"):
        _see(opts, needle)
    ob, cb = opts.bounding_box(), card.bounding_box()
    assert ob and cb and ob["x"] >= cb["x"] - 1 and ob["x"] + ob["width"] <= cb["x"] + cb["width"] + 1, "options overflow the card"
    card.screenshot(path=str(ARTIFACTS / "kk_options.png"))

    # Exclude flagged points: the Nyquist plot loses the flagged point(s)
    card.locator("button:has-text('Nyquist')").first.click()
    _wait_idle(page)
    n_before = plot.evaluate("gd => gd.data[0].x.length")
    opts.locator("input[type='checkbox']").first.check()
    _wait_idle(page)
    n_after = plot.evaluate("gd => gd.data[0].x.length")
    assert n_after < n_before, f"exclusion did not remove points ({n_before} -> {n_after})"


def test_visual_drt_card_peaks_top_axis_and_expand(page: Page, drt_server: str) -> None:
    """DRT card: one-click compute, peaks, f_c top axis, no clipping, Expand with criterion curve."""
    import math

    _big_viewport(page)
    _open_experiment(page, drt_server)
    drt = page.locator(".kabal-drt-card").first
    expect(drt).to_be_visible()
    expect(drt.locator("button:has-text('Compute DRT')").first).to_be_visible()
    _see(drt, "Not computed")

    drt.locator("button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-drt-card .js-plotly-plot", timeout=20000)
    _wait_idle(page)
    plot = drt.locator(".js-plotly-plot").first
    expect(plot).to_be_visible()

    info = plot.evaluate(_FIG_JS)
    assert info["ytitle"] == "γ (Ω)" and "τ (s)" in info["xtitle"], info
    assert info["x2title"] == "f<sub>c</sub> (Hz)", info
    # top axis = same coordinate as tau, labelled with f_c = 1/(2 pi tau) (read from the rendered axes)
    lo, hi = info["xr"]
    assert abs(info["x2r"][0] - lo) < 1e-9 and abs(info["x2r"][1] - hi) < 1e-9, info
    assert info["x2tickvals"] and len(info["x2tickvals"]) == len(info["x2ticktext"])
    mult = {"M": 1e6, "k": 1e3, "m": 1e-3}
    for tau_v, text in zip(info["x2tickvals"], info["x2ticktext"], strict=True):
        f_lbl = float(text[:-1]) * mult[text[-1]] if text[-1] in mult else float(text)
        assert abs(math.log10(1.0 / (2 * math.pi * tau_v)) - math.log10(f_lbl)) < 1e-6, (tau_v, text)
    # zoom the tau axis: the f_c axis follows (Plotly 'matches')
    zoomed = plot.evaluate(
        """async gd => { await window.Plotly.relayout(gd, {'xaxis.range': [-5, -3]});
                         return [gd._fullLayout.xaxis.range, gd._fullLayout.xaxis2.range, gd._fullLayout.xaxis2.tickvals]; }"""
    )
    assert abs(zoomed[0][0] + 5) < 1e-6 and abs(zoomed[1][0] + 5) < 1e-6 and abs(zoomed[1][1] + 3) < 1e-6, zoomed
    plot.evaluate("async gd => { await window.Plotly.relayout(gd, {'xaxis.autorange': true}); }")
    assert info["gd"] and all(t["inside"] for t in info["titles"]), f"DRT plot or titles clipped: {info}"
    assert info["outside"] == 0, f"{info['outside']} DRT points outside the axis ranges"
    assert info["legendInside"], f"legend clipped: {info}"
    assert not info["legendOverlapsTopAxis"], f"legend overlaps the f_c axis: {info}"
    assert not info["legendCoversPlot"], f"legend covers the plot area: {info}"

    peaks = plot.evaluate(
        """gd => gd.data.filter(t => (t.mode || '').includes('markers') && t.hovertemplate && t.hovertemplate.includes('R ='))
                       .map(t => t.hovertemplate)"""
    )
    assert peaks, "no peak markers"
    assert all("τ =" in h and "f<sub>c</sub>" in h and "R =" in h for h in peaks)
    _see(drt, "median of 2 optima")
    wrapper = drt.locator(".kabal-eis-wrapper").first.bounding_box()
    assert wrapper and abs(wrapper["width"] - wrapper["height"]) <= 4.0, wrapper
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    drt.screenshot(path=str(ARTIFACTS / "drt_card.png"))

    # Expand: criterion curve with the lambda in use + every parameter; cycling/EIS controls hidden
    drt.locator("button:has-text('Expand')").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", timeout=10000)
    page.wait_for_selector(".kabal-expanded-side-panel .js-plotly-plot", timeout=10000)
    page.wait_for_timeout(400)
    side = page.locator(".kabal-expanded-side-panel").first
    for needle in ("DRT details", "λ in use", "R∞", "L0", "Series C0", "Engine", "τ (s)"):  # "τ (s)": peak table
        _see(side, needle)
    for hidden in ("Cycles", "Direction", "Units", "EIS Options"):
        _not_see(side, hidden)
    crit_title = side.locator(".js-plotly-plot").first.evaluate("gd => gd.layout.title.text")
    assert "λ =" in crit_title or "NOT FOUND" in crit_title, crit_title
    crit_names = side.locator(".js-plotly-plot").first.evaluate("gd => gd.data.map(t => t.name)")
    assert "λ in use" in crit_names
    big = page.locator(".kabal-expanded-plot-wrapper .js-plotly-plot").first
    exp_info = big.evaluate(_FIG_JS)
    assert exp_info["fill"] >= 0.9, f"expanded plot fills only {exp_info['fill']:.2f} of its wrapper"
    assert exp_info["gd"] and all(t["inside"] for t in exp_info["titles"]) and exp_info["outside"] == 0, exp_info
    assert not exp_info["legendOverlapsTopAxis"] and not exp_info["legendCoversPlot"] and exp_info["legendInside"], exp_info
    page.screenshot(path=str(ARTIFACTS / "drt_expanded.png"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)


def test_visual_compare_drt_overlay(page: Page, drt_server: str) -> None:
    """Compare dashboard: DRT overlay of two experiments, one lambda, colours per experiment."""
    _big_viewport(page)
    page.goto(drt_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)
    checkboxes = page.locator(".kabal-exp-row input[type='checkbox']")
    for i in range(checkboxes.count()):
        if not checkboxes.nth(i).is_checked():
            checkboxes.nth(i).check()
            page.wait_for_timeout(100)
    _wait_idle(page)
    page.locator(".kabal-layout-mode-btn button:has-text('Dashboard'), button:has-text('Dashboard')").first.click()
    _wait_idle(page)

    card = page.locator(".kabal-compare-drt-card").first
    expect(card).to_be_visible(timeout=10000)
    card.locator("button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-compare-drt-card .js-plotly-plot", timeout=20000)
    _wait_idle(page)
    plot = card.locator(".js-plotly-plot").first
    expect(plot).to_be_visible()
    info = plot.evaluate(_FIG_JS)
    colors = plot.evaluate(
        "gd => Array.from(new Set(gd.data.filter(t => t.mode === 'lines' && t.line && t.line.dash !== 'dash').map(t => t.line.color)))"
    )
    n_curves = plot.evaluate("gd => gd.data.filter(t => t.mode === 'lines').length")
    assert n_curves == 4, f"expected 4 overlaid spectra (2 experiments x 2), got {n_curves}"
    assert len(colors) == 2, f"expected one colour per experiment, got {colors}"
    assert info["gd"] and all(t["inside"] for t in info["titles"]) and info["outside"] == 0, info
    assert info["legendInside"] and not info["legendOverlapsTopAxis"] and not info["legendCoversPlot"], info
    _see(card, "median of 4 optima")
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    card.screenshot(path=str(ARTIFACTS / "drt_compare.png"))