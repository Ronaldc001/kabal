"""Visual: the busy indicator is visible during an import ("Ingest"), says "Importing k/N · <file name>" with a progress bar that moves
per file, and is gone afterwards.

Regression of 2026-11-06 (manual testing): the UI sat still during the import and then showed the result. The page records every state
of ``body.kabal-busy``, the label and the progress bar with a MutationObserver (``window.__busyLog``), so nothing depends on catching a
moment with a poll. The files are the three of one experiment (OCV, PEIS, MB) so the import is a multi-file one; each file is slowed a
little (a patched parse step) so the import lasts long enough to be observed; the real work is unchanged.

Saved images / files (``test-artifacts/``): ``import_busy_overlay.png`` (the indicator while the second file is being imported) and
``import_busy_log.txt`` (every state the page went through).
"""

from __future__ import annotations

import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page

from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

DATA = Path("tests/data")
STEM = "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__"
FILES = [DATA / f"{STEM}01_OCV_C04.mpr", DATA / f"{STEM}02_PEIS_C04.mpr", DATA / f"{STEM}03_MB_C04.mpr"]
#: seconds each file takes on top of its real work, so that the import can be observed
SLOW_S = 1.2

OBSERVER_JS = """() => {
  window.__busyLog = [];
  const snap = () => {
    const lab = document.getElementById('kabal-busy-label');
    const bar = document.getElementById('kabal-busy-bar');
    const fill = document.getElementById('kabal-busy-bar-fill');
    const ov = document.getElementById('kabal-busy');
    const busy = document.body.classList.contains('kabal-busy');
    const shown = busy && !!ov && getComputedStyle(ov).display !== 'none';
    const last = window.__busyLog[window.__busyLog.length - 1];
    const e = {t: performance.now(), busy, shown, label: lab ? lab.textContent : null,
               bar: !!bar && getComputedStyle(bar).display !== 'none', pct: fill ? fill.style.width : null};
    if (!last || last.busy !== e.busy || last.shown !== e.shown || last.label !== e.label || last.bar !== e.bar || last.pct !== e.pct) {
      window.__busyLog.push(e);
    }
  };
  new MutationObserver(snap).observe(document.documentElement, {subtree: true, childList: true, attributes: true,
                                                                characterData: true, attributeFilter: ['class', 'style']});
  snap();
}"""


def _slow_each_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every file takes ``SLOW_S`` more: wraps the per-file parse of the import service (the real work still runs)."""
    from kabal.storage import service

    parse = service.parse_file

    def slow(*a: Any, **k: Any) -> Any:
        out = parse(*a, **k)
        time.sleep(SLOW_S)
        return out

    monkeypatch.setattr(service, "parse_file", slow)


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[str, None, None]:
    missing = [f for f in FILES if not f.is_file()]
    if missing:
        pytest.skip(f"sample files missing: {missing[0].name}")
    db_file = tmp_path / "imp.batdb"
    ProjectDatabase.create_new(db_file).close()
    monkeypatch.setattr("kabal.ui.app.can_use_native_dialogs", lambda: True)
    monkeypatch.setattr("kabal.ui.app.ask_import_files", lambda: list(FILES))
    _slow_each_file(monkeypatch)
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def _states(page: Page) -> list[dict[str, Any]]:
    return page.evaluate("() => window.__busyLog")


def _judge(log: list[dict[str, Any]], verb: str, n: int) -> list[str]:
    """What the page showed: the indicator was visible, said ``<verb> k/n · <file name>`` for every k with a bar that only moves
    forward, and is gone at the end. Returns the lines of the log (written to the artifacts)."""
    lines = [f"{e['t']:.0f} ms busy={e['busy']} shown={e['shown']} bar={e['bar']} pct={e['pct']} label={e['label']!r}" for e in log]
    shown = [e for e in log if e["shown"]]
    assert shown, f"the busy indicator was never visible ({verb}):\n" + "\n".join(lines)
    labels = [e["label"] for e in shown if e["label"] and e["label"].startswith(f"{verb} ")]
    for k in range(1, n + 1):
        assert any(f" {k}/{n} · " in lab for lab in labels), (verb, k, labels)
    assert any(STEM[:20] in lab for lab in labels), labels  # the file name is in the label
    pcts = [float(e["pct"].rstrip("%")) for e in shown if e["bar"] and e["pct"]]
    assert len(pcts) >= n and pcts == sorted(pcts) and pcts[-1] > pcts[0], f"the bar does not advance ({verb}): {pcts}"
    assert not log[-1]["busy"] and not log[-1]["shown"], f"the indicator is still there at the end ({verb})"
    return lines


def test_visual_import_shows_the_busy_indicator_per_file_and_clears_it(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    page.set_viewport_size({"width": 1600, "height": 1000})
    page.goto(server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector("button:has-text('Import data')", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.evaluate(OBSERVER_JS)

    # 1) reading the chosen files for the review dialog
    page.locator("button:has-text('Import data')").first.click()
    page.wait_for_selector("button:has-text('Import Files...')", timeout=10000)
    page.evaluate("() => { window.__busyLog = []; }")
    page.locator("button:has-text('Import Files...')").first.click()
    page.wait_for_selector("button:has-text('Confirm & Ingest')", timeout=30000)
    visual_wait.idle(page)
    reading = _judge(_states(page), "Reading", len(FILES))
    assert page.locator("button:has-text('Confirm & Ingest')").first.is_visible()  # the dialog is there once the indicator is gone

    # 2) the ingest itself: the indicator is shown, with the file counter and a moving bar
    page.evaluate("() => { window.__busyLog = []; }")
    page.locator("button:has-text('Confirm & Ingest')").first.click()
    page.wait_for_function(
        "() => /Importing 2\\/\\d+/.test((document.getElementById('kabal-busy-label') || {}).textContent || '')", timeout=30000
    )
    page.screenshot(path=str(ARTIFACTS / "import_busy_overlay.png"))
    page.wait_for_function("() => !document.body.classList.contains('kabal-busy')", timeout=30000)
    visual_wait.idle(page)
    importing = _judge(_states(page), "Importing", len(FILES))
    (ARTIFACTS / "import_busy_log.txt").write_text(
        "REVIEW (reading the files)\n" + "\n".join(reading) + "\n\nINGEST\n" + "\n".join(importing) + "\n", encoding="utf-8"
    )
    # the result is there
    page.wait_for_selector(".kabal-exp-row", timeout=20000)
    assert page.locator(".kabal-exp-row").count() >= 1
