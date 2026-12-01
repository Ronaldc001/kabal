"""Round 1124 night in the running app at 1280 px: "Diagnose residual" (step ③) on the synthetic mixed O 1s + V 2p window of
``tests/test_xps_mixed_regions.py``, seeded WITHOUT the OH state (531.8 eV, present in the data), so the residual has a positive bump
there; and the chemical-state editor's group headers ("O 1s", never "Line: O 1s, Group:").

Screenshots (``test-artifacts/``): ``xps_diag_before.png`` (step ③ with the fit and its residual), ``xps_diag_list.png`` (the ranked
list), ``xps_diag_applied.png`` (after Apply on the top option), ``xps_diag_state_groups.png`` (the Chemical states editor). Values
read in the browser go to ``xps_diag_values.txt``. Nothing is stored before Apply (checked in the project file after the test).
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xps_1122c import OVERFLOW_JS, _to_fit
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_mixed_regions import MIXED_LIB, mixed_sample

pytestmark = [pytest.mark.visual]

DEEP_TEXT_JS = """
el => { let t = ''; const walk = n => { if (n.nodeName === 'STYLE') return; if (n.nodeType === 3) { t += n.textContent + ' '; return; }
  if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes.forEach(walk); }; walk(el); return t; }
"""
GROUP_HEADERS_JS = """
el => { const out = []; const walk = n => { if (!n) return;
  if (n.nodeType === 1 && n.classList && n.classList.contains('tabulator-group')) { out.push(n.textContent.trim()); }
  if (n.shadowRoot) walk(n.shadowRoot); for (const c of n.childNodes || []) walk(c); }; walk(el); return out; }
"""


@pytest.fixture()
def d_server(tmp_path: Path) -> Generator[str, None, None]:
    from kabal.storage.xps import XpsStore

    path = tmp_path / "xps_diag.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    store.save_state_names(MIXED_LIB)
    src, skey = mixed_sample(store, "B23_mixed_01")
    store.seed_states(src, skey, 0.3, chosen=["Lattice O", "V5+"])  # OH left out on purpose
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _shot(page: Page, css: str, name: str) -> None:
    page.mouse.move(1275, 5)
    page.locator(css).first.screenshot(path=str(ARTIFACTS / f"xps_diag_{name}.png"))


def test_visual_diagnose_residual_on_a_missing_component(page: Page, d_server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _to_fit(page, d_server, "B23_mixed_01", "O 1s")
    _until(page, lambda: "Lattice O" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    _shot(page, ".kabal-xps-card", "before")
    btn = page.locator(".kabal-xps-fit-diagnose .bk-btn").first
    assert btn.is_visible() and btn.is_enabled()
    btn.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-diag-option").count() > 0, tries=200)
    features = _deep_text(page, ".kabal-xps-diag-features")
    options = [" ".join(page.locator(".kabal-xps-diag-option").nth(i).evaluate(DEEP_TEXT_JS).split()) for i in
               range(page.locator(".kabal-xps-diag-option").count())]  # fmt: skip
    left_out = _deep_text(page, ".kabal-xps-diag-left-out")
    # the mini previews are SVG without text (production-plot rule: no text inside plots)
    svg_text = page.locator(".kabal-xps-diag-list").first.evaluate(
        "el => { let n = 0; const walk = x => { if (!x) return; if (x.nodeName && x.nodeName.toLowerCase() === 'text') n++;"
        " if (x.shadowRoot) walk(x.shadowRoot); for (const c of x.childNodes || []) walk(c); }; walk(el); return n; }"
    )
    bad = page.locator(".kabal-xps-step-fit").first.evaluate(OVERFLOW_JS)
    _shot(page, ".kabal-xps-diag-box", "list")
    _shot(page, ".kabal-xps-card", "card_with_list")
    page.locator(".kabal-xps-diag-apply .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Applied" in _deep_text(page, ".kabal-xps-diag-applied"), tries=200)
    _until(page, lambda: "OH" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    table_after = _deep_text(page, ".kabal-xps-fit-table")
    _shot(page, ".kabal-xps-card", "applied")
    (ARTIFACTS / "xps_diag_values.txt").write_text(
        f"features: {features}\noptions:\n" + "\n".join(f"  {o}" for o in options) + f"\nleft out: {left_out}\n"
        f"svg <text> nodes in the list: {svg_text}\noverflow: {bad}\ntable after Apply: {table_after}\n",
        encoding="utf-8", newline="\n",
    )  # fmt: skip
    assert "531" in features or "532" in features, features
    assert options and "OH" in options[0], options
    assert svg_text == 0
    assert bad == [], bad


def test_visual_state_group_headers_read_the_line(page: Page, d_server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _to_fit(page, d_server, "B23_mixed_01", "O 1s")
    page.locator(".kabal-xps-fit-states .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-state-popover").first.is_visible(), tries=100)
    page.wait_for_timeout(400)
    headers = page.locator(".kabal-xps-state-table").first.evaluate(GROUP_HEADERS_JS)
    _shot(page, ".kabal-xps-state-popover", "state_groups")
    (ARTIFACTS / "xps_diag_state_groups.txt").write_text(f"group headers: {headers}\n", encoding="utf-8", newline="\n")
    assert headers, "no group header found"
    assert all("Line:" not in h and "Group:" not in h for h in headers), headers
    assert any(h.startswith("O 1s") for h in headers), headers
