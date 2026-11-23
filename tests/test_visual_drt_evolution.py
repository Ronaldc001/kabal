"""Phase 9b.2 visual tests (Playwright): Cascade, Heatmap and Peak tracking in the DRT tab, and in Compare One plot.

Facts are read from the DOM and the Plotly figure of the running app (synthetic experiments with known moving
peaks, ``tests/evolution_fixtures.py``). Screenshots go to ``test-artifacts/`` (drt_cascade[_1280].png,
drt_heatmap[_1280].png, drt_tracking[_1280].png, drt_compare_cascade.png, drt_compare_heatmap.png,
drt_compare_tracking.png).
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import panel as pn
import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, expect

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import app_style
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.evolution_fixtures import create_evolution_experiment
from tests.test_visual_drt import (  # noqa: F401  (fixtures are used by name)
    ARTIFACTS,
    SIDE,
    WS_WRAP,
    _close_with_escape,
    _compute_drt,
    _free_port,
    _inside,
    _open_compare_with_all_experiments,
    _open_experiment,
    _open_ws,
    _wait_idle,
    _ws_plot,
    configure_page_timeouts,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]
#: these tests are about other features and use controls that are folded by default: open every side-panel card (see conftest)
CARDS_OPEN = True

SIZES = [(1280, 720), (1903, 960)]


@pytest.fixture(autouse=True)
def fresh_view_looks() -> Generator[None, None, None]:
    """Every test starts from the default plot looks: the per-view looks (legend names, labels, ...) live for the process."""
    app_style.clear_view_looks()
    yield
    app_style.clear_view_looks()


def _serve_evo(tmp_path: Path, named: bool) -> Generator[str, None, None]:
    """App server with two synthetic cycling + PEIS experiments (7 spectra each); ``named`` stores track names first."""
    db_file = tmp_path / "evo_visual.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-EVO-A", "Cell EVO A", drift=0.08)
    create_evolution_experiment(catalog, "EXP-EVO-B", "Cell EVO B", drift=0.15, r_scale=1.3)
    if named:
        # the slow synthetic peak sits at tau ~ 0.035 s (A) and ~ 0.04 s (B): log10 ~ -1.4, inside the +-0.25 decade band
        catalog.set_drt_track_name("EXP-EVO-A", -1.4, "SE bulk")
        catalog.set_drt_track_name("EXP-EVO-B", -1.4, "se bulk ")
    db.set_meta("last_viewed_experiment_id", "EXP-EVO-A")
    db.close()
    port = _free_port()
    server = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port, show=False, threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )  # fmt: skip
    time.sleep(1.0)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        with contextlib.suppress(Exception):
            server.stop()
            if hasattr(server, "join"):
                server.join(timeout=3.0)


@pytest.fixture()
def evo_server(tmp_path: Path) -> Generator[str, None, None]:
    """Two synthetic experiments, no track names; fresh per test."""
    yield from _serve_evo(tmp_path, named=False)


@pytest.fixture()
def evo_server_named(tmp_path: Path) -> Generator[str, None, None]:
    """The same two experiments with the slow track already named in both (stored per experiment)."""
    yield from _serve_evo(tmp_path, named=True)


def _suffix(size: tuple[int, int]) -> str:
    return "" if size[0] >= 1900 else f"_{size[0]}"


def _wait_for(page: Page, probe: Callable[[], Any], what: str, timeout_ms: int = 15000) -> Any:
    """Poll ``probe`` until it returns something truthy (a figure / DOM state, never a fixed sleep)."""
    waited, last = 0, None
    while waited <= timeout_ms:
        try:
            last = probe()
        except PlaywrightError as exc:  # the plot may be re-created while polling
            last = f"error: {exc}"
        if last and not (isinstance(last, str) and last.startswith("error:")):
            return last
        page.wait_for_timeout(150)
        waited += 150
    raise AssertionError(f"{what}: not reached after {timeout_ms} ms (last: {last})")


def _go_drt(page: Page, url: str, size: tuple[int, int], name: str = "Cell EVO A") -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _open_experiment(page, url, name)
    _open_ws(page, "drt")
    _compute_drt(page)


def _select_view(page: Page, view: str) -> None:
    page.locator(f"{SIDE} .kabal-evo-controls select").first.select_option(view)
    _wait_idle(page)


def _fig(page: Page, js: str) -> Any:
    return _ws_plot(page).evaluate(js)


_ANN_JS = "gd => (gd.layout.annotations || []).map(a => ({ text: a.text, y: a.y }))"
_CTRL_INSIDE_JS = """(sel) => { const side = document.querySelector(sel); return !!side; }"""


def _controls_inside_side(page: Page, locators: list[str]) -> None:
    side_box = page.locator(SIDE).first.bounding_box()
    assert side_box is not None
    for loc in locators:
        box = page.locator(f"{SIDE} {loc}").first.bounding_box()
        assert box is not None, f"{loc} is not rendered"
        _inside(box, side_box, loc)


_OVERLAP_JS = """(sideSel) => {
    const deep = (root, sel) => { const res = []; const walk = (r) => { for (const el of r.querySelectorAll(sel)) res.push(el);
        for (const el of r.querySelectorAll('*')) { if (el.shadowRoot) walk(el.shadowRoot); } }; walk(root); return res; };
    const side = deep(document, sideSel)[0];
    const scope = side.shadowRoot || side;
    const bad = [];
    for (const sel of ['.kabal-drt-controls', '.kabal-evo-controls', '.kabal-track-list']) {
        const host = deep(scope, sel)[0];
        if (!host) { bad.push(sel + ': not found'); continue; }
        const kids = Array.from((host.shadowRoot || host).children).filter(c => !['STYLE', 'LINK'].includes(c.tagName) && getComputedStyle(c).display !== 'none');
        let prev = null;
        for (const c of kids) {
            const r = c.getBoundingClientRect();
            if (r.height === 0) continue;
            if (prev && r.top < prev.bottom - 1) bad.push(sel + ': ' + c.className.toString().slice(0, 40) + ' starts at ' + Math.round(r.top) + ' above the end ' + Math.round(prev.bottom) + ' of the previous widget');
            prev = r;
        }
    }
    return bad;
}"""


def _no_overlap_in_side_panel(page: Page) -> None:
    """Every widget of the DRT / evolution / track sections starts below the end of the previous one."""
    bad = page.evaluate(_OVERLAP_JS, SIDE)
    assert not bad, f"widgets drawn on top of each other in the side panel: {bad}"


def _no_page_scroll(page: Page) -> None:
    sizes = page.evaluate(
        "() => [document.documentElement.scrollWidth, window.innerWidth, document.documentElement.scrollHeight, window.innerHeight]"
    )
    assert sizes[0] <= sizes[1] + 1 and sizes[2] <= sizes[3] + 1, f"page scrolls: {sizes}"


def _plot_inside_wrapper(page: Page) -> None:
    wrap = page.locator(WS_WRAP).first.bounding_box()
    box = _ws_plot(page).bounding_box()
    assert wrap is not None and box is not None
    assert box["x"] >= wrap["x"] - 1.5 and box["y"] >= wrap["y"] - 1.5
    assert (
        box["x"] + box["width"] <= wrap["x"] + wrap["width"] + 1.5
        and box["y"] + box["height"] <= wrap["y"] + wrap["height"] + 1.5
    )
    assert box["width"] >= 0.9 * wrap["width"] and box["height"] >= 0.9 * wrap["height"], (box, wrap)


# ------------------------------------------------------------------------------------------------------- cascade


@pytest.mark.parametrize("size", SIZES)
def test_visual_cascade_view(page: Page, evo_server: str, size: tuple[int, int]) -> None:
    """Cascade: 7 curves labelled with the spectrum labels, earliest at the bottom, offset control inside the panel."""
    _go_drt(page, evo_server, size)
    _select_view(page, "Cascade")
    anns = _wait_for(
        page,
        lambda: (
            [
                a
                for a in _fig(page, _ANN_JS)
                if a["text"] and (a["text"].startswith("After") or a["text"].startswith("Before"))
            ]
            or None
        ),
        "cascade labels",
    )
    assert len(anns) == 7
    assert anns[0]["text"].split(" · ")[0] == "Before cycling"  # earliest at the bottom (y = 0)
    assert anns[0]["y"] == 0.0 and [a["y"] for a in anns] == sorted(a["y"] for a in anns)
    n_curves = _fig(page, "gd => gd.data.filter(t => t.mode === 'lines' && t.name).length")
    assert n_curves == 7
    info = _fig(
        page,
        "gd => ({ x2: !!gd._fullLayout.xaxis2, ytick: gd._fullLayout.yaxis.showticklabels, ytitle: gd._fullLayout.yaxis.title.text })",
    )
    assert info["x2"] and info["ytick"] is False and "offset" in info["ytitle"], info
    side = page.locator(SIDE).first
    expect(side.get_by_text("earliest at the bottom").first).to_be_visible()
    # the offset control: a value spreads the curves exactly by it
    off = page.locator(f"{SIDE} .kabal-offset input").first
    off.fill("4")
    off.press("Enter")
    _wait_for(
        page,
        lambda: (
            [a["y"] for a in _fig(page, _ANN_JS) if a["text"] and a["text"].startswith("After discharge 1")] == [4.0]
            or None
        ),
        "offset applied",
    )
    _controls_inside_side(page, [".kabal-evo-controls select", ".kabal-evo-controls input:visible"])
    _no_overlap_in_side_panel(page)
    _plot_inside_wrapper(page)
    _no_page_scroll(page)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"drt_cascade{_suffix(size)}.png"))
    # back to Overlay: the original plot returns
    _select_view(page, "Overlay")
    _wait_for(
        page,
        lambda: _fig(page, "gd => !!gd._fullLayout.xaxis2 && gd.data.some(t => t.mode === 'lines' && t.name)") or None,
        "overlay back",
    )


# ------------------------------------------------------------------------------------------------------- heatmap


@pytest.mark.parametrize("size", SIZES)
def test_visual_heatmap_view(page: Page, evo_server: str, size: tuple[int, int]) -> None:
    """Heatmap: discharge over charge, discrete columns, f_c axis, same-lambda lock with its explanation."""
    _go_drt(page, evo_server, size)
    _select_view(page, "Heatmap")
    hm = _wait_for(
        page,
        lambda: (
            _fig(
                page,
                "gd => gd.data.filter(t => t.type === 'heatmap').map(t => ({ x: t.x, ny: t.z.length, nx: t.z[0].length, zsmooth: t.zsmooth, xgap: t.xgap }))",
            )
            or None
        ),
        "heatmap panels",
    )
    assert len(hm) == 2 and all(h["nx"] == 4 and h["x"] == [0, 1, 2, 3] for h in hm), (
        hm
    )  # Before + 3 spectra per direction
    assert all(h["zsmooth"] in (False, None) or h["zsmooth"] == "" for h in hm), (
        "heatmap must not interpolate between columns"
    )
    titles = [a["text"] for a in _fig(page, _ANN_JS) if a["text"]]
    assert "discharge" in titles and "charge" in titles
    info = _fig(
        page,
        "gd => ({ y2: Object.keys(gd._fullLayout).filter(k => k.startsWith('yaxis')).length, xt: gd._fullLayout.xaxis.ticktext, ytitles: Object.keys(gd._fullLayout).filter(k => /^yaxis\\d*$/.test(k)).map(k => gd._fullLayout[k].title && gd._fullLayout[k].title.text) })",
    )
    assert info["xt"][0] == "Before" and info["xt"][1:] == ["1", "2", "3"], info
    assert any(t and "f<sub>c</sub>" in t for t in info["ytitles"]) and any(
        t and "log<sub>10</sub> τ" in t for t in info["ytitles"]
    ), info
    side = page.locator(SIDE).first
    expect(side.get_by_text("same λ").first).to_be_visible()  # the explanation
    expect(side.get_by_text("nothing is interpolated", exact=False).first).to_be_visible()
    expect(side.get_by_text("Column spacing is by order, not by value", exact=False).first).to_be_visible()
    chk = page.locator(f"{SIDE} .kabal-same-lambda input[type='checkbox']").first
    assert chk.is_checked() and chk.is_disabled()
    # true x spacing (any number of spectra): columns at their real x; the "by order" note disappears
    page.locator(f"{SIDE} .kabal-true-spacing input[type='checkbox']").first.check()
    js_x = (
        "gd => gd.data.filter(t => t.type === 'heatmap')[0].x.slice().sort((a,b)=>a-b).map(v => Math.round(v*100)/100)"
    )
    page.locator(f"{SIDE} .kabal-evo-controls select").nth(1).select_option("Time")
    _wait_for(page, lambda: _fig(page, js_x) == [0.01, 0.28, 0.84, 1.39] or None, "columns at their real time (h)")
    # identical E_dc values cannot be spread: the panel falls back to order and says so
    page.locator(f"{SIDE} .kabal-evo-controls select").nth(1).select_option("E_dc")
    _wait_for(page, lambda: _fig(page, js_x) == [0, 1, 2, 3] or None, "E_dc fallback to order")
    expect(side.get_by_text("drawn by order", exact=False).first).to_be_visible()
    page.locator(f"{SIDE} .kabal-evo-controls select").nth(1).select_option("Time")
    _wait_for(page, lambda: _fig(page, js_x) == [0.01, 0.28, 0.84, 1.39] or None, "back to real time")
    # the right axis is f_c, reversed with respect to tau (largest tau at the top = smallest f_c)
    rng = _fig(
        page,
        r"gd => { const l = gd._fullLayout; return { tau: l.yaxis.range, fc: Object.keys(l).filter(k => /^yaxis\d+$/.test(k) && l[k].overlaying).map(k => l[k].range) }; }",
    )
    assert rng["fc"] and all(r[0] > r[1] for r in rng["fc"]), rng
    expect(side.get_by_text("Column spacing is by order", exact=False)).to_have_count(0)
    _controls_inside_side(page, [".kabal-evo-controls select", ".kabal-true-spacing", ".kabal-same-lambda"])
    _no_overlap_in_side_panel(page)
    _plot_inside_wrapper(page)
    _no_page_scroll(page)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"drt_heatmap{_suffix(size)}.png"))
    # leaving the heatmap releases the lock
    _select_view(page, "Overlay")
    chk = page.locator(f"{SIDE} .kabal-same-lambda input[type='checkbox']").first
    assert chk.is_enabled()


# ------------------------------------------------------------------------------------------------------- tracking


def _track_inputs(page: Page) -> Any:
    return page.locator(f"{SIDE} .kabal-track-name input:visible")


@pytest.mark.parametrize("size", SIZES)
def test_visual_tracking_view(page: Page, evo_server: str, size: tuple[int, int]) -> None:
    """Peak tracking: tracks, faded ones kept visible, rename stored per experiment, exports."""
    _go_drt(page, evo_server, size)
    _select_view(page, "Peak tracking")
    inputs = _track_inputs(page)
    _wait_for(page, lambda: inputs.count() or None, "track name inputs")
    n_tracks = inputs.count()
    assert n_tracks >= 4
    names = _fig(
        page,
        "gd => gd.data.filter(t => (t.mode || '').includes('markers')).map(t => ({ n: t.name, o: t.opacity, leg: t.showlegend }))",
    )
    assert any(t["leg"] and t["n"] for t in names), "tracks must appear in the legend"
    # the tracks of the slow drifting peak are present in all three spectra of a direction
    series = _fig(
        page, "gd => gd.data.filter(t => (t.mode || '').includes('markers') && t.showlegend).map(t => t.x.length)"
    )
    assert 3 in series
    side = page.locator(SIDE).first
    expect(side.get_by_text("No physical meaning is attached to a track", exact=False).first).to_be_visible()
    chk = page.locator(f"{SIDE} .kabal-same-lambda input[type='checkbox']").first
    assert chk.is_checked() and chk.is_disabled()
    # rename the first track of the first list: shown in the legend, stored per experiment
    first = inputs.first
    first.fill("SE bulk")
    first.press("Enter")
    _wait_for(
        page,
        lambda: _fig(page, "gd => gd.data.some(t => t.name && t.name.startsWith('SE bulk'))") or None,
        "name in legend",
    )
    # direction-agnostic: the same name is also on a charge track (same legend key, so one entry)
    keys = _fig(page, "gd => gd.data.filter(t => t.showlegend && t.name).map(t => t.name)")
    assert sum(1 for k in keys if k.startswith("SE bulk")) == 1
    _controls_inside_side(page, [".kabal-evo-controls select", ".kabal-track-name input:visible"])
    _plot_inside_wrapper(page)
    _no_page_scroll(page)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"drt_tracking{_suffix(size)}.png"))
    # exports: combined csv with the header and the name; per-track zip
    _no_overlap_in_side_panel(page)
    with page.expect_download(timeout=15000) as dl:
        page.locator(f"{SIDE} button:has-text('Export tracks CSV')").first.click()
    text = Path(dl.value.path()).read_text(encoding="utf-8")
    assert text.startswith("# Kabal DRT peak tracks export") and ",SE bulk," in text and "# lambda_used:" in text
    assert "tracks.csv" in dl.value.suggested_filename
    page.locator(f"{SIDE} button:has-text('per track')").first.scroll_into_view_if_needed()
    page.screenshot(path=str(ARTIFACTS / f"drt_tracking_exports{_suffix(size)}.png"))
    with page.expect_download(timeout=15000) as dl2:
        page.locator(f"{SIDE} button:has-text('per track')").first.click()
    assert dl2.value.suggested_filename.endswith("_tracks_per_track.zip")
    # persistence: close and reopen the workspace, then a brand new session reads the name from the project file
    _close_with_escape(page)
    _open_ws(page, "drt")
    _wait_for(page, lambda: _track_inputs(page).first.input_value() == "SE bulk" or None, "name after reopening")
    if size[0] >= 1900:
        page.reload(wait_until="domcontentloaded")
        _open_experiment(page, evo_server, "Cell EVO A")
        _open_ws(page, "drt")
        _compute_drt(page)
        _select_view(page, "Peak tracking")
        _wait_for(
            page, lambda: _track_inputs(page).first.input_value() == "SE bulk" or None, "name after a new session"
        )
        # clearing the name removes it
        ti = _track_inputs(page).first
        ti.fill("")
        ti.press("Enter")
        _wait_for(
            page,
            lambda: _fig(page, "gd => !gd.data.some(t => t.name && t.name.startsWith('SE bulk'))") or None,
            "name cleared",
        )


def test_visual_tracking_before_cycling_as_cycle_zero(page: Page, evo_server: str) -> None:
    """The 'Include Before cycling as cycle 0' toggle adds the reference spectrum at x = 0 to both directions."""
    _go_drt(page, evo_server, (1903, 960))
    _select_view(page, "Peak tracking")
    _wait_for(page, lambda: _track_inputs(page).count() or None, "tracks")
    xs_before = _fig(
        page, "gd => Math.min(...gd.data.filter(t => (t.mode || '').includes('markers')).flatMap(t => t.x))"
    )
    assert xs_before == 1  # without the toggle the first spectrum is cycle 1
    page.locator(f"{SIDE} .kabal-before-cycle input[type='checkbox']").first.check()
    _wait_for(
        page,
        lambda: (
            _fig(
                page,
                "gd => Math.min(...gd.data.filter(t => (t.mode || '').includes('markers')).flatMap(t => t.x)) === 0",
            )
            or None
        ),
        "cycle 0 drawn",
    )


# ------------------------------------------------------------------------------------------------------- compare


def _compare_drt(page: Page, url: str) -> Any:
    page.set_viewport_size({"width": 1903, "height": 960})
    _open_compare_with_all_experiments(page, url)
    _wait_idle(page)
    visual_wait.compare_plot(page, "DRT")
    _wait_idle(page)
    card = page.locator(".kabal-one-drt-card").first
    expect(card).to_be_visible()
    card.locator("button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-compare-main-container .js-plotly-plot", timeout=20000)
    _wait_idle(page)
    page.wait_for_timeout(400)
    return card


def _cmp_view(page: Page, card: Any, view: str) -> None:
    card.locator(".kabal-evo-controls select").first.select_option(view)
    _wait_idle(page)


def _cmp_plot(page: Page) -> Any:
    return page.locator(".kabal-compare-main-container .js-plotly-plot").first


_FILL_JS = """() => {
    const deep = (root, sel) => { const res = []; const walk = (r) => { for (const el of r.querySelectorAll(sel)) res.push(el);
        for (const el of r.querySelectorAll('*')) { if (el.shadowRoot) walk(el.shadowRoot); } }; walk(root); return res; };
    const rect = (e) => { const r = e.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; };
    const plots = deep(document, '.js-plotly-plot').filter(g => g.getBoundingClientRect().width > 0);
    const wraps = deep(document, '.kabal-one-plot-wrapper').filter(g => g.getBoundingClientRect().width > 0);
    if (!plots.length || !wraps.length) return null;
    const gd = plots[0];
    const area = Array.from(gd.querySelectorAll('.nsewdrag')).map(rect).reduce((a, [w, h]) => a + w * h, 0);
    return { plot: rect(gd), wrap: rect(wraps[0]), plotArea: area, margins: gd._fullLayout._size };
}"""


def _cmp_plot_fills_card(page: Page, what: str) -> None:
    """The One-plot figure fills its wrapper and the axes (plot areas) take a real share of it.

    The second condition guards a Plotly effect seen with two panels: automatic margins grew the bottom margin to
    ~360 px and squeezed the plot areas to a few percent of the card.
    """
    last: dict[str, Any] = {}

    def probe() -> Any:
        nonlocal last
        last = page.evaluate(_FILL_JS) or {}
        if not last:
            return None
        (pw, ph), (ww, wh) = last["plot"], last["wrap"]
        return (ph >= 0.9 * wh and pw >= 0.9 * ww and last["plotArea"] >= 0.25 * ww * wh) or None

    try:
        _wait_for(page, probe, f"{what}: the plot fills its card", timeout_ms=8000)
    except AssertionError as exc:
        raise AssertionError(f"{exc}; facts: {last}") from exc


class _Marks:
    """Wall-clock marks of the steps of a long visual test; printed (pytest -s) so slow steps can be found."""

    def __init__(self) -> None:
        self.t0 = self.last = time.perf_counter()
        self.rows: list[tuple[str, float]] = []

    def mark(self, what: str) -> None:
        now = time.perf_counter()
        self.rows.append((what, now - self.last))
        self.last = now

    def report(self, title: str) -> None:
        total = time.perf_counter() - self.t0
        lines = [f"[timing] {title}: total {total:.1f} s"]
        lines += [f"[timing]   {w:<46s} {d:6.1f} s" for w, d in self.rows]
        print("\n" + "\n".join(lines))


def test_visual_compare_one_plot_cascade_heatmap_and_tracking(page: Page, evo_server_named: str) -> None:
    """Compare One plot DRT: cascade panels and heatmap grid per experiment; tracks matched by name across experiments."""
    marks = _Marks()
    try:
        _compare_evolution_steps(page, evo_server_named, marks)
    finally:
        marks.report("compare evolution test")


def _compare_evolution_steps(page: Page, evo_server: str, marks: _Marks) -> None:
    # the slow track is named in both experiments by the fixture; naming through the UI is covered by the tracking test
    card = _compare_drt(page, evo_server)
    marks.mark("Compare: open, One plot, DRT, Compute (14 spectra)")
    plot = _cmp_plot(page)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)

    _cmp_view(page, card, "Cascade")
    labels = _wait_for(
        page,
        lambda: (
            [
                t
                for t in plot.evaluate("gd => (gd.layout.annotations || []).map(a => a.text)")
                if t and ("After" in t or "Before" in t)
            ]
            or None
        ),
        "compare cascade",
    )
    assert len(labels) == 14
    _cmp_plot_fills_card(page, "cascade")
    titles = plot.evaluate(
        "gd => (gd.layout.annotations || []).map(a => a.text).filter(t => t === 'Cell EVO A' || t === 'Cell EVO B')"
    )
    assert titles == ["Cell EVO A", "Cell EVO B"]
    page.screenshot(path=str(ARTIFACTS / "drt_compare_cascade.png"))
    marks.mark("Compare: Cascade view + checks + PNG")

    _cmp_view(page, card, "Heatmap")
    n_hm = _wait_for(
        page,
        lambda: plot.evaluate("gd => gd.data.filter(t => t.type === 'heatmap').length") or None,
        "compare heatmaps",
    )
    assert n_hm == 4
    _cmp_plot_fills_card(page, "heatmap")
    zmax = plot.evaluate("gd => Array.from(new Set(gd.data.filter(t => t.type === 'heatmap').map(t => t.zmax)))")
    assert len(zmax) == 1, "shared colour scale across experiments"
    chk = card.locator(".kabal-same-lambda input[type='checkbox']").first
    assert chk.is_checked() and chk.is_disabled()
    page.screenshot(path=str(ARTIFACTS / "drt_compare_heatmap.png"))
    marks.mark("Compare: Heatmap view + checks + PNG")

    _cmp_view(page, card, "Peak tracking")
    series = _wait_for(
        page,
        lambda: (
            plot.evaluate(
                "gd => gd.data.filter(t => t.showlegend && t.name && t.name.startsWith('Cell')).map(t => t.name)"
            )
            or None
        ),
        "tracks matched by name",
    )
    _cmp_plot_fills_card(page, "tracking")
    assert set(series) == {
        "Cell EVO A · discharge",
        "Cell EVO A · charge",
        "Cell EVO B · discharge",
        "Cell EVO B · charge",
    }, series
    panel_titles = plot.evaluate("gd => (gd.layout.annotations || []).map(a => a.text)")
    assert "<b>SE bulk</b>" in panel_titles, panel_titles  # case-insensitive, trimmed match of "se bulk "
    expect(card.get_by_text("unnamed tracks are not matched", exact=False).first).to_be_visible()
    page.screenshot(path=str(ARTIFACTS / "drt_compare_tracking.png"))
    marks.mark("Compare: Peak tracking view + checks + PNG")
    card.locator("select").filter(has_text="Per experiment").first.select_option("Per experiment")
    _wait_idle(page)
    per = _wait_for(
        page,
        lambda: (
            plot.evaluate(
                "gd => (gd.layout.annotations || []).map(a => a.text).filter(t => t && t.includes('Cell EVO'))"
            )
            or None
        ),
        "per experiment",
    )
    assert any("Cell EVO A" in t for t in per) and any("Cell EVO B" in t for t in per)
    # another plot type hands the DRT controls back: the DRT card of the One plot is hidden
    visual_wait.compare_plot(page, "Nyquist")
    _wait_idle(page)
    assert page.locator(".kabal-one-drt-card").first.is_hidden()
