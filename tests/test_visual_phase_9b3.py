# ruff: noqa: F811
"""Phase 9b.3 visual tests (Playwright): shared spectrum filter, compact card following Cycles / Direction, cascade labels
outside the plot area, heatmap colour scale.

Facts are read from the DOM and the Plotly figure of the running app (synthetic experiments, ``tests/evolution_fixtures.py``).
Screenshots go to ``test-artifacts/`` (eis_card_follows_cycles.png, eis_ws_filter.png, drt_cascade_labels[_1280].png,
drt_heatmap_scale[_1280].png, drt_compare_cascade_labels.png, drt_compare_heatmap_scale.png).
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.test_visual_drt import (  # noqa: F401  (fixtures are used by name)
    ARTIFACTS,
    SIDE,
    _close_with_escape,
    _open_experiment,
    _open_ws,
    _tab,
    _wait_idle,
    _ws_plot,
    configure_page_timeouts,
    enforce_test_timeout,
)
from tests.test_visual_drt_evolution import (  # noqa: F401
    SIZES,
    _cmp_plot,
    _cmp_plot_fills_card,
    _cmp_view,
    _compare_drt,
    _fig,
    _go_drt,
    _select_view,
    _suffix,
    _wait_for,
    evo_server,
)

# 180 s per test instead of the ini's 60 s (2026-12-02, only for this file and three other visual files): the file's total time
# matches the run of 2026-11-23; its tests only tip over 60 s on a loaded machine. The last-resort interrupt timer follows this
# marker (visual_wait.interrupt_limit).
pytestmark = [pytest.mark.visual, pytest.mark.timeout(180)]
#: these tests are about other features and use controls that are folded by default: open every side-panel card (see conftest)
CARDS_OPEN = True

_CARD_TRACES_JS = "gd => gd.data.filter(t => t.mode === 'lines+markers').map(t => t.name)"


def _text(loc: Any) -> str:
    """Text of a Panel HTML pane (its content lives in the shadow root of the host element)."""
    return str(
        loc.evaluate(
            "e => Array.from((e.shadowRoot || e).children).filter(c => !['STYLE', 'LINK'].includes(c.tagName)).map(c => c.textContent || '').join('').trim()"
        )
    )


def _card_status(page: Page) -> str:
    return _text(page.locator(".kabal-eis-card .kabal-eis-card-selection").first)


def _card_traces(page: Page) -> list[str]:
    return page.locator(".kabal-eis-card .js-plotly-plot").first.evaluate(_CARD_TRACES_JS)


def _click_bar(page: Page, text: str) -> None:
    page.locator(f".kabal-exp-controls-bar button:has-text('{text}')").first.click()
    _wait_idle(page)


# ------------------------------------------------------------------------------------ card follows Cycles / Direction


def test_visual_card_follows_cycles_and_direction_and_workspace_opens_from_it(page: Page, evo_server: str) -> None:
    page.set_viewport_size({"width": 1903, "height": 960})
    _open_experiment(page, evo_server, "Cell EVO A")
    card = page.locator(".kabal-eis-card").first
    assert _card_status(page) == "7 spectra · incl. Before cycling · all cycles"
    assert len(_card_traces(page)) == 7
    for gone in ("All", "One", "Pick..."):
        assert card.locator(f"button:has-text('{gone}')").count() == 0

    _click_bar(page, "Discharge")
    _wait_for(
        page, lambda: _card_status(page) == "3 spectra · after discharge · all cycles" or None, "card follows Direction"
    )
    names = _card_traces(page)
    assert len(names) == 3 and all(n.startswith("After discharge") for n in names), names

    _click_bar(page, "Pick...")
    pick = page.locator(".kabal-exp-controls-bar input[placeholder='e.g. 1, 2, 5 or 1-5']").first
    pick.fill("1-2")
    pick.press("Enter")
    _wait_for(
        page, lambda: _card_status(page) == "2 spectra · after discharge · cycles 1–2" or None, "card follows Cycles"
    )
    names = _card_traces(page)
    assert [n.split(" · ")[0] for n in names] == ["After discharge 1", "After discharge 2"], names

    _click_bar(page, "Charge")
    _wait_for(
        page,
        lambda: _card_status(page) == "2 spectra · after charge · cycles 1–2" or None,
        "card follows Direction again",
    )
    assert all(n.startswith("After charge") for n in _card_traces(page))
    _click_bar(page, "Both")
    _wait_for(page, lambda: _card_status(page) == "4 spectra · after discharge and charge · cycles 1–2" or None, "Both")

    # one cycle: the stepper of the Experiment view drives the card too
    _click_bar(page, "One")
    _wait_for(
        page, lambda: _card_status(page) == "2 spectra · after discharge and charge · cycle 1" or None, "One cycle"
    )
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    card.screenshot(path=str(ARTIFACTS / "eis_card_follows_cycles.png"))

    # back to a state the workspace can be checked against: Direction Discharge, Cycles Pick 2-3
    _click_bar(page, "Discharge")
    _click_bar(page, "Pick...")
    pick = page.locator(".kabal-exp-controls-bar input[placeholder='e.g. 1, 2, 5 or 1-5']").first
    pick.fill("2-3")
    pick.press("Enter")
    _wait_for(page, lambda: _card_status(page) == "2 spectra · after discharge · cycles 2–3" or None, "cycles 2-3")
    _open_ws(page, "expand")
    side = page.locator(SIDE).first
    assert side.locator(".kabal-eis-filter select").first.input_value() == "After discharge"
    assert side.locator("input[placeholder='e.g. 1, 2 or 1-3']").first.input_value() == "2-3"
    n_ws = _ws_plot(page).evaluate("gd => gd.data.filter(t => t.mode === 'lines+markers').length")
    assert n_ws == 2, "the workspace opens showing what the card showed"
    page.screenshot(path=str(ARTIFACTS / "eis_ws_from_card.png"))


# ------------------------------------------------------------------------------------ workspace filter on every tab


def _filter(page: Page, mode: str) -> None:
    page.locator(f"{SIDE} .kabal-eis-filter select").first.select_option(mode)
    _wait_idle(page)


def _fill(page: Page, css: str, text: str) -> None:
    box = page.locator(f"{SIDE} {css} input").first
    box.fill(text)
    box.press("Enter")
    _wait_idle(page)


def test_visual_workspace_filter_on_every_tab_potential_window_and_persistence(page: Page, evo_server: str) -> None:
    page.set_viewport_size({"width": 1903, "height": 960})
    _open_experiment(page, evo_server, "Cell EVO A")
    _open_ws(page, "expand")
    side = page.locator(SIDE).first
    n_lines = "gd => gd.data.filter(t => t.mode === 'lines+markers').length"
    assert _ws_plot(page).evaluate(n_lines) == 7
    expect(side.locator(".kabal-eis-window-target").first).to_be_hidden()  # only for Potential window

    _filter(page, "After charge")
    _wait_for(page, lambda: _ws_plot(page).evaluate(n_lines) == 3 or None, "Nyquist filtered")
    _wait_for(
        page, lambda: _text(side.locator(".kabal-eis-filter-match").first) == "3 spectra match" or None, "match text"
    )
    _tab(page, "Bode")
    names = _ws_plot(page).evaluate("gd => Array.from(new Set(gd.data.map(t => t.name).filter(n => n)))")
    assert names and all(n.startswith("After charge") for n in names), names
    _tab(page, "KK")
    assert _ws_plot(page).evaluate(n_lines) == 6  # 3 spectra x (Re, Im)
    _tab(page, "DRT")
    page.locator(f"{SIDE} button:has-text('Compute DRT')").first.click()
    page.wait_for_selector(".kabal-eis-ws-wrapper .js-plotly-plot:visible", timeout=20000)
    _wait_idle(page)
    drt_names = _ws_plot(page).evaluate(
        "gd => gd.data.filter(t => t.mode === 'lines' && t.name && t.showlegend !== false).map(t => t.name)"
    )
    assert len([n for n in drt_names if n.startswith("After charge")]) == 3 and not any(
        n.startswith("After discharge") for n in drt_names
    ), drt_names
    _select_view(page, "Cascade")
    labels = _wait_for(
        page,
        lambda: (
            [
                a
                for a in _fig(page, "gd => (gd.layout.annotations || []).map(a => a.text)")
                if a and a.startswith(("After", "Before"))
            ]
            or None
        ),
        "cascade labels",
    )
    assert len(labels) == 3 and all(t.startswith("After charge") for t in labels), (
        labels
    )  # the filter reaches Cascade ...
    _select_view(page, "Heatmap")
    hm = _wait_for(
        page,
        lambda: _fig(page, "gd => gd.data.filter(t => t.type === 'heatmap').map(t => t.z[0].length)") or None,
        "heatmap",
    )
    assert hm == [0 + 3] or sorted(hm) == [3], hm  # ... Heatmap (one direction: a single panel with 3 columns)
    _select_view(page, "Peak tracking")
    _wait_for(
        page,
        lambda: _fig(page, "gd => (gd.layout.annotations || []).map(a => a.text).filter(t => t)") is not None or None,
        "tracking",
    )  # ... and tracking
    _select_view(page, "Overlay")

    _tab(page, "Nyquist")
    _filter(page, "Potential window")
    _wait_for(
        page,
        lambda: _text(side.locator(".kabal-eis-filter-match").first) == "Enter the target E_dc (V)" or None,
        "target hint",
    )
    _fill(page, ".kabal-eis-window-target", "1.0")
    _fill(page, ".kabal-eis-window-tol", "0.15")  # discharge spectra are at 0.90 V
    _wait_for(
        page,
        lambda: _text(side.locator(".kabal-eis-filter-match").first) == "3 spectra match" or None,
        "window match text",
    )
    _wait_for(page, lambda: _ws_plot(page).evaluate(n_lines) == 3 or None, "potential window applied")
    names = _ws_plot(page).evaluate(_CARD_TRACES_JS)
    assert all(n.startswith("After discharge") for n in names), names
    # filter first, then the selection: One -> a single spectrum of the three
    side.locator("button:has-text('One')").first.click()
    _wait_for(page, lambda: _ws_plot(page).evaluate(n_lines) == 1 or None, "One inside the window")
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "eis_ws_filter.png"))
    side.locator("button:has-text('All')").first.click()
    _close_with_escape(page)

    # saved per project: a fresh page load (new session) finds the same filter
    page.reload(wait_until="domcontentloaded")
    _open_experiment(page, evo_server, "Cell EVO A")
    _open_ws(page, "expand")
    side = page.locator(SIDE).first
    assert side.locator(".kabal-eis-filter select").first.input_value() == "Potential window"
    assert side.locator(".kabal-eis-window-target input").first.input_value() == "1"
    assert side.locator(".kabal-eis-window-tol input").first.input_value() == "0.15"
    _wait_for(
        page,
        lambda: _text(side.locator(".kabal-eis-filter-match").first) == "3 spectra match" or None,
        "match text after reload",
    )


# ------------------------------------------------------------------------------------ cascade labels outside the plot area

#: Labels (annotations whose text starts with After / Before) against the plot areas of the main subplots.
_LABELS_JS = """(gd) => {
    const svg = gd.querySelector('.main-svg').getBoundingClientRect();
    const lay = gd._fullLayout;
    const nMain = gd.layout.annotations.filter(a => a.text && /^(After|Before)/.test(a.text)).length > 0 ? (lay.xaxis2 && lay.xaxis2.anchor === 'y2' && !lay.xaxis2.overlaying ? 2 : 1) : 1;
    const areas = [];
    for (let i = 1; i <= nMain; i++) {
        const ax = lay['xaxis' + (i > 1 ? i : '')], ay = lay['yaxis' + (i > 1 ? i : '')];
        areas.push({ left: svg.left + ax._offset, right: svg.left + ax._offset + ax._length, top: svg.top + ay._offset, bottom: svg.top + ay._offset + ay._length });
    }
    const labels = [];
    for (const g of gd.querySelectorAll('g.annotation')) {
        const t = g.textContent || '';
        if (!/^(After|Before)/.test(t)) continue;
        const r = g.getBoundingClientRect();
        labels.push({ text: t, left: r.left, right: r.right, top: r.top, bottom: r.bottom });
    }
    return { svg: { left: svg.left, right: svg.right }, areas, labels };
}"""


def _assert_labels_outside(facts: dict[str, Any], n_labels: int) -> None:
    assert len(facts["labels"]) == n_labels, facts["labels"]
    for lab in facts["labels"]:
        for area in facts["areas"]:
            overlap_x = min(lab["right"], area["right"]) - max(lab["left"], area["left"])
            overlap_y = min(lab["bottom"], area["bottom"]) - max(lab["top"], area["top"])
            assert not (overlap_x > 1 and overlap_y > 1), f"label {lab['text']!r} overlaps a plot area: {lab} vs {area}"
        assert lab["right"] <= facts["svg"]["right"] + 1, (
            f"label {lab['text']!r} is cut off at the right edge: {lab} vs {facts['svg']}"
        )
        assert any(lab["left"] >= a["right"] - 1 for a in facts["areas"]), (
            f"label {lab['text']!r} is not right of a plot area"
        )


@pytest.mark.parametrize("size", SIZES)
def test_visual_cascade_labels_outside_plot_area_normalize_and_tau_crop(
    page: Page, evo_server: str, size: tuple[int, int]
) -> None:
    _go_drt(page, evo_server, size)
    _select_view(page, "Cascade")
    _wait_for(page, lambda: _fig(page, "gd => gd.layout.annotations.length") or None, "cascade")
    facts = _wait_for(page, lambda: _fig(page, _LABELS_JS) or None, "label geometry")
    _assert_labels_outside(facts, 7)
    # colour matched: each label has the colour of its curve
    pairs = _fig(
        page,
        "gd => gd.layout.annotations.filter(a => a.text && /^(After|Before)/.test(a.text)).map(a => [a.text, a.font.color, (gd.data.find(t => t.name === a.text) || {line: {}}).line.color])",
    )
    assert len(pairs) == 7 and all(c1 == c2 for _t, c1, c2 in pairs), pairs
    side = page.locator(SIDE).first
    expect(side.locator(".kabal-tau-min")).to_be_visible()
    # normalise each curve: offset 0.6, note says so
    side.locator(".kabal-normalize-curves input[type='checkbox']").first.check()
    _wait_for(page, lambda: _fig(page, "gd => gd.layout.meta && gd.layout.meta.normalized") or None, "normalised")
    expect(side.get_by_text("divided by its own maximum", exact=False).first).to_be_visible()
    assert _fig(page, "gd => gd.layout.meta.offset") == 0.6
    # tau crop
    for css, text in ((".kabal-tau-min", "1e-5"), (".kabal-tau-max", "1")):
        box = side.locator(f"{css} input").first
        box.fill(text)
        box.press("Enter")
        _wait_idle(page)
    rng = _wait_for(
        page,
        lambda: (
            _fig(
                page,
                "gd => (gd.layout.meta.tau_window[0] === 1e-5 && gd.layout.meta.tau_window[1] === 1) ? gd._fullLayout.xaxis.range : null",
            )
            or None
        ),
        "tau crop",
    )
    assert -5.3 < rng[0] < -5.0 and 0.0 < rng[1] < 0.3, rng
    _assert_labels_outside(_fig(page, _LABELS_JS), 7)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"drt_cascade_labels{_suffix(size)}.png"))


def test_visual_compare_cascade_labels_outside_plot_areas(page: Page, evo_server: str) -> None:
    card = _compare_drt(page, evo_server)
    _cmp_view(page, card, "Cascade")
    plot = _cmp_plot(page)
    _wait_for(page, lambda: plot.evaluate("gd => gd.layout.annotations.length") or None, "compare cascade")
    _cmp_plot_fills_card(page, "cascade")
    facts = _wait_for(page, lambda: plot.evaluate(_LABELS_JS) or None, "label geometry")
    assert len(facts["areas"]) == 2
    _assert_labels_outside(facts, 14)
    # the panel spacing was chosen from the measured plot width (plot probe), not from an assumed one
    sp = _wait_for(
        page,
        lambda: plot.evaluate(
            "gd => (gd.layout.meta && gd.layout.meta.measured_width && Math.abs(gd.layout.meta.plot_width_px - gd._fullLayout._size.w) <= 3)"
            " ? { meta: gd.layout.meta, w: gd._fullLayout._size.w, gap: gd._fullLayout.xaxis2.domain[0] - gd._fullLayout.xaxis.domain[1] } : null"
        ),
        "figure redrawn with the width measured on this very figure",
    )
    assert sp["meta"]["measured_width"], sp
    assert abs(sp["gap"] * sp["w"] - (sp["meta"]["label_px"] + 14)) <= 0.03 * sp["w"] or abs(sp["gap"] - 0.34) < 1e-6, (
        sp
    )
    _assert_labels_outside(plot.evaluate(_LABELS_JS), 14)  # and the labels still clear the plot areas after that redraw
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "drt_compare_cascade_labels.png"))


# ------------------------------------------------------------------------------------ heatmap colour scale

_META_JS = "gd => gd.layout.meta"
_CLIP_JS = """(gd) => {
    const svg = gd.querySelector('.main-svg').getBoundingClientRect();
    const out = { bars: gd.querySelectorAll('.colorbar').length, note: null, ticks: [] };
    for (const g of gd.querySelectorAll('g.annotation')) {
        if ((g.textContent || '').includes('clipped above')) {
            const r = g.getBoundingClientRect();
            out.note = { text: g.textContent, left: r.left, right: r.right, top: r.top, bottom: r.bottom, svgRight: svg.right, svgLeft: svg.left, svgTop: svg.top };
        }
    }
    return out;
}"""


def _assert_clip_note(facts: dict[str, Any], limit: float) -> None:
    note = facts["note"]
    assert note is not None, "no clipped-above note in the figure"
    assert note["text"] == f"▲ clipped above {limit:.3g} Ω", note["text"]
    assert (
        note["right"] <= note["svgRight"] + 1
        and note["left"] >= note["svgLeft"] - 1
        and note["top"] >= note["svgTop"] - 1
    ), note


@pytest.mark.parametrize("size", SIZES)
def test_visual_heatmap_colour_scale_options_and_clip_note(page: Page, evo_server: str, size: tuple[int, int]) -> None:
    _go_drt(page, evo_server, size)
    _select_view(page, "Heatmap")
    meta = _wait_for(
        page,
        lambda: _fig(page, _META_JS) if _fig(page, "gd => gd.data.some(t => t.type === 'heatmap')") else None,
        "heatmap",
    )
    assert meta["color_scale"] == "sqrt" and meta["clipped_cells"] > 0 and meta["color_limit"] > 0, meta
    facts = _fig(page, _CLIP_JS)
    assert facts["bars"] == 1
    _assert_clip_note(facts, meta["color_limit"])
    side = page.locator(SIDE).first
    assert side.locator(".kabal-evo-controls select").nth(2).input_value() == "sqrt"
    expect(side.locator(".kabal-colour-scale-note").first).to_contain_text("One colour scale for both panels")
    expect(side.get_by_text("clipped above", exact=False).first).to_be_visible()  # also in the note under the controls
    options = (
        side.locator(".kabal-evo-controls select").nth(2).evaluate("el => Array.from(el.options).map(o => o.value)")
    )
    assert options == ["linear", "sqrt", "log"], options
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"drt_heatmap_scale{_suffix(size)}.png"))

    side.locator(".kabal-evo-controls select").nth(2).select_option("log")
    meta = _wait_for(
        page, lambda: _fig(page, _META_JS) if _fig(page, _META_JS)["color_scale"] == "log" else None, "log scale"
    )
    zr = _fig(page, "gd => gd.data.filter(t => t.type === 'heatmap').map(t => [t.zmin, t.zmax])")
    assert all(abs((z[1] - z[0]) - 3.0) < 1e-6 for z in zr), zr  # three decades below the limit
    _assert_clip_note(_fig(page, _CLIP_JS), meta["color_limit"])
    side.locator(".kabal-evo-controls select").nth(2).select_option("linear")
    _wait_for(page, lambda: _fig(page, "gd => gd.layout.meta.color_scale") == "linear" or None, "linear scale")
    assert _fig(page, "gd => gd.data.filter(t => t.type === 'heatmap').map(t => t.zmin)") == [0, 0]

    side.locator(".kabal-normalize-spectrum input[type='checkbox']").first.check()
    meta = _wait_for(
        page, lambda: _fig(page, _META_JS) if _fig(page, _META_JS)["normalized"] else None, "normalised heatmap"
    )
    assert 0.0 < meta["color_limit"] <= 1.0 + 1e-9
    assert _fig(page, "gd => gd.data.filter(t => t.type === 'heatmap')[0].colorbar.title.text").startswith("γ / γ")
    # tau crop sets the y axes
    for css, text in ((".kabal-tau-min", "1e-5"), (".kabal-tau-max", "1")):
        box = side.locator(f"{css} input").first
        box.fill(text)
        box.press("Enter")
        _wait_idle(page)
    rng = _wait_for(
        page,
        lambda: _fig(page, "gd => gd.layout.meta.tau_window[1] === 1 ? gd._fullLayout.yaxis.range : null") or None,
        "heatmap tau crop",
    )
    assert abs(rng[0] + 5.0) < 1e-6 and abs(rng[1]) < 1e-6, rng


def test_visual_compare_heatmap_has_one_colour_scale_and_says_so(page: Page, evo_server: str) -> None:
    card = _compare_drt(page, evo_server)
    _cmp_view(page, card, "Heatmap")
    plot = _cmp_plot(page)
    _wait_for(
        page,
        lambda: plot.evaluate("gd => gd.data.filter(t => t.type === 'heatmap').length") or None,
        "compare heatmaps",
    )
    _cmp_plot_fills_card(page, "heatmap")
    assert plot.evaluate("gd => gd.data.filter(t => t.type === 'heatmap').length") == 4
    scale = plot.evaluate(
        "gd => Array.from(new Set(gd.data.filter(t => t.type === 'heatmap').map(t => t.zmin + ':' + t.zmax)))"
    )
    assert len(scale) == 1, scale
    facts = plot.evaluate(_CLIP_JS)
    assert facts["bars"] == 1, "one colour bar for all four panels"
    meta = plot.evaluate(_META_JS)
    _assert_clip_note(facts, meta["color_limit"])
    expect(card.locator(".kabal-colour-scale-note").first).to_contain_text(
        "One colour scale for all panels of all experiments"
    )
    assert card.locator(".kabal-shared-scale").count() == 0, "no per-panel scale option any more"
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "drt_compare_heatmap_scale.png"))
