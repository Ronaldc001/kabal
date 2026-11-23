"""Visual: the Experiment view of a real-like project (cycling + EIS + OCV, imported from the sample files) keeps its layout at load
and after opening and closing the Edit Experiment Info drawer.

Regression of review round 6: the main column was squeezed to ~180 px, the title clipped and every plot card hidden. Checked at
1280 and 1903 px: the canvas column is at least 60 % of the window, the experiment title is not clipped, and every plot card is
visible with a non-zero size. Screenshots: ``test-artifacts/exp_layout_<width>_<stage>.png``."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Generator
from pathlib import Path

import panel as pn
import pytest
from playwright.sync_api import Page, Route

import kabal.ui
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _free_port,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

DATA = Path("tests/data")
STEM = "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__"
FILES = [DATA / f"{STEM}01_OCV_C04.mpr", DATA / f"{STEM}02_PEIS_C04.mpr", DATA / f"{STEM}03_MB_C04.mpr"]
CARDS = ".kabal-plot-card, .kabal-eis-card"
KABAL_CSS = Path(kabal.ui.__file__).parent / "kabal.css"


def _real_like_project(path: Path) -> Path:
    db = ProjectDatabase.create_new(path)
    try:
        result = ImportService(db).import_files(FILES)
        assert not result.failed_files, result.failed_files
    finally:
        db.close()
    return path


@pytest.fixture(params=["clicked", "restored"])
def server(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[str, None, None]:
    """``clicked``: the project is opened and the experiment is clicked in the Library. ``restored``: the way ``uv run kabal`` starts,
    from the saved session (last project, active experiment and Experiment mode restored before the page first renders)."""
    db_file = _real_like_project(tmp_path / "real_like.batdb")
    if request.param == "clicked":
        srv, url = _serve(db_file)
    else:
        db = ProjectDatabase.open(db_file)
        try:
            exp_id = CatalogManager(db).search_experiments()[0]["experiment_id"]
        finally:
            db.close()
        session = tmp_path / "session.json"
        session.write_text(json.dumps({"last_project_path": str(db_file), "active_experiment_id": exp_id, "mode": "experiment"}), encoding="utf-8")
        monkeypatch.setenv("KABAL_SESSION_FILE", str(session))
        port = _free_port()
        srv = pn.serve(lambda: KabalApp().template, port=port, show=False, threaded=True,
                       allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"])  # fmt: skip
        _wait_port(port)
        url = f"http://127.0.0.1:{port}"
    try:
        yield url
    finally:
        _stop(srv)


def _wait_port(port: int, timeout_s: float = 20.0) -> None:
    """Wait until the server accepts connections (a fixed 1 s sleep is not enough on a loaded machine)."""
    import socket

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.5)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise AssertionError(f"the Panel server on port {port} did not start in {timeout_s:.0f} s")


def _layout(page: Page) -> dict:
    """Boxes read from the DOM (shadow roots included)."""
    return page.evaluate(
        """() => {
        const all = [];
        const walk = (root) => { root.querySelectorAll('*').forEach((el) => { all.push(el); if (el.shadowRoot) walk(el.shadowRoot); }); };
        walk(document);
        const box = (el) => { const r = el.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; };
        const canvas = all.find((el) => el.classList && el.classList.contains('kabal-canvas-container'));
        const h1 = all.find((el) => el.tagName === 'H1');
        const cards = all.filter((el) => el.classList && (el.classList.contains('kabal-plot-card') || el.classList.contains('kabal-eis-card')))
            .map((el) => ({cls: [...el.classList].filter((c) => c.startsWith('kabal-')).join(' '), title: (el.innerText || '').split('\\n')[0],
                           display: getComputedStyle(el).display, ...box(el)}));
        let clipped = null;
        if (h1) {  // clipped when the heading is wider than any ancestor box that hides overflow
            const hb = h1.getBoundingClientRect();
            clipped = h1.scrollWidth > h1.clientWidth + 1;
            let n = h1;
            while (n) {
                const host = n.parentNode instanceof ShadowRoot ? n.parentNode.host : n.parentElement;
                if (!host || host === document.documentElement) break;
                const cs = getComputedStyle(host); const r = host.getBoundingClientRect();
                if ((cs.overflowX !== 'visible') && (hb.right > r.right + 1 || hb.left < r.left - 1)) { clipped = true; break; }
                n = host;
            }
        }
        const main = document.getElementById('kabal-main');
        const drawers = [...document.querySelectorAll('.kabal-drawer')].map((el) => ({in_main: !!(main && main.contains(el)),
            display: getComputedStyle(el).display, position: getComputedStyle(el).position,
            key: [...el.classList].find((c) => c.startsWith('kabal-drawer-') && !['kabal-drawer-modal', 'kabal-drawer-nonmodal'].includes(c))}));
        return {win: window.innerWidth, canvas: canvas ? box(canvas) : null, h1: h1 ? {text: h1.innerText, ...box(h1)} : null, clipped, cards,
                main_children: main ? main.children.length : 0, drawers};
    }"""
    )


#: every drawer the page mounts at start-up (each must be closed, fixed and outside <main> in the checks below)
DRAWER_KEYS = ("edit-experiment", "library-action", "style", "templates", "series", "edit-xps")


def _check(page: Page, stage: str, width: int) -> dict:
    lay = _layout(page)
    page.screenshot(path=str(ARTIFACTS / f"exp_layout_{width}_{stage}.png"))
    # the drawers are outside <main>, position: fixed, and not displayed while closed; <main> holds only the main row
    # Edit Experiment Info, the Library bulk actions, Style (Phase 8d F2), the style-template editor overlay (review 2026-11-10),
    # the Compare series editor (review 2026-11-14) and Edit XPS sample info (mounted at start-up, 2026-11-16)
    keys = sorted(str(d["key"]) for d in lay["drawers"])
    assert keys == sorted(f"kabal-drawer-{k}" for k in DRAWER_KEYS), lay["drawers"]
    for d in lay["drawers"]:
        assert not d["in_main"] and d["position"] == "fixed" and d["display"] == "none", f"{stage}: {d}"
    assert lay["main_children"] == 1, f"{stage}: <main> has {lay['main_children']} children"
    assert lay["canvas"] is not None, f"{stage}: no canvas column"
    assert lay["canvas"]["w"] >= 0.6 * lay["win"], f"{stage}: main column {lay['canvas']['w']:.0f} px of {lay['win']} px"
    assert lay["h1"] is not None and lay["h1"]["w"] > 0, f"{stage}: no experiment title"
    assert not lay["clipped"], f"{stage}: the experiment title is clipped: {lay['h1']}"
    assert lay["cards"], f"{stage}: no plot card"
    for c in lay["cards"]:
        if ("kabal-rate-card" in c["cls"] or "kabal-rate-steps-card" in c["cls"]) and c["w"] == 0 and c["h"] == 0:
            continue  # Phase 12b: the Rate capability row exists only for an experiment with two or more rate steps (hidden here)
        assert c["display"] != "none" and c["w"] > 0 and c["h"] > 0, f"{stage}: card hidden or empty: {c}"
    return lay


def _serve_stale_stylesheet(page: Page) -> None:
    """What a browser with ``kabal.css`` cached from before round 5 gets: the stylesheet without any drawer rule.

    Panel serves the template stylesheet as its own file without ``Cache-Control`` or a version in the URL, so a browser may reuse an
    old copy for hours (heuristic freshness) while the page HTML is new."""
    css = KABAL_CSS.read_text(encoding="utf-8")
    stale = re.sub(r"/\*[^*]*drawers?[^*]*\*/\s*", "", css)
    stale = re.sub(r"[^{}]*kabal-drawer[^{}]*\{[^}]*\}\s*", "", stale)
    assert "kabal-drawer" not in stale

    def handle(route: Route) -> None:
        route.fulfill(status=200, content_type="text/css", body=stale)

    page.route(re.compile(r".*/kabal\.css(\?.*)?$"), handle)


@pytest.mark.parametrize("css", ["fresh", "stale"])
@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)], ids=["1280", "1903"])
def test_visual_experiment_layout_at_load_and_after_the_drawer(
    page: Page, server: str, size: tuple[int, int], css: str, request: pytest.FixtureRequest
) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    start = request.node.callspec.params["server"] + ("_stalecss" if css == "stale" else "")
    if css == "stale":
        _serve_stale_stylesheet(page)
    _open_app(page, server, size)
    if start.startswith("clicked"):
        page.locator(".kabal-exp-row").first.locator("button").first.click()
        visual_wait.idle(page)
    for _ in range(200):  # the cards render after the experiment loads (up to 20 s on a loaded machine)
        if page.locator(CARDS).count() and page.locator("h1").count():
            break
        page.wait_for_timeout(100)
    # the restored start never clicks, so nothing above waited for the load to finish: measure only once the app is idle
    visual_wait.idle(page)
    at_load = _check(page, f"{start}_load", size[0])
    page.locator(".kabal-edit-exp-btn .bk-btn, .kabal-edit-exp-btn button").first.click()
    page.locator(".kabal-drawer-sheet-edit-experiment").first.wait_for(state="visible", timeout=10000)
    visual_wait.idle(page)
    page.screenshot(path=str(ARTIFACTS / f"exp_layout_{size[0]}_{start}_open.png"))
    page.keyboard.press("Escape")
    page.locator(".kabal-drawer-sheet-edit-experiment").first.wait_for(state="hidden", timeout=10000)
    visual_wait.idle(page)
    after = _check(page, f"{start}_closed", size[0])
    assert after["canvas"] == at_load["canvas"], (at_load["canvas"], after["canvas"])
    assert len(after["cards"]) == len(at_load["cards"])
