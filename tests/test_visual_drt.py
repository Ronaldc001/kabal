"""Phase 9b.1 / 9c visual tests (Playwright): normal EIS card, EIS workspace tabs, KK, DRT, shared state, Compare overlays.

Every claim is read from the DOM / the Plotly figure of the running app; screenshots are saved to
``test-artifacts/`` (eis_card_normal_*.png, eis_ws_<tab>[_1280].png, kk_view.png, kk_options.png, drt_expanded.png,
drt_compare.png, drt_compare_one_plot.png, ...).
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
from tests import visual_wait
from tests.test_eis_ui import _create_mock_eis_experiment
from tests.visual_wait import interrupt_limit as _interrupt_limit

pytestmark = [pytest.mark.visual]
#: these tests are about other features and use controls that are folded by default: open every side-panel card (see conftest)
CARDS_OPEN = True

ARTIFACTS = Path("test-artifacts")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout(request: pytest.FixtureRequest) -> Generator[None, None, None]:
    """Hard per-test limit of 60 s."""
    timer = threading.Timer(_interrupt_limit(request), lambda: _thread.interrupt_main())  # after pytest-timeout (2026-12-01)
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
    visual_wait.install(page)  # before the first navigation: counts Plotly draws for the shared wait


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
    """After an action: wait for the busy flag to start (briefly: not every call follows an action), end, and the plots to go quiet."""
    visual_wait.idle(page, start_timeout_ms=800, end_timeout_ms=60_000)


#: Plotly figure facts + clipping checks read from the DOM (axis titles and plot inside the wrapper).
_FIG_JS = """(gd) => {
    const wrapCls = ['kabal-eis-wrapper', 'kabal-dashboard-plot-wrapper', 'kabal-one-plot-wrapper', 'kabal-expanded-plot-wrapper', 'kabal-eis-ws-wrapper'];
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


SIDE = ".kabal-eis-ws-side"
WS_WRAP = ".kabal-eis-ws-wrapper"
TAB_NAMES = ("Nyquist", "Bode", "KK", "DRT")


def _open_ws(page: Page, how: str = "expand") -> None:
    """Open the EIS workspace from the normal card: Expand, or the KK / DRT status button."""
    sel = {
        "expand": ".kabal-eis-card button:has-text('Analyze')",
        "kk": ".kabal-eis-status-kk button, .kabal-eis-card button:has-text('KK:')",
        "drt": ".kabal-eis-status-drt button, .kabal-eis-card button:has-text('DRT:')",
    }[how]
    page.locator(sel).first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", timeout=10000)
    page.wait_for_selector(SIDE, timeout=10000)
    _wait_idle(page)


def _tab(page: Page, name: str) -> None:
    page.locator(f".kabal-eis-ws-tabs button:has-text('{name}')").first.click()
    _wait_idle(page)
    page.wait_for_timeout(200)


def _active_tab(page: Page) -> str:
    """Name of the active tab button (read from the DOM)."""
    return str(
        page.locator(".kabal-eis-ws-tabs").first.evaluate(
            """el => { const root = el.shadowRoot || el; const btns = Array.from(root.querySelectorAll('button'));
                const act = btns.find(b => b.classList.contains('bk-active') || b.getAttribute('aria-pressed') === 'true');
                return act ? act.textContent.trim() : null; }"""
        )
    )


def _ws_plot(page: Page) -> Any:
    return page.locator(f"{WS_WRAP} .js-plotly-plot:visible").first


def _close_with_escape(page: Page) -> None:
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    expect(page.locator(".kabal-fullscreen-overlay")).to_have_count(0)


def _compute_drt(page: Page) -> None:
    page.locator(f"{SIDE} button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(f"{WS_WRAP} .js-plotly-plot:visible", timeout=20000)
    _wait_idle(page)
    page.wait_for_timeout(300)


def _inside(inner: dict[str, float], outer: dict[str, float], what: str) -> None:
    assert inner["x"] >= outer["x"] - 1 and inner["x"] + inner["width"] <= outer["x"] + outer["width"] + 1, (
        f"{what} spills out of the side panel horizontally: {inner} vs {outer}"
    )


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)])
def test_visual_normal_card_shows_only_nyquist_and_status_line(
    page: Page, drt_server: str, size: tuple[int, int]
) -> None:
    """Normal EIS card: Nyquist only, minimal controls on one row, one status line; no DRT card in the grid."""
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _open_experiment(page, drt_server)
    card = page.locator(".kabal-eis-card").first
    expect(card).to_be_visible()
    assert page.locator(".kabal-drt-card").count() == 0, "the separate DRT card must be gone from the Experiment grid"
    assert card.locator(".js-plotly-plot").count() == 1, "the normal card shows a single plot (Nyquist)"
    # Nyquist only: 1:1 anchored axes and no plot-type buttons / options / DRT controls
    assert card.locator(".js-plotly-plot").first.evaluate("gd => gd.layout.yaxis.scaleanchor") == "x"
    for absent in ("Bode", "Options", "Compute DRT", "Lin-KK options", "Equal axes", "Save defaults"):
        assert card.locator(f"button:has-text('{absent}')").count() == 0, (
            f"unexpected control {absent!r} in the normal card"
        )
        _not_see(card, absent, exact=False)

    # Phase 9b.3: the card has no spectrum selector of its own. Round 2 (uniform cards): Analyze is in the header, what the card shows (it follows
    # Cycles / Direction) and the KK / DRT status are the footer line under the plot
    for gone in ("All", "One", "Pick..."):
        assert card.locator(f"button:has-text('{gone}')").count() == 0, (
            f"the card must not have its own {gone!r} selector"
        )
    sel_label = card.locator(".kabal-eis-card-selection").first
    expect(sel_label).to_be_visible()
    sel_text = str(
        sel_label.evaluate(
            "e => Array.from((e.shadowRoot || e).children).filter(c => !['STYLE', 'LINK'].includes(c.tagName)).map(c => c.textContent || '').join('').trim()"
        )
    )
    assert "spectra" in sel_text and "all cycles" in sel_text, sel_text
    wanted = ["Analyze"]
    boxes = {text: card.locator(f"button:has-text('{text}')").first.bounding_box() for text in wanted}
    boxes["status"] = sel_label.bounding_box()
    assert all(b is not None for b in boxes.values()), boxes
    plot = card.locator(".js-plotly-plot").first.bounding_box()
    assert plot is not None
    assert boxes["Analyze"]["y"] + boxes["Analyze"]["height"] <= plot["y"] + 1, f"Analyze is not in the header at {size}: {boxes}"
    assert boxes["status"]["y"] >= plot["y"] + plot["height"] - 1, f"the status line is not under the plot at {size}: {boxes} {plot}"
    cb = card.bounding_box()
    assert cb is not None
    for text, bb in boxes.items():
        _inside(bb, cb, f"control {text!r} at {size}")
    for btn in card.locator(".kabal-plot-card-header button").all():
        bb = btn.bounding_box()
        assert bb is not None
        _inside(bb, cb, f"header button {btn.inner_text()!r} at {size}")

    # the status line, on one line below the controls
    kk = card.locator("button:has-text('KK:')").first
    drt = card.locator("button:has-text('DRT:')").first
    kk_txt, drt_txt = kk.inner_text().strip(), drt.inner_text().strip()
    import re

    assert re.fullmatch(r"KK: \d+ of \d+ pass \(1 %\)", kk_txt), kk_txt
    assert drt_txt == "DRT: not computed", drt_txt
    kb, db = kk.bounding_box(), drt.bounding_box()
    assert kb and db and abs(kb["y"] - db["y"]) <= 6, f"status is not one line: {kb} {db}"
    assert kb["y"] > boxes["status"]["y"] + boxes["status"]["height"] - 2, "status line must sit below the controls"

    # Nyquist legend is inside the plot area, not above it
    geo = card.locator(".js-plotly-plot").first.evaluate(
        "gd => { const l = gd.querySelector('.legend'); const p = gd.querySelector('.nsewdrag'); if (!l || !p) return null;"
        " const a = l.getBoundingClientRect(), b = p.getBoundingClientRect();"
        " return {inside: a.left >= b.left - 1 && a.right <= b.right + 1 && a.top >= b.top - 1 && a.bottom <= b.bottom + 1}; }"
    )
    assert geo is not None and geo["inside"], f"Nyquist legend not inside the plot area: {geo}"
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    card.screenshot(path=str(ARTIFACTS / f"eis_card_normal_{size[0]}.png"))


def test_visual_status_links_open_the_right_tab_esc_closes_and_last_tab_is_remembered(
    page: Page, drt_server: str
) -> None:
    """Clicking KK / DRT in the status line opens the workspace on that tab; Esc closes; Expand reopens the last tab."""
    page.set_viewport_size({"width": 1903, "height": 960})
    _open_experiment(page, drt_server)

    _open_ws(page, "kk")
    assert _active_tab(page) == "KK", _active_tab(page)
    assert _ws_plot(page).evaluate("gd => gd._fullLayout.yaxis.title.text") == "Re residual (%)"
    _close_with_escape(page)

    _open_ws(page, "drt")
    assert _active_tab(page) == "DRT", _active_tab(page)
    expect(page.locator(f"{SIDE} button:has-text('Compute DRT')").first).to_be_visible()
    _see(page.locator(f"{WS_WRAP}").first, "Compute DRT")  # the hint in the plot area
    _close_with_escape(page)

    # Expand reopens on the last tab used in this session
    _open_ws(page, "expand")
    assert _active_tab(page) == "DRT", "the last tab must be remembered during the session"
    _tab(page, "Bode")
    assert "yaxis2" in " ".join(_ws_plot(page).evaluate("gd => Object.keys(gd._fullLayout)"))
    _close_with_escape(page)
    _open_ws(page, "expand")
    assert _active_tab(page) == "Bode"
    # the close button also works
    page.locator(".kabal-expanded-close-btn button, button:has-text('Close')").first.click()
    page.wait_for_timeout(400)
    expect(page.locator(".kabal-fullscreen-overlay")).to_have_count(0)
    # the normal card is back and still Nyquist only
    assert page.locator(".kabal-eis-card .js-plotly-plot").first.evaluate("gd => gd.layout.yaxis.scaleanchor") == "x"


#: controls (visible text) that must be present and inside the side panel, per tab; the first group is shared by every tab
_SHARED_CONTROLS = [
    "Filter",
    "One",
    "Pick...",
    "Lin-KK threshold",
    "0.5 %",
    "1 %",
    "Custom",
    "Exclude KK-flagged points",
    "Area",
    "Real-size",
]
_TAB_CONTROLS = {
    "Nyquist": ["Nyquist options", "Equal axes", "Exclude Z", "Max Z", "Markers", "Save defaults"],
    "Bode": ["Bode options", "No extra options"],
    "KK": ["Lin-KK options", "Fit type", "Series C0", "Auto", "Series C0 decision", "phase ratio", "points pass"],
    "DRT": [
        "Compute DRT",
        "Method",
        "λ selection",
        "Sensitivity",
        "Peaks",
        "Lin-KK input",
        "points used",
        "view residuals",
        "DRT details",
    ],
}


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)])
def test_visual_workspace_tab_controls_inside_panel_plot_sizing_and_png_per_tab(
    page: Page, drt_server: str, size: tuple[int, int]
) -> None:
    """Each tab: its controls are present and inside the side panel; the plot is square = min(width, height), no scroll."""
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _open_experiment(page, drt_server)
    _open_ws(page, "expand")
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    suffix = "" if size[0] == 1903 else f"_{size[0]}"
    panel = page.locator(SIDE).first.bounding_box()
    assert panel is not None
    for tab in TAB_NAMES:
        _tab(page, tab)
        assert _active_tab(page) == tab
        side = page.locator(SIDE).first
        # only this tab's section is shown
        for other in TAB_NAMES:
            if other != tab:
                _not_see(
                    side,
                    f"{other} options"
                    if other in ("Nyquist", "Bode")
                    else {"KK": "Lin-KK options", "DRT": "DRT details"}[other],
                )
        for needle in _SHARED_CONTROLS + _TAB_CONTROLS[tab]:
            loc = side.get_by_text(needle, exact=False).first
            expect(loc).to_be_visible()
            box = loc.bounding_box()
            assert box is not None, f"{tab}: {needle!r} has no box"
            _inside(box, panel, f"{tab}: {needle!r}")
        # plot area: square, min(available width, available height), nothing scrolls
        m = page.evaluate(
            "() => {"
            + _DEEP
            + """
  const w = deep(document, '.kabal-eis-ws-wrapper')[0]; const r = w.getBoundingClientRect();
  const area = deep(document, '.kabal-eis-ws-area')[0];
  return { vw: window.innerWidth, vh: window.innerHeight, w: r.width, h: r.height, left: r.left, right: r.right, bottom: r.bottom,
           docW: document.documentElement.scrollWidth, docH: document.documentElement.scrollHeight,
           areaScrollH: area ? area.scrollHeight : null, areaClientH: area ? area.clientHeight : null,
           areaScrollW: area ? area.scrollWidth : null, areaClientW: area ? area.clientWidth : null };
}"""
        )
        side_len = min(m["vw"] - 360, m["vh"] - 92)
        assert abs(m["w"] - m["h"]) <= 3, f"{tab}: plot area not square at {size}: {m}"
        assert m["w"] <= side_len + 2 and m["w"] >= 0.95 * side_len, (
            f"{tab}: plot is not min(width, height)={side_len} at {size}: {m}"
        )
        assert m["right"] <= m["vw"] + 1 and m["bottom"] <= m["vh"] + 1, (
            f"{tab}: plot outside the viewport at {size}: {m}"
        )
        assert m["docW"] <= m["vw"] + 1 and m["docH"] <= m["vh"] + 1, f"{tab}: page scrolls at {size}: {m}"
        assert m["areaScrollH"] is None or m["areaScrollH"] <= m["areaClientH"] + 1, (
            f"{tab}: plot area scrolls vertically: {m}"
        )
        assert m["areaScrollW"] is None or m["areaScrollW"] <= m["areaClientW"] + 1, (
            f"{tab}: plot area scrolls horizontally: {m}"
        )
        page.screenshot(path=str(ARTIFACTS / f"eis_ws_{tab.lower()}{suffix}.png"))
        assert (ARTIFACTS / f"eis_ws_{tab.lower()}{suffix}.png").exists()
    _close_with_escape(page)


def test_visual_kk_tab_residuals_summary_options_and_exclusion(page: Page, drt_server: str) -> None:
    """KK tab: residual axes, +-threshold lines, summary, hollow flagged points, options inside the panel, exclusion."""
    _big_viewport(page)
    _open_experiment(page, drt_server)
    _open_ws(page, "kk")
    plot = _ws_plot(page)
    expect(plot).to_be_visible()
    side = page.locator(SIDE).first

    info = plot.evaluate(_FIG_JS)
    assert info["ytitle"] == "Re residual (%)" and info["y2title"] == "Im residual (%)"
    assert info["shapes"] >= 4, info  # +-threshold on both subplots (+ zero lines)
    assert info["gd"], "KK plot not inside its wrapper"
    assert all(t["inside"] for t in info["titles"]), f"axis titles clipped: {info['titles']}"
    assert info["outside"] == 0, f"{info['outside']} residual points outside the axis ranges"
    assert info["legendInside"], info
    symbols = plot.evaluate("gd => Array.from(gd.data[0].marker.symbol || [])")
    assert "circle-open" in symbols, "KK-flagged points are not hollow"

    _see(side, "points pass in total")
    _see(side, "of 51 points pass")

    # options: threshold choices, exclusion toggle, fit type, series C0 with the Auto evidence, all inside the panel
    pb = side.bounding_box()
    assert pb is not None
    for needle in (
        "0.5 %",
        "1 %",
        "2 %",
        "5 %",
        "Custom",
        "Exclude KK-flagged points",
        "Fit type",
        "Auto",
        "Series C0 decision",
        "phase ratio",
    ):
        _see(side, needle)
        bb = side.get_by_text(needle, exact=False).first.bounding_box()
        assert bb is not None
        _inside(bb, pb, needle)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "kk_view.png"))
    side.screenshot(path=str(ARTIFACTS / "kk_options.png"))

    # Exclude flagged points (2026-12-02): the points stay in the Nyquist tab, the excluded ones drawn hollow, and the count
    # next to the checkbox ("Excluded N of M points") matches the hollow markers
    _tab(page, "Nyquist")
    n_before = _ws_plot(page).evaluate("gd => gd.data[0].x.length")
    page.locator(".kabal-kk-shared input[type='checkbox']").first.check()
    _wait_idle(page)
    page.locator(".kabal-kk-exclude-mode button:has-text('Any point')").first.click()
    _wait_idle(page)
    page.wait_for_timeout(500)
    n_after = _ws_plot(page).evaluate("gd => gd.data[0].x.length")
    assert n_after == n_before, f"exclusion removed points ({n_before} -> {n_after})"
    n_hollow = _ws_plot(page).evaluate(
        "gd => { const s = gd.data[0].marker.symbol; return Array.isArray(s) ? s.filter(v => v === 'circle-open').length : 0; }"
    )
    count = page.locator(".kabal-kk-excluded-count").first.inner_text()
    assert f"Excluded {n_hollow} of {n_after} points" in count or f"excluded {n_hollow} of {n_after}" in count, (count, n_hollow)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    side.screenshot(path=str(ARTIFACTS / "kk_exclusion_rule.png"))
    _close_with_escape(page)


def test_visual_drt_tab_peaks_top_axis_and_criterion(page: Page, drt_server: str) -> None:
    """DRT tab: one-click compute, peaks, f_c top axis, no clipping, criterion curve and parameters in the panel."""
    import math

    _big_viewport(page)
    _open_experiment(page, drt_server)
    _open_ws(page, "drt")
    side = page.locator(SIDE).first
    expect(side.locator("button:has-text('Compute DRT')").first).to_be_visible()
    _see(side, "Not computed")

    _compute_drt(page)
    plot = _ws_plot(page)
    expect(plot).to_be_visible()
    assert (
        page.locator(".kabal-eis-status-drt button, .kabal-eis-card button:has-text('DRT:')").first.inner_text()
        == "DRT: computed (cached)"
    )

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
    assert info["fill"] >= 0.9, f"DRT plot fills only {info['fill']:.2f} of its wrapper"

    peaks = plot.evaluate(
        """gd => gd.data.filter(t => (t.mode || '').includes('markers') && t.hovertemplate && t.hovertemplate.includes('R ='))
                       .map(t => t.hovertemplate)"""
    )
    assert peaks, "no peak markers"
    assert all("τ =" in h and "f<sub>c</sub>" in h and "R =" in h for h in peaks)
    _see(side, "median of 2 optima")

    # side panel: criterion curve with the lambda in use + every parameter; no cycling controls
    pb = side.bounding_box()
    assert pb is not None
    drt_sec = page.locator(".kabal-eis-ws-drt").first  # the other tabs' sections are hidden but in the DOM
    for needle in ("DRT details", "λ in use", "R∞", "L0", "Series C0", "Engine", "τ (s)"):  # "τ (s)": peak table
        _see(drt_sec, needle)
    for hidden in ("Cycles", "Direction", "Units", "EIS Options"):
        _not_see(side, hidden)
    crit = side.locator(".js-plotly-plot").first
    crit_title = crit.evaluate("gd => gd.layout.title && gd.layout.title.text")
    assert not crit_title, crit_title  # 2026-11-21: no plot titles; the λ in use is the legend entry and the side panel's row
    assert "λ in use" in crit.evaluate("gd => gd.data.map(t => t.name)")
    cbox = crit.bounding_box()
    assert cbox is not None
    _inside(cbox, pb, "criterion plot")
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "drt_expanded.png"))
    plot.screenshot(path=str(ARTIFACTS / "drt_card.png"))
    _close_with_escape(page)
    assert (
        page.locator(".kabal-eis-status-drt button, .kabal-eis-card button:has-text('DRT:')").first.inner_text()
        == "DRT: computed (cached)"
    )


def test_visual_compare_drt_overlay(page: Page, drt_server: str) -> None:
    """Compare DRT plot: overlay of two experiments, one lambda, colours per experiment."""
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
    visual_wait.compare_plot(page, "DRT")
    _wait_idle(page)

    card = page.locator(".kabal-one-drt-card").first
    expect(card).to_be_visible(timeout=10000)
    card.locator("button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-compare-main-container .js-plotly-plot", timeout=20000)
    _wait_idle(page)
    plot = page.locator(".kabal-one-plot .js-plotly-plot").first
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
    page.locator(".kabal-one-plot-card").first.screenshot(path=str(ARTIFACTS / "drt_compare.png"))


_DEEP = """
const deep = (root, sel) => { const res = []; const walk = (r) => { for (const el of r.querySelectorAll(sel)) res.push(el);
    for (const el of r.querySelectorAll('*')) { if (el.shadowRoot) walk(el.shadowRoot); } }; walk(root); return res; };
const within = (el, sel) => deep(el.shadowRoot || el, sel);
"""


def _open_compare_with_all_experiments(page: Page, url: str) -> None:
    page.goto(url, wait_until="domcontentloaded", timeout=10000)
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


def test_visual_compare_one_plot_offers_nyquist_bode_and_drt(page: Page, drt_server: str) -> None:
    """Compare plot types: Nyquist, Bode and DRT overlays (same spectra, one lambda)."""
    _big_viewport(page)
    _open_compare_with_all_experiments(page, drt_server)
    _wait_idle(page)
    region = page.locator(".kabal-compare-main-container").first
    visual_wait.open_plot_card(page)  # the plot card starts folded
    plots = [t.strip() for t in page.locator(".kabal-compare-plot-buttons button").all_inner_texts()]
    assert {"Nyquist", "Bode", "DRT"} <= set(plots), plots
    assert region.locator("button:has-text('KK')").count() == 0, "KK stays per experiment (Experiment workspace only)"

    visual_wait.compare_plot(page, "Nyquist")
    _wait_idle(page)
    nyq_names = region.locator(".js-plotly-plot").first.evaluate(
        "gd => gd.data.filter(t => t.mode === 'lines+markers').map(t => t.name)"
    )
    visual_wait.compare_plot(page, "Bode")
    _wait_idle(page)
    bode = region.locator(".js-plotly-plot").first
    assert bode.evaluate("gd => !!gd._fullLayout.yaxis2"), "Bode must have |Z| and phase panels"
    bode_names = set(bode.evaluate("gd => gd.data.map(t => t.name).filter(Boolean)"))
    assert nyq_names and set(nyq_names) <= bode_names, (
        f"Bode does not show the Nyquist spectra: {nyq_names} vs {bode_names}"
    )

    visual_wait.compare_plot(page, "DRT")
    _wait_idle(page)
    card = page.locator(".kabal-one-drt-card").first
    expect(card).to_be_visible()
    expect(card.locator("button:has-text('Compute DRT')").first).to_be_visible()
    card.locator("button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-compare-main-container .js-plotly-plot", timeout=20000)
    _wait_idle(page)
    page.wait_for_timeout(500)
    plot = region.locator(".js-plotly-plot").first
    n_curves = plot.evaluate("gd => gd.data.filter(t => t.mode === 'lines').length")
    colors = plot.evaluate("gd => Array.from(new Set(gd.data.filter(t => t.mode === 'lines').map(t => t.line.color)))")
    assert n_curves == len(nyq_names), (
        f"DRT overlay must use the same spectra as Nyquist: {n_curves} vs {len(nyq_names)}"
    )
    assert len(colors) == 2, f"expected one colour per experiment, got {colors}"
    _see(card, f"median of {n_curves} optima")  # one lambda for every overlaid spectrum
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "drt_compare_one_plot.png"))


_ZOOM_JS = """gd => { const xa = gd._fullLayout.xaxis, ya = gd._fullLayout.yaxis;
    return { xmax: xa.range[1], xmin: xa.range[0], eq: !!ya.scaleanchor,
             ratio: (xa._length / Math.abs(xa.range[1] - xa.range[0])) / (ya._length / Math.abs(ya.range[1] - ya.range[0])) }; }"""


def _wait_zoom(page: Page, plot: Any, max_z: float, what: str) -> dict[str, Any]:
    """Wait until the rendered x range ends at Max Z' (+-1 %) with 1:1 pixel aspect; return the final facts."""
    waited, info = 0, {}
    while waited <= 15000:
        info = plot.evaluate(_ZOOM_JS)
        if abs(info["xmax"] / max_z - 1.0) <= 0.01 and abs(info["ratio"] - 1.0) <= 0.01:
            return info
        page.wait_for_timeout(150)
        waited += 150
    raise AssertionError(f"{what}: Max Z' = {max_z} not rendered at 1:1 after 15 s: {info}")


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)])
def test_visual_max_z_zoom_with_equal_axes_in_card_and_workspace(
    page: Page, drt_server: str, size: tuple[int, int]
) -> None:
    """Max Z' zooms for real with Equal axes ON: x ends at Max Z' (+-1 %), 1:1 pixel aspect, also after a resize."""
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _open_experiment(page, drt_server)
    card_plot = page.locator(".kabal-eis-card .js-plotly-plot").first
    # before any zoom: 1:1 for the measured plot area (the probe corrects the first estimate)
    waited = 0
    while waited <= 15000 and abs(card_plot.evaluate(_ZOOM_JS)["ratio"] - 1.0) > 0.01:
        page.wait_for_timeout(150)
        waited += 150
    assert abs(card_plot.evaluate(_ZOOM_JS)["ratio"] - 1.0) <= 0.01, card_plot.evaluate(_ZOOM_JS)

    _open_ws(page, "expand")
    max_z = page.locator(f"{SIDE} input[placeholder*='Auto']").first
    max_z.fill("40")
    max_z.press("Enter")
    _wait_idle(page)
    info = _wait_zoom(page, _ws_plot(page), 40.0, "workspace")
    assert info["eq"] and info["xmin"] <= 0.0 + 1e-9, info
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"eis_ws_maxz_{size[0]}.png"))

    # real-size switch changes the plot size: ranges are recomputed for it
    page.locator(".kabal-real-size-toggle input[type='checkbox']").first.check()
    _wait_zoom(page, _ws_plot(page), 40.0, "workspace, real size")
    page.locator(".kabal-real-size-toggle input[type='checkbox']").first.uncheck()
    _wait_zoom(page, _ws_plot(page), 40.0, "workspace, back to full size")
    _close_with_escape(page)

    # the normal card follows, for its own size, also after the Library collapses (a resize)
    _wait_zoom(page, card_plot, 40.0, "card")
    page.locator(".kabal-library-collapse-btn, button:has-text('◀')").first.click()
    page.wait_for_timeout(700)
    _wait_idle(page)
    _wait_zoom(page, card_plot, 40.0, "card, Library closed")
    page.screenshot(path=str(ARTIFACTS / f"eis_card_maxz_{size[0]}.png"))


def _card_layout(page: Page) -> dict[str, Any]:
    return page.evaluate(
        "() => {"
        + _DEEP
        + """
  const region = deep(document, '.kabal-plots-region')[0];
  const card = deep(document, '.kabal-eis-card')[0];
  const wrap = within(card, '.kabal-eis-wrapper')[0]; const gd = within(card, '.js-plotly-plot')[0];
  const cr = card.getBoundingClientRect(), wr = wrap.getBoundingClientRect(), rr = region.getBoundingClientRect();
  const grid = deep(document, '.kabal-exp-grid')[0]; const gr = grid.getBoundingClientRect();
  return { vw: window.innerWidth, cardW: cr.width, cardLeft: cr.left, gridW: gr.width, gridLeft: gr.left, w: wr.width, h: wr.height, regionClientH: region.clientHeight,
           docScrollW: document.documentElement.scrollWidth, regionScrollW: region.scrollWidth, regionClientW: region.clientWidth,
           gdW: gd && gd._fullLayout ? gd._fullLayout.width : null, gdH: gd && gd._fullLayout ? gd._fullLayout.height : null,
           ohmPerPxX: gd && gd._fullLayout ? Math.abs(gd._fullLayout.xaxis.range[1] - gd._fullLayout.xaxis.range[0]) / gd._fullLayout.xaxis._length : null,
           ohmPerPxY: gd && gd._fullLayout ? Math.abs(gd._fullLayout.yaxis.range[1] - gd._fullLayout.yaxis.range[0]) / gd._fullLayout.yaxis._length : null,
           regionRight: rr.right, cardRight: cr.right };
}"""
    )


def _check_card_layout(page: Page, tag: str, size: tuple[int, int]) -> None:
    m = _card_layout(page)
    where = f"{tag} at {size}: {m}"
    assert m["docScrollW"] <= m["vw"] + 1, f"page scrolls horizontally, {where}"
    assert m["regionScrollW"] <= m["regionClientW"] + 1, f"plots region scrolls horizontally, {where}"
    # the EIS card is half of its row (the right half stays empty, reserved for the CV card): no stretching
    assert abs(m["cardW"] - (m["gridW"] - 14) / 2) <= 2, f"EIS card is not half of its row, {where}"
    assert abs(m["cardLeft"] - m["gridLeft"]) <= 1, f"EIS card is not at the left of its row, {where}"
    inner = m["cardW"] - 24
    # round 2: every analysis card has the same height and the plot fills it, so the plot area is a rectangle; what Nyquist needs is ONE scale on
    # both axes (the same ohms per pixel on Z' and -Z''), which the axis ranges give inside any box
    assert m["ohmPerPxX"] and m["ohmPerPxY"], f"no axis ranges, {where}"
    assert abs(m["ohmPerPxX"] / m["ohmPerPxY"] - 1) <= 0.03, f"Nyquist axes not on one scale, {where}"
    assert m["w"] <= inner + 1, f"Nyquist plot wider than its card, {where}"
    assert m["w"] >= 0.8 * inner and m["h"] >= 200, f"Nyquist plot far smaller than the card, {where}"
    if m["gdW"] is not None:
        assert abs(m["gdW"] - m["w"]) <= 3 and abs(m["gdH"] - m["h"]) <= 3, (
            f"Plotly not resized to the wrapper, {where}"
        )


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)])
def test_visual_layout_no_horizontal_scroll_square_plot_follows_library(
    page: Page, drt_server: str, size: tuple[int, int]
) -> None:
    """No horizontal scroll with the Library open or closed; the Nyquist plot (one scale on both axes) follows the available space."""
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _open_experiment(page, drt_server)
    page.wait_for_timeout(500)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    _check_card_layout(page, "library open", size)
    page.screenshot(path=str(ARTIFACTS / f"layout_{size[0]}_library_open.png"))
    open_w = _card_layout(page)["w"]

    page.locator(".kabal-library-collapse-btn, button:has-text('◀')").first.click()
    page.wait_for_timeout(700)
    _wait_idle(page)
    _check_card_layout(page, "library closed", size)
    page.screenshot(path=str(ARTIFACTS / f"layout_{size[0]}_library_closed.png"))
    closed_w = _card_layout(page)["w"]
    assert closed_w >= open_w - 1, f"plot did not grow/stay when the Library closed: {open_w} -> {closed_w}"

    page.locator(".kabal-library-expand-btn, button:has-text('▶')").first.click()
    page.wait_for_timeout(700)
    _wait_idle(page)
    _check_card_layout(page, "library reopened", size)


def test_visual_drt_lambda_manual_sensitivity_and_criterion(page: Page, drt_server: str) -> None:
    """Manual lambda field, sensitivity only for one spectrum, shown-only legend, mode bar vs f_c title, criterion plot."""
    page.set_viewport_size({"width": 1700, "height": 1500})
    _open_experiment(page, drt_server)
    _open_ws(page, "drt")
    side = page.locator(SIDE).first

    # manual lambda needs a visible numeric field (scientific notation accepted)
    side.locator("select:has(option:has-text('Manual'))").first.select_option("Manual")
    page.wait_for_timeout(300)
    lam_input = side.locator("input[placeholder='3e-5']").first
    expect(lam_input).to_be_visible()
    lam_input.fill("3e-5")
    lam_input.press("Enter")
    _compute_drt(page)
    _see(side, "λ = 3e-05 (Manual)")
    side.locator("select:has(option:has-text('Manual'))").first.select_option("GCV")
    page.wait_for_timeout(300)
    _compute_drt(page)
    expect(lam_input).to_be_hidden()

    # legend lists exactly the shown spectra; no sensitivity curves with several spectra (the checkbox is disabled)
    plot = _ws_plot(page)
    legend_texts = plot.evaluate("gd => Array.from(gd.querySelectorAll('.legend .legendtext')).map(e => e.textContent)")
    assert not any("smoothing" in t for t in legend_texts), legend_texts
    assert len(legend_texts) == 2, f"expected the 2 shown spectra only, got {legend_texts}"
    assert plot.evaluate("gd => gd.data.filter(t => t.line && t.line.color === '#6b7280').length") == 0
    sens = page.locator(".kabal-sensitivity input[type='checkbox']").first
    expect(sens).to_be_disabled()  # sensitivity curves exist for one spectrum only
    # One spectrum (shared selection): sensitivity curves appear with the grey one-entry-each legend
    side.locator("button:has-text('One')").first.click()
    _wait_idle(page)
    page.wait_for_timeout(1500)
    _wait_idle(page)
    plot = _ws_plot(page)
    legend_one = plot.evaluate("gd => Array.from(gd.querySelectorAll('.legend .legendtext')).map(e => e.textContent)")
    assert "λ/10 (less smoothing)" in legend_one and "λ×10 (more smoothing)" in legend_one, legend_one
    assert len(legend_one) == 1 + 2, f"legend must list only the shown spectrum (+2 grey entries): {legend_one}"
    expect(sens).to_be_enabled()
    greys = plot.evaluate(
        "gd => Array.from(new Set(gd.data.filter(t => t.name && t.name.includes('smoothing')).map(t => t.line.color)))"
    )
    assert greys == ["#6b7280"], greys
    assert plot.evaluate("gd => gd.data.filter(t => t.mode === 'lines' && t.line.color !== '#6b7280').length") == 1
    side.locator("button:has-text('All')").first.click()
    _wait_idle(page)
    page.wait_for_timeout(1500)
    _wait_idle(page)

    # the mode bar does not cover the f_c axis title
    plot = _ws_plot(page)
    plot.hover()
    page.wait_for_timeout(300)
    overlap = plot.evaluate(
        "gd => { const m = gd.querySelector('.modebar'); const t = gd.querySelector('.g-x2title'); if (!m || !t) return null;"
        " const a = m.getBoundingClientRect(), b = t.getBoundingClientRect();"
        " return {hit: !(a.right <= b.left || a.left >= b.right || a.bottom <= b.top || a.top >= b.bottom), mode: [a.left, a.top, a.right, a.bottom], title: [b.left, b.top, b.right, b.bottom]}; }"
    )
    assert overlap is not None and not overlap["hit"], f"mode bar covers the f_c title: {overlap}"

    # criterion plot in the side panel: smooth GCV curve, the marker sits on the minimum of the plotted values
    import math

    crit = side.locator(".js-plotly-plot").first
    data = crit.evaluate(
        "gd => ({ y: gd.data[0].y, x: gd.data[0].x, marker: gd.data.filter(t => t.name === 'λ in use').map(t => [t.x[0], t.y[0]]) })"
    )
    ys = data["y"]
    assert len(ys) == 49
    steps = [abs(math.log10(ys[i + 1]) - math.log10(ys[i])) for i in range(len(ys) - 1)]
    assert max(steps) < 0.5, f"criterion curve zig-zags: largest step {max(steps):.2f} decades"
    k = ys.index(min(ys))
    assert data["marker"] and abs(data["marker"][0][0] / data["x"][k] - 1) < 1e-6, (data["marker"], data["x"][k])
    assert abs(data["marker"][0][1] / ys[k] - 1) < 1e-6
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    crit.screenshot(path=str(ARTIFACTS / "drt_criterion.png"))
    _close_with_escape(page)


def test_visual_shared_state_kk_threshold_updates_the_drt_tab(page: Page, drt_server: str) -> None:
    """One source of truth: the KK threshold set in the KK tab updates 'N of M points used' in the DRT tab and the status line."""
    import re

    page.set_viewport_size({"width": 1700, "height": 1500})
    _open_experiment(page, drt_server)
    status_kk = page.locator(".kabal-eis-status-kk button, .kabal-eis-card button:has-text('KK:')").first
    assert re.fullmatch(r"KK: \d+ of \d+ pass \(1 %\)", status_kk.inner_text().strip())
    _open_ws(page, "kk")
    side = page.locator(SIDE).first

    # DRT tab at the default threshold
    _tab(page, "DRT")
    _compute_drt(page)
    txt_1 = _deep_text(side)
    assert re.search(r"\d+ of \d+ points used", txt_1) and "threshold 1 %" in txt_1, txt_1

    # change the threshold in the KK tab ...
    _tab(page, "KK")
    side.get_by_role("button", name="5 %", exact=True).first.click()
    _wait_idle(page)
    page.wait_for_timeout(500)
    # ... the DRT tab sees it ("N of M points used", threshold 5 %) without any action there
    _tab(page, "DRT")
    page.wait_for_timeout(500)
    txt_5 = _deep_text(side)
    assert "threshold 5 %" in txt_5, txt_5
    m1 = re.search(r"(\d+) of (\d+) points used", txt_5)
    assert m1, txt_5
    # excluding the KK-flagged points (shared checkbox, "Any point") lowers the number of points used, here and in the DRT input
    page.locator(".kabal-kk-shared input[type='checkbox']").first.check()
    _wait_idle(page)
    page.locator(".kabal-kk-exclude-mode button:has-text('Any point')").first.click()
    _wait_idle(page)
    page.wait_for_timeout(1500)
    _wait_idle(page)
    txt_ex = _deep_text(side)
    m2 = re.search(r"(\d+) of (\d+) points used", txt_ex)
    assert m2 and int(m2.group(1)) < int(m2.group(2)), txt_ex
    assert int(m2.group(1)) <= int(m1.group(1))
    # the link points to the KK tab
    side.locator("button:has-text('view residuals')").first.click()
    _wait_idle(page)
    assert _active_tab(page) == "KK"
    # the normal card's status line shows the same threshold
    _close_with_escape(page)
    assert re.fullmatch(r"KK: \d+ of \d+ pass \(5 %\)", status_kk.inner_text().strip()), status_kk.inner_text()

    # One in the workspace -> the DRT follows (the card does not: it follows Cycles / Direction)
    _open_ws(page, "drt")
    side.locator("button:has-text('One')").first.click()
    _wait_idle(page)
    page.wait_for_timeout(1500)
    _wait_idle(page)
    n_main = _ws_plot(page).evaluate(
        "gd => gd.data.filter(t => t.mode === 'lines' && t.line.color !== '#6b7280').length"
    )
    assert n_main == 1, "selecting One in the workspace must show one spectrum in the DRT"
    _close_with_escape(page)
    # Phase 9b.3: the workspace selection is the workspace's own; the closed card follows Cycles / Direction (all here)
    card = page.locator(".kabal-eis-card").first
    assert (
        card.locator(".js-plotly-plot").first.evaluate("gd => gd.data.filter(t => t.mode === 'lines+markers').length")
        == 2
    )
    page.screenshot(path=str(ARTIFACTS / "drt_expanded_kk.png"))


def test_visual_drt_progress_on_the_overlay_and_cancel_button(
    page: Page, drt_server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compute DRT with a slowed engine: the busy overlay shows "n of N spectra" and a Cancel button that stops the run."""
    from kabal.storage import eis_analysis

    real = eis_analysis.engine.run_drt

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(1.5)
        return real(*args, **kwargs)

    monkeypatch.setattr(eis_analysis.engine, "run_drt", slow)
    _big_viewport(page)
    _open_experiment(page, drt_server)
    _open_ws(page, "drt")
    side = page.locator(SIDE).first
    side.locator("button:has-text('Compute DRT')").first.click()

    page.wait_for_selector("body.kabal-busy #kabal-busy-cancel", state="visible", timeout=10000)
    page.wait_for_function(
        "document.getElementById('kabal-busy-label').textContent.includes('1 of 2 spectra')", timeout=10000
    )
    label = page.evaluate("document.getElementById('kabal-busy-label').textContent")
    assert label.startswith("Computing DRT… "), label
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "drt_progress_cancel.png"))

    page.locator("#kabal-busy-cancel").click()
    page.wait_for_function(
        "document.getElementById('kabal-busy-label').textContent.includes('cancelling')", timeout=5000
    )
    page.wait_for_selector("body:not(.kabal-busy)", timeout=20000)
    _see(side, "Cancelled after")
    _see(side, "Finished spectra are kept")
    assert not page.locator("body.kabal-busy-cancellable").count(), (
        "the Cancel button must be hidden once the task ended"
    )
