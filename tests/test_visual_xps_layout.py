"""2026-11-21: every block of the XPS card (tables, plot, notes, help lines) has its own space: no overlap at 1280 px in any step of the
guided workflow. The bug reported: in step ④ Quantify, "Chemical states of this sample" was hidden behind the plot.

The check is generic: every Panel model inside the card that holds no other Panel model (a leaf: a table, the plot, an HTML note, a
button) is measured with ``getBoundingClientRect``; no two leaves may intersect by more than 1 px. Screenshots go to
``test-artifacts/x1121_p2_step<N>.png``, the measured boxes to ``x1121_p2_overlaps.txt``. Runs on the user's file 149
(``tests/data/xps/``, git-ignored; skipped when absent)."""

# ruff: noqa: F811  (the server fixture is imported from the guide test)

from __future__ import annotations

import json

from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xps import _open_xps_row, _step, _until
from tests.test_visual_xps_guide import (  # noqa: F401  (the server fixture and the skip mark)
    FILE_149,
    _calibrate_c1s,
    guide_server,
    pytestmark,
)
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    configure_page,
    enforce_test_timeout,
)

#: every leaf Panel model in the card, with its box (page coordinates); popovers float on purpose and are left out
LEAVES_JS = """card => {
  const isModel = el => el.nodeType === 1 && [...el.classList].some(c => c.startsWith('bk-panel-models') || /^bk-[A-Z]/.test(c));
  const out = [];
  const kids = n => [...(n.shadowRoot ? n.shadowRoot.children : []), ...n.children];
  const hasModel = n => kids(n).some(k => isModel(k) || hasModel(k));
  const walk = (n, floating) => {
    const cls = n.className && typeof n.className === 'string' ? n.className : '';
    const fl = floating || /kabal-xps-cal-popover|kabal-xps-rsf-popover|kabal-drawer/.test(cls);
    if (isModel(n) && n !== card && !hasModel(n)) {
      const r = n.getBoundingClientRect(), st = getComputedStyle(n);
      if (!fl && r.width > 1 && r.height > 1 && st.visibility !== 'hidden' && st.display !== 'none')
        out.push({cls: cls.split(' ').filter(c => c.startsWith('kabal') || c.startsWith('bk-')).slice(0, 4).join(' '),
                  x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height});
      return;
    }
    kids(n).forEach(k => walk(k, fl));
  };
  walk(card, false);
  return out;
}"""


def _overlaps(page: Page) -> tuple[list[dict], list[tuple[str, str, float, float]]]:
    leaves = page.locator(".kabal-xps-card").first.evaluate(LEAVES_JS)
    bad = []
    for i, a in enumerate(leaves):
        for b in leaves[i + 1 :]:
            dx = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
            dy = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
            if dx > 1 and dy > 1:
                bad.append((a["cls"], b["cls"], round(dx, 1), round(dy, 1)))
    return leaves, bad


def _check(page: Page, name: str, log: list[str]) -> None:
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    leaves, bad = _overlaps(page)
    card = page.locator(".kabal-xps-card").first.evaluate("c => { const r = c.getBoundingClientRect(); const st = getComputedStyle(c); "
                                                          "return {y: r.top + scrollY, h: r.height, sh: c.scrollHeight, overflow: st.overflow}; }")
    log.append(f"{name}: card {json.dumps(card)}; {len(leaves)} leaves, overlaps: {json.dumps(bad, ensure_ascii=False)}")
    chain = page.locator(".kabal-xps-card").first.evaluate("""c => { const out = []; let n = c;
        for (let i = 0; i < 8 && n; i++) { const st = getComputedStyle(n); const r = n.getBoundingClientRect();
          out.push([(n.className || '').toString().slice(0, 60), st.display, st.flexDirection, st.flex, st.height, st.maxHeight, st.overflow,
                    Math.round(r.height), n.scrollHeight, n.style.cssText.slice(0, 120)]);
          n = n.parentNode && n.parentNode.host ? n.parentNode.host : n.parentElement; } return out; }""")
    log.extend("    " + json.dumps(c, ensure_ascii=False) for c in chain)
    log.append("  " + "; ".join(f"{d['cls'][:40]} y={d['y']:.0f} h={d['h']:.0f}" for d in sorted(leaves, key=lambda d: d["y"])))
    # every leaf lies inside the card (nothing clipped below its bottom edge)
    clipped = [d["cls"] for d in leaves if d["y"] + d["h"] > card["y"] + card["h"] + 1]
    (ARTIFACTS / f"x1121_p2_overlaps_{name}.txt").write_text("\n".join(log) + "\n", encoding="utf-8", newline="\n")
    page.mouse.move(5, 5)
    # the card sits in an inner scroll area: a window as tall as the card for the picture only (the width stays 1280)
    page.set_viewport_size({"width": 1280, "height": int(card["h"] + 400)})  # the card plus the app header above it
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / f"x1121_p2_{name}.png"))
    page.set_viewport_size({"width": 1280, "height": 900})
    visual_wait.idle(page)
    assert not bad, f"{name}: overlapping blocks {bad}"
    assert not clipped, f"{name}: blocks below the card's bottom edge {clipped}"


def _open(page: Page, url: str) -> None:
    _open_xps_row(page, url, "B25_prist_01", (1280, 900))
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="S 2p").first.click()
    visual_wait.idle(page)


def test_visual_xps_card_blocks_never_overlap_steps_1_and_2(page: Page, guide_server: str) -> None:
    log: list[str] = []
    _open(page, guide_server)
    _check(page, "step1", log)
    _calibrate_c1s(page)
    _step(page, "② Background").click()
    _until(page, lambda: "now" in (_step(page, "② Background").get_attribute("class") or ""))
    _check(page, "step2", log)


def test_visual_xps_card_blocks_never_overlap_steps_3_and_4(page: Page, guide_server: str) -> None:
    log: list[str] = []
    _open(page, guide_server)
    _calibrate_c1s(page)
    _step(page, "③ Fit").click()
    _until(page, lambda: "now" in (_step(page, "③ Fit").get_attribute("class") or ""))
    page.locator(".kabal-xps-fit-detect .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "✓ Fitted" in _deep_text(page, ".kabal-xps-step-status"), tries=150)
    _check(page, "step3", log)
    page.locator(".kabal-xps-fit-next .bk-btn").first.click()
    _until(page, lambda: "now" in (_step(page, "④ Quantify").get_attribute("class") or ""))
    _until(page, lambda: "S 2p" in _deep_text(page, ".kabal-xps-quant-sample"), tries=100)
    _check(page, "step4", log)
