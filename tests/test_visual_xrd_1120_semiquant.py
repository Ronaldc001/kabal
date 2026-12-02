"""2026-11-20 at 1280 px: Identify peaks results and the semi-quantification under the "vs state of charge" plot, on the user's own
patterns (``tests/data/local_xrd``, git-ignored; skipped without them), and the "Load a CIF for <phase> …" warning.

No CIF is in the repository, so the references are MEASURED spectra, added as sample-only scans: LPSCl (PSD7004, the internal standard)
and the V2S3 reagent (PSD7013). The compared experiment holds B21 pristine (PSD7010) and the V2S3-Li2S mix (PSD7002). The repository has
no discharged / charged scan, so the STATES AND POTENTIALS ARE TYPED BY THIS TEST (B21 pristine = pristine, mix = discharged 0.50 V); they
are not read from the files. Values are read from the figure / DOM; screenshots go to ``test-artifacts/xrd1120_sq_*.png`` and the values
to ``xrd1120_sq_values.txt``."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

import json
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
from tests.test_visual_xrd_1120_layout import _add_peak_lists, _choose_view, _measure, _to_compare
from tests.test_visual_xrd_ux import ux_server  # noqa: F401

# 180 s per test instead of the ini's 60 s (2026-12-02, only for this file and three other visual files): the file's total time
# matches the run of 2026-11-23; its tests only tip over 60 s on a loaded machine. The last-resort interrupt timer follows this
# marker (visual_wait.interrupt_limit).
pytestmark = [pytest.mark.visual, pytest.mark.timeout(180)]

DATA = Path(__file__).parent / "data" / "local_xrd"
#: name -> (file, state typed by this test, potential typed by this test, in the compared experiment)
SCANS = {
    "B21 pristine": ("PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw", "pristine", None, True),
    "V2S3-Li2S mix": ("PSD7002_V2S3-Mix.raw", "discharged", 0.50, True),
    "LPSCl": ("PSD7004_2026_10_06_LPSCL_RC.raw", None, None, False),
    "V2S3 reagent": ("PSD7013_V2S3_reactivo.raw", None, None, False),
}
TYPED = "States and potentials typed by the test (not read from the files): B21 pristine = pristine, V2S3-Li2S mix = discharged 0.50 V"
real = pytest.mark.skipif(not all((DATA / f).exists() for f, *_r in SCANS.values()), reason="the user's local XRD files are not here")


@pytest.fixture()
def real_server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = tmp_path / "real.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="V2S3 LPSCl series", batch="B21", cell_id="RC1")
    svc = XrdService(cat)
    for name, (f, state, e, in_exp) in SCANS.items():
        sid = svc.store.add_scan(parse_xrd_file(DATA / f), name=name, batch="B21", scan_type="ex-situ" if in_exp else "pristine",
                                 experiment_id="EXP-0001" if in_exp else None, potential_V=e).scan_id  # fmt: skip
        if state:
            svc.store.set_scan_state([sid], state)
    db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def _settle(page: Page, ms: int = 250) -> None:
    visual_wait.idle(page)
    page.wait_for_timeout(ms)
    visual_wait.idle(page)


def _add_measured(page: Page, label: str) -> None:
    page.locator(".kabal-xrd-meas-combo input").first.click()
    page.wait_for_selector(".kabal-xrd-meas-combo .item", state="visible", timeout=10000)
    page.locator(".kabal-xrd-meas-combo .item", has_text=label).first.click()
    visual_wait.idle(page)


def _select_containing(page: Page, css: str, text: str) -> str:
    sel = page.locator(f"{css} select").first
    if not sel.is_visible():  # round 1128: the internal standard is in the Identify card's Settings ⚙, closed by default
        page.locator(".kabal-xrd-cmp-below .kabal-xrd-settings-toggle button").first.click()
        _settle(page)
    labels = sel.evaluate("s => [...s.options].map(o => o.textContent)")
    label = next(t for t in labels if text in t)
    sel.select_option(label=label)
    _settle(page)
    return label


def _sq(page: Page) -> dict:
    return page.locator(".kabal-xrd-sq-plot .js-plotly-plot").first.evaluate(
        """gd => ({title: gd.layout.title && gd.layout.title.text, barmode: gd.layout.barmode,
                   y_title: gd.layout.yaxis.title && gd.layout.yaxis.title.text,
                   traces: gd.data.filter(t => t.meta && t.meta.kabal_semiquant).map(t => ({name: t.name, x: t.x, y: t.y,
                           err: t.error_y && t.error_y.array})),
                   nd: gd.data.filter(t => t.meta && t.meta.kabal_semiquant_nd).map(t => ({key: t.meta.kabal_semiquant_nd, name: t.name,
                           x: t.x, y: t.y, hover: t.hovertext, pattern: t.marker && t.marker.pattern && t.marker.pattern.shape})),
                   ticks: gd.layout.yaxis.tickvals,
                   legend_items: gd.querySelectorAll('.legend .traces').length})"""
    )


class _Log(list):
    """The values file ``xrd1120_sq_values_<part>.txt``, written again at every step (a run cut by the 60-s timeout still shows how far
    it got)."""

    def __init__(self, part: str) -> None:
        super().__init__()
        self.path = ARTIFACTS / f"xrd1120_sq_values_{part}.txt"

    def append(self, item: str) -> None:  # type: ignore[override]
        import time

        super().append(f"[{time.strftime('%H:%M:%S')}] {item}")
        ARTIFACTS.mkdir(exist_ok=True)
        self.path.write_text("\n".join(self) + "\n", encoding="utf-8", newline="\n")


def _setup_real(page: Page, server: str, lines: list, standard: bool = True) -> None:
    """Compare ▸ vs state of charge on the series, LPSCl and the V2S3 reagent as measured references, Identify peaks on, LPSCl as the
    internal standard (``standard``; the share does not need one, and every step costs a redraw of the real patterns)."""
    lines.append(TYPED)
    _open_app(page, server, (1280, 900))
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text="RC1").first.locator(".kabal-exp-checkbox input").first.check()
    visual_wait.idle(page)
    visual_wait.open_plot_card(page)
    page.wait_for_selector(".kabal-xrd-view-select select", timeout=10000)
    _choose_view(page, "vs state of charge")
    lines.append("view: vs state of charge")
    _add_measured(page, "LPSCl")
    _add_measured(page, "V2S3 reagent")
    lines.append("measured references added")
    toggle = page.locator(".kabal-xrd-id-toggle input").first
    toggle.scroll_into_view_if_needed()
    toggle.check()
    _settle(page, 800)
    lines.append("identify on")
    if standard:
        std = _select_containing(page, ".kabal-xrd-id-standard", "LPSCl")
        lines.append(f"internal standard: {std}")


@real
def test_visual_semiquant_share_on_the_users_series(page: Page, real_server: str) -> None:
    lines = _Log("share")
    _setup_real(page, real_server, lines, standard=False)
    share = _sq(page)
    lines.append(f"share, stacked bars: {json.dumps(share, ensure_ascii=False)}")
    table = page.locator(".kabal-xrd-sq-table").first.inner_text()
    lines.append("share table: " + table.replace("\n", " | "))
    assert share["barmode"] == "stack" and "not wt%" in share["y_title"] and not share["title"], share
    label = page.get_by_text("Semi-quantitative: trends only; not wt% (structure factors", exact=False).first
    assert label.is_visible()
    sq_card = page.locator(".kabal-xrd-cmp-sq").first
    sq_card.scroll_into_view_if_needed()
    _settle(page, 300)
    lines.append(f"card notes: {page.locator('.kabal-xrd-sq-warn-msg').all_inner_texts()!r}")
    # 2026-11-21: a phase with no unambiguous peak has no value (hatched "n.d." segment), never 0 %; the note says so
    for t in share["traces"]:
        assert all(v is None or v > 0 for v in t["y"]), t
    if share["nd"]:
        assert all(t["pattern"] == "/" for t in share["nd"]) and share["ticks"][-1] == 100, share
        notes = " ".join(page.locator(".kabal-xrd-sq-warn-msg").all_inner_texts())
        assert "not determinable" in notes and "only over the phases determinable" in notes, notes
    sq_card.screenshot(path=str(ARTIFACTS / "xrd1120_sq_share_bars.png"))
    sq_card.screenshot(path=str(ARTIFACTS / "x1121_p1_share_nd.png"))
    page.screenshot(path=str(ARTIFACTS / "xrd1120_sq_page_1280.png"))
    res = page.locator(".kabal-xrd-cmp-below").first  # round 1128: the identify cards under the plot
    res.scroll_into_view_if_needed()
    _settle(page, 300)
    res.screenshot(path=str(ARTIFACTS / "xrd1120_sq_identify_results.png"))
    lines.append("done")


@real
def test_visual_semiquant_relative_on_the_users_series(page: Page, real_server: str) -> None:
    lines = _Log("relative")
    _setup_real(page, real_server, lines)
    sq_card = page.locator(".kabal-xrd-cmp-sq").first
    page.locator(".kabal-xrd-sq-mode button", has_text="Relative to internal standard").first.click()
    _settle(page)
    page.locator(".kabal-xrd-sq-x select").first.select_option(label="vs reaction path")
    _settle(page)
    rel = _sq(page)
    lines.append(f"relative to the standard, vs reaction path: {json.dumps(rel, ensure_ascii=False)}")
    lines.append("relative table: " + page.locator(".kabal-xrd-sq-table").first.inner_text().replace("\n", " | ")
                 if page.locator(".kabal-xrd-sq-table").count() else "relative table: (none)")  # fmt: skip
    lines.append(f"card notes: {page.locator('.kabal-xrd-sq-warn-msg').all_inner_texts()!r}")
    assert "LPSCl" in (rel["y_title"] or ""), rel
    assert rel["legend_items"] == len(rel["traces"]) >= 1, rel  # a single phase is named in the legend too
    sq_card.scroll_into_view_if_needed()
    _settle(page, 300)
    sq_card.screenshot(path=str(ARTIFACTS / "xrd1120_sq_relative_path.png"))
    lines.append("done")


def test_visual_missing_cif_warning(page: Page, ux_server: str, tmp_path) -> None:
    """Part 5: a phase marked as internal standard, then unticked: "Load a CIF for <phase> to explain its peaks first"."""
    _to_compare(page, ux_server)
    _choose_view(page, "vs state of charge")
    _add_peak_lists(page, tmp_path)
    toggle = page.locator(".kabal-xrd-id-toggle input").first
    toggle.scroll_into_view_if_needed()
    toggle.check()
    _settle(page)
    _select_containing(page, ".kabal-xrd-id-standard", "Other_1120lay")
    page.get_by_text("Other_1120lay (peak list)", exact=False).locator("visible=true").first.click()  # untick it
    _settle(page)
    msg = page.locator(".kabal-xrd-id-warn-msg").first
    msg.wait_for(state="visible", timeout=5000)
    text = msg.inner_text()
    (ARTIFACTS / "xrd1120_sq_missing_cif.txt").write_text(f"warning: {text!r}\n", encoding="utf-8", newline="\n")
    assert text == "Load a CIF for Other_1120lay to explain its peaks first", text
    got = _measure(page)
    assert not got["overlaps"] and not got["outside"], got
    sec = page.locator(".kabal-xrd-cmp-below").first  # round 1128: Identify peaks lives under the plot
    msg.scroll_into_view_if_needed()
    sec.screenshot(path=str(ARTIFACTS / "xrd1120_sq_missing_cif_warning.png"))
