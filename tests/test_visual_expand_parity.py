"""The Compare side panel IS the Experiment expand side panel (one shared component, ``ui/expanded_panel.py``).

For every plot type the test opens the Experiment expand and the Compare view, reads the side panel from the DOM (ordered section
headers and the type and label of every visible control) and asserts the two lists are equal, apart from the Compare-only section
(experiments, plot, shape), the Close button (Compare is a mode, not an overlay) and the per-experiment rows (``PER_EXPERIMENT_CLASSES``:
"Treat cycle N as cycle 1", 1C, legend names; Compare has one per compared cell, 2026-11-19). The widths of the two panels are asserted equal and
side-by-side screenshots are saved as ``test-artifacts/expand_<type>_experiment.png`` / ``_compare.png``.

EIS plot types: the spectrum selection differs by design (the workspace filters one experiment's spectra; Compare selects them by the
Cycles control across experiments), so those tests compare the option sections from the plot's own header on (Nyquist options, Bode
options, DRT).
"""

from __future__ import annotations

import _thread
import re
import threading
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_overnight_a import (
    ARTIFACTS,
    _open_app,
    _project,
    _serve,
    _stop,
    _to_compare,
    configure_page,  # noqa: F401  (autouse fixture)
)
from tests.visual_wait import interrupt_limit as _interrupt_limit

pytestmark = [pytest.mark.visual]

#: the containers of per-experiment rows (one row per plotted experiment): left out of the comparison, only the shared controls count
#: (the whole "Legend names" section: a plot coloured by cycle has no named curves, so the Experiment profile hides it)
PER_EXPERIMENT_CLASSES = ("kabal-cycle-numbering", "kabal-one-c", "kabal-sec-legend-names")

#: Walks the visible side panel (through shadow roots) and lists its headers and controls in document order.
READ_PANEL_JS = """
(sel) => {
  const PER_EXPERIMENT = __PER__;
  const out = [];
  const tops = {};
  const panels = Array.from(document.querySelectorAll(sel));
  const visible = (el) => el.getClientRects().length > 0;
  let root = null;
  const find = (node) => {
    if (root || !node) return;
    if (node.nodeType === 1 && node.matches && node.matches(sel) && visible(node)) { root = node; return; }
    if (node.shadowRoot) node.shadowRoot.childNodes.forEach(find);
    node.childNodes && node.childNodes.forEach(find);
  };
  find(document.body);
  if (!root) return null;
  const labelOf = (el) => {
    const g = el.closest ? el.closest('.bk-input-group, label') : null;
    const t = g ? (g.querySelector('label, .bk-slider-title') || g) : el;
    return (t.textContent || '').replace(/\\s+/g, ' ').trim().split(':')[0].trim();
  };
  const walk = (n, skip) => {
    if (n.nodeType === 3) return;
    if (n.nodeType === 1) {
      const el = n;
      if (!visible(el)) return;
      const cls = el.classList;
      if (cls.contains('kabal-compare-only-section') || cls.contains('kabal-expanded-actions') || cls.contains('kabal-expanded-edit-box') || cls.contains('kabal-ret-exp')) return;  // kabal-ret-exp: the Experiment-only reference box
      // per-experiment rows (one per plotted cell, so Compare legitimately has more): "Treat cycle N as cycle 1", 1C, legend names
      if (PER_EXPERIMENT.some((c) => cls.contains(c))) return;
      if (cls.contains('kabal-xrd-section-toggle')) {  // the title of a collapsible card (the cards are all opened before reading)
        const btn = el.shadowRoot ? el.shadowRoot.querySelector('button') : el.querySelector('button');
        const title = (btn ? btn.textContent : el.textContent).replace(/[▸▾]/g, '').replace(/\\s+/g, ' ').trim();
        out.push(['header', title]);
        tops[title] = Math.round(el.getBoundingClientRect().top - root.getBoundingClientRect().top);
        return;
      }
      if (cls.contains('kabal-panel-heading')) {
        out.push(['header', el.textContent.trim()]);
        tops[el.textContent.trim()] = Math.round(el.getBoundingClientRect().top - root.getBoundingClientRect().top);
        return;
      }
      if (cls.contains('bk-btn-group')) { out.push(['buttons', Array.from(el.querySelectorAll('button')).map(b => b.textContent.replace('✓', '').trim()).join('|')]); return; }
      if (el.tagName === 'INPUT' && el.type === 'checkbox') { out.push(['checkbox', labelOf(el)]); return; }
      if (el.tagName === 'SELECT') { out.push(['select', labelOf(el)]); return; }
      if (el.tagName === 'INPUT' && ['text', 'number'].includes(el.type)) { out.push(['input', labelOf(el) || el.placeholder]); return; }
      if (cls.contains('noUi-target')) { out.push(['slider', labelOf(el)]); return; }
      if (cls.contains('bk-switch')) { out.push(['switch', '']); return; }
      if (el.tagName === 'BUTTON' && !el.closest('.bk-btn-group')) { out.push(['button', el.textContent.trim()]); return; }
    }
    if (n.shadowRoot) n.shadowRoot.childNodes.forEach(c => walk(c));
    n.childNodes.forEach(c => walk(c));
  };
  walk(root);
  const hasStar = !!(function find2(n) { if (n.nodeType === 1 && n.classList && n.classList.contains('kabal-star-btn')) return n;
    let r = null; if (n.shadowRoot) n.shadowRoot.childNodes.forEach(c => { r = r || find2(c); }); n.childNodes.forEach(c => { r = r || find2(c); }); return r; })(root);
  const rect = root.getBoundingClientRect();
  return { items: out, width: Math.round(rect.width), hasStar, tops };
}
"""
READ_PANEL_JS = READ_PANEL_JS.replace("__PER__", "[" + ", ".join(repr(c) for c in PER_EXPERIMENT_CLASSES) + "]")

#: how much lower than in the Experiment expand the first shared section may start in Compare (the Compare-only rows)
COMPARE_ONLY_MAX_PX = 230  # the Experiments and Plot cards are collapsed cards (Phase 11f); it was 430 while the plot buttons were an open column

#: plot type -> (expand button of the Experiment card, Compare plot-type button, first header of the options that must match for EIS)
CYCLING = {
    "profile": ("Voltage profile", "Profile"),
    "dqdv": ("dQ/dV", "dQ/dV"),
    "capacity": ("Capacity & efficiency", "Capacity & CE"),
    "retention": ("Retention", "Retention"),
}


@pytest.fixture(autouse=True)
def enforce_test_timeout(request: pytest.FixtureRequest) -> Generator[None, None, None]:
    timer = threading.Timer(_interrupt_limit(request), lambda: _thread.interrupt_main())  # after pytest-timeout (2026-12-01)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, "parity.batdb"))
    try:
        yield url
    finally:
        _stop(srv)


#: Clicks every collapsed card title of the visible side panel (through shadow roots); returns how many it clicked.
OPEN_CARDS_JS = """
(sel) => {
  let root = null;
  const find = (n) => { if (root || !n) return; if (n.nodeType === 1 && n.matches && n.matches(sel) && n.getClientRects().length > 0) { root = n; return; }
    if (n.shadowRoot) n.shadowRoot.childNodes.forEach(find); n.childNodes && n.childNodes.forEach(find); };
  find(document.body);
  if (!root) return -1;
  let clicked = 0;
  const walk = (n) => {
    if (n.nodeType === 1 && n.classList && n.classList.contains('kabal-xrd-section-toggle') && n.getClientRects().length > 0) {
      const btn = n.shadowRoot ? n.shadowRoot.querySelector('button') : n.querySelector('button');
      if (btn && btn.textContent.includes('▸')) { btn.click(); clicked += 1; }
      return;
    }
    if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes && n.childNodes.forEach(walk);
  };
  walk(root);
  return clicked;
}
"""


def _open_all_cards(page: Page) -> None:
    """The side panel's cards start collapsed: open them all so the controls can be compared (opening one can show nested cards)."""
    for _ in range(4):
        clicked = page.evaluate(OPEN_CARDS_JS, ".kabal-expanded-side-panel")
        visual_wait.idle(page, start_timeout_ms=300)
        if clicked <= 0:
            break


def _read(page: Page) -> dict[str, Any]:
    first = page.evaluate(READ_PANEL_JS, ".kabal-expanded-side-panel")
    assert first is not None, "no visible side panel"
    _open_all_cards(page)
    panel = page.evaluate(READ_PANEL_JS, ".kabal-expanded-side-panel")
    assert panel is not None, "no visible side panel"
    panel["tops"] = first[
        "tops"
    ]  # the offsets of the sections as the user first sees them (cards in their default state)
    return panel  # type: ignore[no-any-return]


def _shot(page: Page, kind: str, who: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"expand_{kind}_{who}.png"))


def _compare_open(page: Page, label: str) -> None:
    _to_compare(page)
    visual_wait.compare_plot(page, label)
    visual_wait.close_plot_card(page)  # as the user first sees the panel: the plot card folded
    visual_wait.idle(page)
    page.wait_for_timeout(500)


def _from(items: list[list[str]], header: str) -> list[list[str]]:
    for i, (kind, text) in enumerate(items):
        if kind == "header" and text == header:
            return items[i:]
    raise AssertionError(f"no header {header!r} in {items}")


def _assert_same(
    experiment: dict[str, Any],
    compare: dict[str, Any],
    *,
    from_header: str | None = None,
    until_header: str | None = None,
) -> None:
    a, b = experiment["items"], compare["items"]
    # Compare-only: "Colour by" (experiment / current / exp. x current) heads Compare's Plot Options since the review of 2026-11-10
    b = [it for i, it in enumerate(b) if it != ["header", "Colour by"] and not (i > 0 and b[i - 1] == ["header", "Colour by"])]
    # ... and the "Series…" button under it (review of 2026-11-14: Compare's series editor)
    b = [it for it in b if it != ["buttons", "Series…"]]
    if from_header is not None:
        a, b = _from(a, from_header), _from(b, from_header)
    if until_header is not None:  # the EIS option sections up to the next section

        def cut(items: list[list[str]]) -> list[list[str]]:
            idx = [i for i, (k, t) in enumerate(items) if k == "header" and i > 0]
            return items[: idx[0]] if idx else items

        a, b = cut(a), cut(b)
    assert a == b, f"side panels differ:\nexperiment: {a}\ncompare:    {b}"
    assert experiment["width"] == compare["width"], (experiment["width"], compare["width"])
    assert experiment["hasStar"] and compare["hasStar"]


@pytest.mark.parametrize("kind", list(CYCLING))
def test_visual_expand_parity_cycling(page: Page, server: str, kind: str) -> None:
    card, label = CYCLING[kind]
    _open_app(page, server)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    page.locator(f".kabal-plot-card:has-text('{card}') .kabal-expand-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    experiment = _read(page)
    assert experiment["items"][0][0] == "header" and experiment["items"][0][1] == "Cycles"
    _shot(page, kind, "experiment")
    page.locator(".kabal-expanded-close-btn button").first.click()
    visual_wait.idle(page)

    _compare_open(page, label)
    compare = _read(page)
    _shot(page, kind, "compare")
    _assert_same(experiment, compare)
    # compact Compare-only section: the shared controls start near the top, like in the Experiment expand
    assert compare["tops"]["Cycles"] <= experiment["tops"]["Cycles"] + COMPARE_ONLY_MAX_PX, (
        compare["tops"],
        experiment["tops"],
    )


def _eis_experiment(page: Page, tab: str) -> dict[str, Any]:
    page.locator(".kabal-eis-card button:has-text('Analyze')").first.click()
    page.wait_for_selector(".kabal-eis-ws-side", timeout=10000)
    visual_wait.idle(page)
    page.locator(f".kabal-eis-ws-tabs button:has-text('{tab}')").first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    return _read(page)


@pytest.mark.parametrize(("tab", "header"), [("Nyquist", "Nyquist options"), ("Bode", "Bode options"), ("DRT", "DRT")])
def test_visual_expand_parity_eis(page: Page, server: str, tab: str, header: str) -> None:
    _open_app(page, server)
    page.wait_for_selector(".kabal-eis-card", timeout=15000)
    visual_wait.idle(page)
    experiment = _eis_experiment(page, tab)
    _shot(page, tab.lower(), "experiment")
    page.locator(".kabal-expanded-close-btn button:visible").first.click()
    visual_wait.idle(page)

    _compare_open(page, tab)
    compare = _read(page)
    _shot(page, tab.lower(), "compare")
    if tab == "DRT":
        # the DRT controls: the same widgets in the same order as far as both views have them (Compare adds "Exclude KK-flagged
        # points", the Experiment card adds the sensitivity and the per-spectrum details: listed in the report)
        common = {"Compute DRT", "Method", "λ selection", "Same λ for all spectra", "Peaks"}
        a = [t for k, t in _from(experiment["items"], header) if t in common]
        b = [t for k, t in _from(compare["items"], header) if t in common]
        assert a == b, (a, b)
        assert experiment["width"] == compare["width"]
    else:
        _assert_same(experiment, compare, from_header=header, until_header="next")


def _spectra_head(items: list[list[str]]) -> list[list[str]]:
    """The ``Spectra`` header and the Filter select that follows it."""
    i = next(i for i, (k, t) in enumerate(items) if k == "header" and t == "Spectra")
    return items[i : i + 2]


@pytest.mark.parametrize("tab", ["Nyquist", "Bode", "DRT"])
def test_visual_compare_spectra_filter(page: Page, server: str, tab: str) -> None:
    """Compare offers the same ``Spectra`` filter as the EIS workspace and applies it to every compared experiment."""
    _open_app(page, server)
    page.wait_for_selector(".kabal-eis-card", timeout=15000)
    visual_wait.idle(page)
    experiment = _eis_experiment(page, tab)
    page.locator(".kabal-expanded-close-btn button:visible").first.click()
    visual_wait.idle(page)

    _compare_open(page, tab)
    compare = _read(page)
    assert (
        _spectra_head(compare["items"])
        == _spectra_head(experiment["items"])
        == [["header", "Spectra"], ["select", "Filter"]]
    )
    select = page.locator(".kabal-compare-controls-card .kabal-eis-filter select").first
    assert select.input_value() == "All"
    before = page.evaluate("document.querySelectorAll('.js-plotly-plot .legendtext, .js-plotly-plot .trace').length")
    select.select_option(label="Before cycling")
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    page.locator(".kabal-compare-controls-card").get_by_text(
        re.compile(r"\d+ spectrum matches|\d+ spectra match")
    ).first.wait_for(state="visible", timeout=5000)
    after = page.evaluate("document.querySelectorAll('.js-plotly-plot .legendtext, .js-plotly-plot .trace').length")
    assert after <= before, (before, after)
    if tab == "DRT":
        # the DRT View select fills the panel width (it used to keep a fixed 170 px in Compare)
        box = page.locator(".kabal-compare-controls-card .kabal-drt-view select").first.bounding_box()
        view_w = round(box["width"]) if box else 0
        assert view_w >= compare["width"] - 60, (view_w, compare["width"])


def test_visual_compare_drt_controls_fill_the_panel_width(page: Page, server: str) -> None:
    """Compare's DRT offset, x axis and τ fields stretch like the rest of the panel (they used to keep fixed widths)."""
    _open_app(page, server)
    page.wait_for_selector(".kabal-eis-card", timeout=15000)
    visual_wait.idle(page)
    _compare_open(page, "DRT")
    card = page.locator(".kabal-compare-controls-card").first
    panel_w = card.bounding_box()["width"]  # type: ignore[index]

    def width_of(selector: str) -> float:
        box = card.locator(selector).first.bounding_box()
        assert box is not None, selector
        return box["width"]

    view = page.locator(".kabal-compare-controls-card .kabal-drt-view select").first
    view.select_option(label="Cascade")
    visual_wait.idle(page)
    assert width_of(".kabal-offset input") >= panel_w - 60, (width_of(".kabal-offset input"), panel_w)
    # the τ fields share one row: each takes about half of it
    assert width_of(".kabal-tau-min input") >= (panel_w - 60) / 2 - 12, (width_of(".kabal-tau-min input"), panel_w)
    assert width_of(".kabal-tau-max input") >= (panel_w - 60) / 2 - 12
    view.select_option(label="Heatmap")
    visual_wait.idle(page)
    heatmap_x = page.locator(".kabal-compare-controls-card select:visible").evaluate_all(
        "els => els.map(e => e.getBoundingClientRect().width)"
    )
    assert heatmap_x and min(heatmap_x) >= (panel_w - 60) / 2 - 12, (heatmap_x, panel_w)
    view.select_option(label="Peak tracking")
    visual_wait.idle(page)
    tracking = page.locator(
        ".kabal-compare-controls-card select:visible, .kabal-compare-controls-card input[type=number]:visible"
    ).evaluate_all("els => els.map(e => e.getBoundingClientRect().width)")
    assert tracking and min(tracking) >= (panel_w - 60) / 2 - 12, (tracking, panel_w)


# ------------------------------------------------------------------------ Experiment plots: Panel's size == the plot container

SIZES = [(1903, 960), (1280, 720)]


def _assert_panel_size_is_container(page: Page, scope: str, what: str) -> None:
    """The size Panel's ``resize_layout()`` would give the figure (its element's client size) equals the plot container's size."""
    from tests.test_visual_overnight_a import _HOST_VS_CONTAINER_JS

    plots = page.locator(f"{scope} .js-plotly-plot")
    assert plots.count() >= 1, f"{what}: no plot under {scope}"
    info = plots.first.evaluate(_HOST_VS_CONTAINER_JS)
    (hw, hh), (cw, ch) = info["host"], info["container"]
    assert cw > 50 and ch > 50, f"{what}: the plot is not shown ({info})"
    assert abs(hw - cw) <= 1.5 and abs(hh - ch) <= 1.5, (
        f"{what}: Panel would size the figure {hw}x{hh} but its container is {cw:.1f}x{ch:.1f} ({info})"
    )


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("kind", list(CYCLING))
def test_visual_experiment_panel_size_equals_the_plot_container_cycling(
    page: Page, server: str, kind: str, size: tuple[int, int]
) -> None:
    """Experiment card and expanded view of every cycling plot type (see the Compare test: a lost resize race made the figure bigger)."""
    card, _label = CYCLING[kind]
    _open_app(page, server, size)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    _assert_panel_size_is_container(page, f".kabal-plot-card:has-text('{card}')", f"{kind} card")
    page.locator(f".kabal-plot-card:has-text('{card}') .kabal-expand-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    _assert_panel_size_is_container(page, ".kabal-expanded-plot-area", f"{kind} expanded")


@pytest.mark.parametrize("size", SIZES)
def test_visual_experiment_panel_size_equals_the_plot_container_eis(
    page: Page, server: str, size: tuple[int, int]
) -> None:
    """The EIS card and the EIS workspace plots (Nyquist, Bode)."""
    _open_app(page, server, size)
    page.wait_for_selector(".kabal-eis-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    _assert_panel_size_is_container(page, ".kabal-eis-card", "EIS card")
    page.locator(".kabal-eis-card button:has-text('Analyze')").first.click()
    page.wait_for_selector(".kabal-eis-ws-side", timeout=10000)
    visual_wait.idle(page)
    for tab in ("Nyquist", "Bode"):
        page.locator(f".kabal-eis-ws-tabs button:has-text('{tab}')").first.click()
        visual_wait.idle(page)
        page.wait_for_timeout(500)
        _assert_panel_size_is_container(page, ".kabal-eis-ws-wrapper", f"EIS workspace {tab}")
