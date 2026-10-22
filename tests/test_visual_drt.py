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


@pytest.fixture()
def drt_server(tmp_path: Path) -> Generator[str, None, None]:
    """App server with two synthetic EIS experiments (A has one KK-inconsistent point); fresh per test."""
    db_file = tmp_path / "drt_visual.batdb"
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

# --------------------------------------------------------------------------------------------------
# Layout (F), EIS controls (G), lambda criterion plot (A), manual lambda (C), sensitivity legend (B),
# shown-spectra-only legend (D), top-axis title vs mode bar (I), expanded selector (H), KK in DRT card (J)
# --------------------------------------------------------------------------------------------------

_DEEP = """
const deep = (root, sel) => { const res = []; const walk = (r) => { for (const el of r.querySelectorAll(sel)) res.push(el);
    for (const el of r.querySelectorAll('*')) { if (el.shadowRoot) walk(el.shadowRoot); } }; walk(root); return res; };
const within = (el, sel) => deep(el.shadowRoot || el, sel);
"""

_LAYOUT_JS = "() => {" + _DEEP + """
  const region = deep(document, '.kabal-plots-region')[0];
  const measure = (cardSel) => {
    const card = deep(document, cardSel)[0]; if (!card) return null;
    const wrap = within(card, '.kabal-eis-wrapper')[0]; const gd = within(card, '.js-plotly-plot')[0];
    const cr = card.getBoundingClientRect(), wr = wrap.getBoundingClientRect();
    return { cardW: cr.width, w: wr.width, h: wr.height, gdW: gd && gd._fullLayout ? gd._fullLayout.width : null,
             gdH: gd && gd._fullLayout ? gd._fullLayout.height : null };
  };
  const rr = region.getBoundingClientRect();
  const offenders = deep(region.shadowRoot || region, '*').filter(e => e.getBoundingClientRect().right > rr.right + 1 && e.getBoundingClientRect().width > 0)
    .map(e => [e.tagName.toLowerCase() + '.' + (e.className || '').toString().slice(0, 40), Math.round(e.getBoundingClientRect().right - rr.right), Math.round(e.getBoundingClientRect().width)])
    .sort((a, b) => b[1] - a[1]).slice(0, 6);
  return { vw: window.innerWidth, offenders: offenders, docScrollW: document.documentElement.scrollWidth, regionScrollW: region.scrollWidth,
           regionClientW: region.clientWidth, regionClientH: region.clientHeight, eis: measure('.kabal-eis-card'), drt: measure('.kabal-drt-card') };
}"""


def _check_layout(page: Page, tag: str, size: tuple[int, int]) -> None:
    m = page.evaluate(_LAYOUT_JS)
    where = f"{tag} at {size}: {m}"
    assert m["docScrollW"] <= m["vw"] + 1, f"page scrolls horizontally, {where}"
    assert m["regionScrollW"] <= m["regionClientW"] + 1, f"plots region scrolls horizontally, {where}"
    for name in ("eis", "drt"):
        d = m[name]
        assert d is not None, where
        inner = d["cardW"] - 24
        assert abs(d["w"] - d["h"]) <= 3, f"{name} plot not square, {where}"
        assert d["w"] <= inner + 1, f"{name} plot wider than its card, {where}"
        assert d["w"] <= max(m["regionClientH"], 280) + 1, f"{name} plot taller than the visible region, {where}"
        assert d["w"] >= 0.7 * min(inner, m["regionClientH"]) or d["w"] >= 279, f"{name} plot far smaller than the space, {where}"
        if d["gdW"] is not None:
            assert abs(d["gdW"] - d["w"]) <= 3 and abs(d["gdH"] - d["h"]) <= 3, f"{name} Plotly not resized to the wrapper, {where}"


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)])
def test_visual_layout_no_horizontal_scroll_square_plots_follow_library(
    page: Page, drt_server: str, size: tuple[int, int]
) -> None:
    """No horizontal scroll with the Library open or closed; square plots follow the available space."""
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _open_experiment(page, drt_server)
    page.locator(".kabal-drt-card button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-drt-card .js-plotly-plot", timeout=20000)
    _wait_idle(page)
    page.wait_for_timeout(500)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    _check_layout(page, "library open", size)
    page.screenshot(path=str(ARTIFACTS / f"layout_{size[0]}_library_open.png"))
    open_w = page.evaluate(_LAYOUT_JS)["eis"]["w"]

    page.locator(".kabal-library-collapse-btn, button:has-text('◀')").first.click()
    page.wait_for_timeout(700)
    _wait_idle(page)
    _check_layout(page, "library closed", size)
    page.screenshot(path=str(ARTIFACTS / f"layout_{size[0]}_library_closed.png"))
    closed_w = page.evaluate(_LAYOUT_JS)["eis"]["w"]
    assert closed_w >= open_w - 1, f"plot did not grow/stay when the Library closed: {open_w} -> {closed_w}"

    page.locator(".kabal-library-expand-btn, button:has-text('▶')").first.click()
    page.wait_for_timeout(700)
    _wait_idle(page)
    _check_layout(page, "library reopened", size)


def test_visual_eis_controls_one_row_options_and_inside_legend(page: Page, drt_server: str) -> None:
    """EIS card: one wrapping row [type] [spectra] [markers] [options] [Expand]; Nyquist legend inside the plot."""
    page.set_viewport_size({"width": 1903, "height": 960})
    _open_experiment(page, drt_server)
    card = page.locator(".kabal-eis-card").first
    wanted = ["Nyquist", "Bode", "KK", "All", "One", "Pick...", "Options", "Expand"]
    boxes = {text: card.locator(f"button:has-text('{text}')").first.bounding_box() for text in wanted}
    boxes["Markers"] = card.locator("select:has(option:has-text('Semicircle tops'))").first.bounding_box()
    assert all(b is not None for b in boxes.values()), boxes
    ref = boxes["Nyquist"]
    for name, b in boxes.items():  # same row: every control's vertical extent overlaps the first control's
        assert b["y"] < ref["y"] + ref["height"] and b["y"] + b["height"] > ref["y"], f"{name} is not on the first row at 1903x960: {boxes}"
    order = [card.locator(f"button:has-text('{x}')").first.bounding_box()["x"] for x in ("Nyquist", "All", "Options", "Expand")]
    assert order == sorted(order), f"unexpected control order {order}"

    # the display options are NOT in the main row: Area / Equal axes / Exclude Z' / Max Z' / Save defaults hidden until Options
    for hidden in ("Area", "Equal axes", "Save defaults"):
        _not_see(card, hidden, exact=False)
    card.locator("button:has-text('Options')").first.click()
    page.wait_for_timeout(300)
    for needle in ("Area", "Equal axes", "Exclude Z", "Max Z", "Save defaults", "Lin-KK options"):
        _see(card, needle)
    card.screenshot(path=str(ARTIFACTS / "eis_controls_1903.png"))

    # Nyquist legend is inside the plot area, not above it
    card.locator("button:has-text('Options')").first.click()
    plot = card.locator(".js-plotly-plot").first
    geo = plot.evaluate(
        "gd => { const l = gd.querySelector('.legend'); const p = gd.querySelector('.nsewdrag'); if (!l || !p) return null;"
        " const a = l.getBoundingClientRect(), b = p.getBoundingClientRect();"
        " return {inside: a.left >= b.left - 1 && a.right <= b.right + 1 && a.top >= b.top - 1 && a.bottom <= b.bottom + 1}; }"
    )
    assert geo is not None and geo["inside"], f"Nyquist legend not inside the plot area: {geo}"

    # narrow: wraps without any control spilling out of the card (Library open at 1280)
    page.set_viewport_size({"width": 1280, "height": 720})
    page.wait_for_timeout(700)
    _wait_idle(page)
    cb = card.bounding_box()
    assert cb is not None
    for text in wanted:
        bb = card.locator(f"button:has-text('{text}')").first.bounding_box()
        assert bb is not None and bb["x"] >= cb["x"] - 1 and bb["x"] + bb["width"] <= cb["x"] + cb["width"] + 1, (text, bb, cb)
    card.screenshot(path=str(ARTIFACTS / "eis_controls_1280.png"))


def test_visual_drt_lambda_manual_sensitivity_and_criterion(page: Page, drt_server: str) -> None:
    """Manual lambda field, grey sensitivity legend, shown-only legend, mode bar vs f_c title, criterion plot."""
    page.set_viewport_size({"width": 1700, "height": 1500})
    _open_experiment(page, drt_server)
    drt = page.locator(".kabal-drt-card").first

    # C: manual lambda needs a visible numeric field (scientific notation accepted)
    drt.locator("select:has(option:has-text('Manual'))").first.select_option("Manual")
    page.wait_for_timeout(300)
    lam_input = drt.locator("input[placeholder='3e-5']").first
    expect(lam_input).to_be_visible()
    lam_input.fill("3e-5")
    lam_input.press("Enter")
    drt.locator("button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-drt-card .js-plotly-plot", timeout=20000)
    _wait_idle(page)
    _see(drt, "λ = 3e-05 (Manual)")
    drt.locator("select:has(option:has-text('Manual'))").first.select_option("GCV")
    page.wait_for_timeout(300)
    drt.locator("button:has-text('Compute DRT')").first.click()
    _wait_idle(page)
    expect(lam_input).to_be_hidden()

    # B + D: grey one-entry-each sensitivity curves; legend lists exactly the shown spectra (+ the 2 grey entries)
    plot = drt.locator(".js-plotly-plot").first
    legend_texts = plot.evaluate("gd => Array.from(gd.querySelectorAll('.legend .legendtext')).map(e => e.textContent)")
    # several spectra shown: no sensitivity curves at all (they clutter the plot and blow up the y range)
    assert not any("smoothing" in t for t in legend_texts), legend_texts
    assert len(legend_texts) == 2, f"expected the 2 shown spectra only, got {legend_texts}"
    n_grey_all = plot.evaluate("gd => gd.data.filter(t => t.line && t.line.color === '#6b7280').length")
    assert n_grey_all == 0
    drt.locator("button:has-text('One')").first.click()
    drt.locator("button:has-text('Compute DRT')").first.click()
    _wait_idle(page)
    legend_one = plot.evaluate("gd => Array.from(gd.querySelectorAll('.legend .legendtext')).map(e => e.textContent)")
    assert "λ/10 (less smoothing)" in legend_one and "λ×10 (more smoothing)" in legend_one, legend_one
    assert len(legend_one) == 1 + 2, f"legend must list only the shown spectrum (+2 grey entries): {legend_one}"
    greys = plot.evaluate("gd => Array.from(new Set(gd.data.filter(t => t.name && t.name.includes('smoothing')).map(t => t.line.color)))")
    assert greys == ["#6b7280"], greys
    n_main = plot.evaluate("gd => gd.data.filter(t => t.mode === 'lines' && t.line.color !== '#6b7280').length")
    assert n_main == 1
    drt.locator("button:has-text('All')").first.click()
    drt.locator("button:has-text('Compute DRT')").first.click()
    _wait_idle(page)

    # I: the mode bar does not cover the f_c axis title
    plot.hover()
    page.wait_for_timeout(300)
    overlap = plot.evaluate(
        "gd => { const m = gd.querySelector('.modebar'); const t = gd.querySelector('.g-x2title'); if (!m || !t) return null;"
        " const a = m.getBoundingClientRect(), b = t.getBoundingClientRect();"
        " return {hit: !(a.right <= b.left || a.left >= b.right || a.bottom <= b.top || a.top >= b.bottom), mode: [a.left, a.top, a.right, a.bottom], title: [b.left, b.top, b.right, b.bottom]}; }"
    )
    assert overlap is not None and not overlap["hit"], f"mode bar covers the f_c title: {overlap}"

    # A: criterion plot in the expanded view: smooth GCV curve, the marker sits on the minimum of the plotted values
    drt.locator("button:has-text('Expand')").first.click()
    page.wait_for_selector(".kabal-expanded-side-panel .js-plotly-plot", timeout=10000)
    page.wait_for_timeout(500)
    side = page.locator(".kabal-expanded-side-panel").first
    crit = side.locator(".js-plotly-plot").first
    data = crit.evaluate("gd => ({ y: gd.data[0].y, x: gd.data[0].x, marker: gd.data.filter(t => t.name === 'λ in use').map(t => [t.x[0], t.y[0]]) })")
    import math

    ys = data["y"]
    assert len(ys) == 49
    steps = [abs(math.log10(ys[i + 1]) - math.log10(ys[i])) for i in range(len(ys) - 1)]
    assert max(steps) < 0.5, f"criterion curve zig-zags: largest step {max(steps):.2f} decades"
    k = ys.index(min(ys))
    assert data["marker"] and abs(data["marker"][0][0] / data["x"][k] - 1) < 1e-6, (data["marker"], data["x"][k])
    assert abs(data["marker"][0][1] / ys[k] - 1) < 1e-6
    crit.screenshot(path=str(ARTIFACTS / "drt_criterion.png"))
    page.keyboard.press("Escape")


def test_visual_drt_kk_controls_and_expanded_selector(page: Page, drt_server: str) -> None:
    """KK controls in the DRT card (shared state), view-residuals link, expanded selector and KK plot."""
    page.set_viewport_size({"width": 1700, "height": 1500})
    _open_experiment(page, drt_server)
    drt = page.locator(".kabal-drt-card").first
    eis = page.locator(".kabal-eis-card").first
    for needle in ("0.5 %", "5 %", "Custom", "Exclude KK-flagged points", "points used", "view residuals"):
        _see(drt, needle)
    drt.locator("button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-drt-card .js-plotly-plot", timeout=20000)
    _wait_idle(page)
    drt_plot = drt.locator(".js-plotly-plot").first
    before = drt_plot.evaluate("gd => gd.data.filter(t => t.mode === 'lines')[0].y.length")

    # excluding in the DRT card: the EIS card's own toggle follows and the DRT is recomputed with fewer points
    drt.locator("input[type='checkbox']").last.check()  # last checkbox of the card: Exclude KK-flagged points
    _wait_idle(page)
    page.wait_for_timeout(500)
    eis.locator("button:has-text('Options')").first.click()
    page.wait_for_timeout(300)
    assert eis.locator(".kabal-kk-options input[type='checkbox']").first.is_checked()
    _see(drt, "points used")
    txt = drt.locator("text=/\\d+ of \\d+ points used/").first.inner_text()
    used, total = (int(x) for x in txt.replace("points used", "").split(" of ")[:2])
    assert used < total, txt
    assert before == drt_plot.evaluate("gd => gd.data.filter(t => t.mode === 'lines')[0].y.length")  # same dense grid

    # view residuals -> the EIS card switches to the KK view
    drt.locator("button:has-text('view residuals')").first.click()
    _wait_idle(page)
    ytitle = eis.locator(".js-plotly-plot").first.evaluate("gd => gd._fullLayout.yaxis.title.text")
    assert ytitle == "Re residual (%)", ytitle

    # expanded view: selector All / One / Pick + KK residual plot next to the DRT plot
    drt.locator("button:has-text('Expand')").first.click()
    page.wait_for_selector(".kabal-expanded-side-panel .js-plotly-plot", timeout=10000)
    page.wait_for_timeout(600)
    side = page.locator(".kabal-expanded-side-panel").first
    box = side.locator(".kabal-drt-exp-box").first
    for needle in ("DRT spectra", "All", "One", "Pick..."):
        _see(box, needle)
    area = page.locator(".kabal-expanded-plot-area").first
    plots = area.evaluate("a => {" + _DEEP.replace("document", "document") + " return deep(a.shadowRoot || a, '.js-plotly-plot').map(g => { const r = g.getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height, yt: g._fullLayout.yaxis.title ? g._fullLayout.yaxis.title.text : null}; }); }")
    visible = [p for p in plots if p["w"] > 50]
    assert len(visible) == 2, plots
    drt_box, kk_box = sorted(visible, key=lambda p: p["x"])
    assert drt_box["yt"] == "γ (Ω)" and kk_box["yt"] == "Re residual (%)", (drt_box, kk_box)
    assert kk_box["x"] >= drt_box["x"] + drt_box["w"] - 1, f"KK plot is not next to the DRT plot: {drt_box} {kk_box}"
    assert abs(kk_box["y"] - drt_box["y"]) <= 40 or abs((kk_box["y"] + kk_box["h"]) - (drt_box["y"] + drt_box["h"])) <= 40
    box.locator("button:has-text('One')").first.click()
    page.wait_for_timeout(1500)
    _wait_idle(page)
    n_main = page.locator(".kabal-expanded-plot-area .js-plotly-plot").first.evaluate(
        "gd => gd.data.filter(t => t.mode === 'lines' && t.line.color !== '#6b7280').length"
    )
    assert n_main == 1, "selecting One in the expanded view must show one spectrum"
    page.screenshot(path=str(ARTIFACTS / "drt_expanded_kk.png"))
    page.keyboard.press("Escape")
