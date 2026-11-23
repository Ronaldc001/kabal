"""2026-11-20 at 1280 px: the cascade / "vs state of charge" / heatmap in reaction-path order read from the TOP down, and the "Y-axis
labels" selector (Potential labels | Relative intensity | Sample name), on the user's own patterns (``tests/data/local_xrd``,
git-ignored; skipped without them).

The repository has no discharged / charged scan of the series, so the STATES AND POTENTIALS ARE TYPED BY THIS TEST to show the layout
(they are not read from the files): B21 pristine = pristine, V2S3-Li2S mix = discharged 0.50 V, LPSCl = charged 1.65 V, V2S3 reagent =
no state (amber, last). Claims come from the figure in the browser; screenshots go to ``test-artifacts/xrd1120_*.png`` and the values
read to ``xrd1120_values.txt``."""

from __future__ import annotations

import json
import re
from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xrd.formats import parse_xrd_file
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

DATA = Path(__file__).parent / "data" / "local_xrd"
#: name -> (file, state typed by this test, potential typed by this test)
SERIES = {
    "B21 pristine": ("PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw", "pristine", None),
    "V2S3-Li2S mix": ("PSD7002_V2S3-Mix.raw", "discharged", 0.50),
    "LPSCl": ("PSD7004_2026_10_06_LPSCL_RC.raw", "charged", 1.65),
    "V2S3 reagent": ("PSD7013_V2S3_reactivo.raw", "unknown", None),
}
pytestmark.append(pytest.mark.skipif(not all((DATA / f).exists() for f, _s, _e in SERIES.values()), reason="the user's local XRD files are not here"))


@pytest.fixture()
def real_server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = tmp_path / "real.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="V2S3 LPSCl series", batch="B21", cell_id="RC1")
    svc = XrdService(cat)
    for name, (f, state, e) in SERIES.items():
        sid = svc.store.add_scan(parse_xrd_file(DATA / f), name=name, batch="B21", scan_type="ex-situ", experiment_id="EXP-0001",
                                 potential_V=e).scan_id  # fmt: skip
        svc.store.set_scan_state([sid], state)
    db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def _figure(page: Page) -> dict:
    return page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(
        """gd => { const ys = Object.keys(gd.layout).filter(k => k.startsWith('yaxis')).map(k => gd.layout[k])
                       .filter(a => a.ticktext && a.ticktext.length);
                   const y = ys.length ? ys[ys.length - 1] : (gd.layout.yaxis || {});
                   return {tickvals: y.tickvals || null, ticktext: y.ticktext || null, title: y.title ? y.title.text : null,
                           side: (gd.layout.annotations || []).filter(a => ['kabal-cascade-label', 'kabal-soc-label'].includes(a.name))
                                 .map(a => [a.y, a.text])}; }"""
    )


def _top_down(fig: dict) -> list[str]:
    pairs = sorted(zip(fig["tickvals"], fig["ticktext"], strict=True), key=lambda p: -p[0])
    return [re.sub("<[^>]+>", "", t) for _v, t in pairs]


def _choose(page: Page, css: str, label: str) -> None:
    page.locator(f"{css} select").first.select_option(label=label)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    visual_wait.idle(page)


EXPECTED = ["Pristine", "D 0.50 V", "C 1.65 V", "? V2S3 reagent"]  # 1123c: no state, no potential: "?" and the name
TYPED = "States and potentials typed by the test (not read from the files): " + json.dumps({k: [s, e] for k, (_f, s, e) in SERIES.items()})


def _to_compare(page: Page, server: str, view: str) -> None:
    _open_app(page, server, (1280, 900))
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text="RC1").first.locator(".kabal-exp-checkbox input").first.check()
    visual_wait.idle(page)
    visual_wait.open_plot_card(page)
    page.wait_for_selector(".kabal-xrd-view-select select", timeout=10000)
    _choose(page, ".kabal-xrd-view-select", view)


def test_visual_reaction_path_top_down_with_potential_labels(page: Page, real_server: str) -> None:
    lines = [TYPED]
    _to_compare(page, real_server, "Cascade")
    expected = EXPECTED
    # the defaults of a new comparison: Reaction path, Potential labels
    assert page.locator(".kabal-xrd-scan-order select").first.input_value() == "Reaction path"
    assert page.locator(".kabal-xrd-y-labels select").first.input_value() == "Potential labels"
    fig = _figure(page)
    lines.append(f"cascade / potential labels: {json.dumps(fig, ensure_ascii=False)}")
    assert _top_down(fig) == expected, fig
    assert "#b45309" in fig["ticktext"][fig["tickvals"].index(min(fig["tickvals"]))]  # no state: amber, at the bottom
    assert not fig["side"], fig  # second round: no names on the right by default, the plot keeps its width
    assert page.locator(".kabal-xrd-label-text select").first.input_value() == "State + potential"
    page.locator(".kabal-xrd-cmp-sec-view").first.screenshot(path=str(ARTIFACTS / "xrd1120_view_controls.png"))
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1120_cascade_potential_labels.png"))
    page.screenshot(path=str(ARTIFACTS / "xrd1120_cascade_page_1280.png"), full_page=True)
    page.locator(".kabal-xrd-side-names input").first.check()
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    visual_wait.idle(page)
    fig = _figure(page)
    lines.append(f"cascade / potential labels + names on the right: {json.dumps(fig, ensure_ascii=False)}")
    assert len(fig["side"]) == 4, fig
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1120_cascade_with_side_names.png"))
    page.locator(".kabal-xrd-side-names input").first.uncheck()
    visual_wait.idle(page)
    _choose(page, ".kabal-xrd-y-labels", "Sample name")
    fig = _figure(page)
    lines.append(f"cascade / sample name: {json.dumps(fig, ensure_ascii=False)}")
    assert _top_down(fig) == list(SERIES) and not fig["side"], fig
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1120_cascade_sample_name.png"))
    _choose(page, ".kabal-xrd-y-labels", "Relative intensity")
    fig = _figure(page)
    lines.append(f"cascade / relative intensity: {json.dumps(fig, ensure_ascii=False)}")
    assert [t.split(" · ")[0] for _y, t in sorted(fig["side"], key=lambda p: -p[0])] == ["P", "D 0.50", "C 1.65", "?"], fig
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1120_cascade_relative_intensity.png"))
    (ARTIFACTS / "xrd1120_values_cascade.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def test_visual_heatmap_and_soc_labels(page: Page, real_server: str) -> None:
    lines = [TYPED]
    expected = EXPECTED
    _to_compare(page, real_server, "Heatmap vs potential")
    for view, shot in (("Heatmap vs potential", "heatmap"), ("vs state of charge", "soc")):
        _choose(page, ".kabal-xrd-view-select", view)
        if page.locator(".kabal-xrd-scan-order select").first.input_value() != "Reaction path":
            _choose(page, ".kabal-xrd-scan-order", "Reaction path")
        fig = _figure(page)
        lines.append(f"{view} / potential labels: {json.dumps(fig, ensure_ascii=False)}")
        assert _top_down(fig) == expected, (view, fig)
        page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / f"xrd1120_{shot}_potential_labels.png"))
        if shot == "heatmap":
            page.screenshot(path=str(ARTIFACTS / "xrd1120_heatmap_page_1280.png"), full_page=True)
            _choose(page, ".kabal-xrd-label-text", "Full name")  # the file names: long, cut with "…"
            fig = _figure(page)
            lines.append(f"heatmap / full name: {json.dumps(fig, ensure_ascii=False)}")
            assert all(len(t) <= 16 for t in _top_down(fig)) and any(t.endswith("…") for t in _top_down(fig)), fig
            page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1120_heatmap_full_name.png"))
            _choose(page, ".kabal-xrd-label-text", "State + potential")
    (ARTIFACTS / "xrd1120_values_heatmap_soc.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
