"""Round 1122f in the running app at 1280 px, on the synthetic mixed O 1s + V 2p window of ``tests/test_xps_mixed_regions.py`` (library
energies = the synthetic peaks' calibrated positions, source "synthetic"):

* the refresh bug: Templates ▸ This sample ▸ Preview ▸ Apply on a sample with no fit, then the components table and the plot's fit
  traces change without leaving step ③;
* the components table of that region with its Line column (``xps_1122f_mixed_components.png``).

Claims come from the DOM and the Plotly figure read in the browser."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xps_1122c import _to_fit, _visible_headers
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _plot_info,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_mixed_regions import MIXED_LIB, TEMPLATE, mixed_sample

pytestmark = [pytest.mark.visual]


@pytest.fixture()
def mixed_server(tmp_path: Path) -> Generator[str, None, None]:
    from kabal.storage.xps import XpsStore

    path = tmp_path / "xps_1122f_mixed.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    store.save_state_names(MIXED_LIB)
    src, skey = mixed_sample(store, "B23_mixed_01")
    mixed_sample(store, "B23_mixed_02")  # no fit yet: the template is applied to it in the browser
    store.seed_states(src, skey, 0.3)
    store.save_fit_template(src, skey, TEMPLATE)
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _component_traces(page: Page) -> list[str]:
    names = _plot_info(page, ".kabal-xps-card")["names"]
    return [str(n) for n in names if n and any(str(n).startswith(s) for s in ("Lattice O", "OH", "V"))]  # V<sup>5+</sup>: typeset


def test_visual_apply_template_refreshes_step3_and_mixed_components_table(page: Page, mixed_server: str) -> None:
    _to_fit(page, mixed_server, "B23_mixed_02", "O 1s")  # 1280 px wide
    _until(page, lambda: TEMPLATE in _deep_text(page, ".kabal-xps-templates-select"), tries=100)
    chips = _deep_text(page, ".kabal-xps-fit-lines-chips")  # round 1122g: chips, no text box
    assert "O 1s" in chips and "V 2p" in chips
    assert _component_traces(page) == []  # no fit yet
    page.locator(".kabal-xps-templates-preview .bk-btn").first.click()  # round 1122g: step ③ applies to this sample only
    visual_wait.idle(page)
    _until(page, lambda: "B23_mixed_02" in _deep_text(page, ".kabal-xps-templates-table"), tries=100)
    assert _deep_text(page, ".kabal-xps-templates-apply").strip() == "Apply"
    page.locator(".kabal-xps-templates-apply .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "applied and fitted" in _deep_text(page, ".kabal-xps-templates-table"), tries=200)
    # no navigation: the table and the fit traces show the new components at once
    _until(page, lambda: "V5+" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    table = _deep_text(page, ".kabal-xps-fit-table")
    assert all(s in table for s in ("Lattice O", "OH", "V5+", "V 2p", "O 1s"))
    _until(page, lambda: len(_component_traces(page)) == 3, tries=100)
    traces = _component_traces(page)
    assert any(t.startswith("V") and "5+" in t and "2p3/2 + 2p1/2" in t for t in traces), traces  # the V 2p doublet
    headers = _visible_headers(page)
    assert headers[:3] == ["Name", "State", "Line"], headers
    page.mouse.move(1275, 2295)
    page.locator(".kabal-xps-fit-table").first.screenshot(path=str(ARTIFACTS / "xps_1122f_mixed_components.png"))
    page.locator(".kabal-xps-step-fit").first.screenshot(path=str(ARTIFACTS / "xps_1122f_mixed_step3.png"))
