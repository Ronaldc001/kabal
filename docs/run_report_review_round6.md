# Review round 6: Experiment view squeezed to ~180 px (regression of round 5)

Fix commit: `55d5b51`. Nothing pushed.

## What was wrong

Round 5 (`d094a0d`, overlay drawers) added the two drawer layers (Edit Experiment Info, Library action) to the template's `main`
area next to the main row: `main=[self.main_layout, self._side_sheet.layer, self.sidebar.action_bar.drawer.layer]`. Each root in
`main` gets a wrapper `<div>` inside `<main class="kabal-main">`, and `kabal.css` gives every such wrapper `flex: 1 1 auto; width:
100%`. Only one new rule in `kabal.css` collapsed the two drawer wrappers to zero size:

```css
.kabal-main > div:has(> .kabal-drawer) { flex: 0 0 0px !important; width: 0 !important; ... }
```

Panel serves `kabal.css` as its own file (`components/kabal.ui.template/KabalTemplate/_css/kabal.css`) with no `Cache-Control`
and no version in the URL, so a browser may keep using a cached copy for hours after it changed (heuristic freshness, about 10 %
of the file's age when it was fetched). Before round 5, `kabal.css` had last changed on 2026-10-31. A browser holding that copy,
under the round-5 page, has three equal flex wrappers in `<main>`: the main row gets a third of the window, minus the 340 px Library.

What the test measured with the pre-round-5 stylesheet (round-5 code, `d094a0d`..`ec0a839`):

| Window | Canvas column | Title | Plot cards |
|---|---|---|---|
| 1280 px | 87 px | clipped | 5 cards, 26 px wide each |
| 1903 px | 294 px | — | 5 cards, 112 px wide each |

The user's ~180 px fits a window about 1560 px wide (3 × (180 + 340)). It happens **at page load**, before any drawer is opened. The
drawer itself, when closed, was already `display: none` and `position: fixed`; only its wrapper took the space.

I did not open `BAT5.batdb` (it is outside the repository) and could not look into the user's browser cache, so the stale stylesheet
is the cause I reproduced, not one I observed on the user's machine. It is the only way I found to get this picture: with the current
stylesheet, the same page, project kind and widths render correctly. Form styles were the other suspect: they are per-component
(shadow-DOM) stylesheets attached by `polish_form` to the editor's own widgets, and round 5 added no page-level CSS besides the
`:has` rule; a new unit test checks no widget of the main row carries them.

Bisect: done by reading the commits (`git show`), without checking any out. `d094a0d` is the only round-5 commit that changes the
template's `main` list and the only one that touches `kabal.css`; before it (`d094a0d^`), `main` held only the main row.

## Fix

* `kabal.html`: roots tagged `kabal-drawer` are skipped in `<main>` and mounted in `<div id="kabal-drawer-slot">` after it, a
  fixed, zero-size slot styled inline (the page HTML is never stale). The `:has` rule is gone from `kabal.css`; the layout no longer
  depends on the external stylesheet for the drawers. Bokeh gives the template each root's `tags`, not its CSS classes, so the
  drawer layer carries the tag `kabal-drawer` (`DRAWER_TAG` in `ui/drawer.py`).
* `KabalTemplate.resolve_resources` appends `?v=<first 12 hex of the SHA-256 of kabal.css>` to the stylesheet URL: any edited
  stylesheet is a new URL, so this kind of mismatch cannot come back with a later CSS change.

## Why the round-5 tests missed it

Every visual test starts a fresh Playwright browser context with an empty HTTP cache, so the page and `kabal.css` always matched.
The real app opens in the user's Edge app window, which keeps its cache between launches. The round-5 bounding-box test compared
plots before, during and after the drawer under that matching stylesheet, so they were identical. No test served an older
stylesheet, and no test checked that `<main>` holds only the main row.

## New tests

* `tests/test_visual_experiment_layout.py` (8 cases): a project imported with `ImportService` from the sample files
  `…XCL08__01_OCV_C04.mpr`, `…02_PEIS_C04.mpr` and `…03_MB_C04.mpr` (Library row: B24 · XCL08, chips GCPL, EIS, OCV). Opened two
  ways: clicked in the Library, and restored from a saved session the way `uv run kabal` starts. Served with the current
  `kabal.css` and with a pre-round-5 one (the file with every drawer rule removed). At 1280×720 and 1903×960, at load and after
  opening and closing Edit Experiment Info:
  * canvas column ≥ 60 % of the window, the same before and after the drawer;
  * experiment title (`h1`) present and not clipped by any ancestor that hides overflow;
  * every plot card displayed with a non-zero width and height;
  * both drawers outside `<main>`, `position: fixed`, `display: none` while closed; `<main>` has exactly one child.
  Before the fix the 4 stale-stylesheet cases failed (87 px and 294 px columns); after it all 8 pass.
* `tests/test_drawer.py`: the template routes drawer roots to the slot, the slot is fixed and zero-size, `kabal.css` has no drawer
  rule; the stylesheet URL ends in `?v=<hash>`; no widget of the main row carries the Edit form styles.

## Screenshots (1280×720, project imported from the XCL08 sample files)

* Before: `test-artifacts/exp_layout_1280_before_fix.png` (round-5 code, pre-round-5 stylesheet). The Library is normal; right of it
  the canvas is a narrow strip: the controls card shows "Cyc", "Dire", "Uni" cut off, the summary card shows "Add", a clipped piece
  of the title, and the description, "starte", "Active", "4.9", "48.2 mAh/", "Areal 0.30 mAh/" wrapped into the strip. No plot card is visible; the
  rest of the window right of the strip is empty background.
* After: `test-artifacts/exp_layout_1280_after_fix.png` (same stylesheet, fixed code). The controls card (Cycles All / One /
  Pick…, Direction Charge / Discharge / Both, Units mAh / mAh/g / mAh/cm²) spans the canvas; the summary card shows "B24 · Add
  notebook ID", the title "B24 · XCL08" in full, the description, "started 2026-09-22 · C/40" (its first letters are under the
  Library row's "B24 · XCL08" tooltip), active mass 4.928 mg, area 0.785 cm², theor. capacity 750.6 mAh/g, 1st disch. Q 0.2376 mAh,
  and the buttons Edit experiment info / Confirm / Create figure / View cycle table / Add to comparison. Below, the first row of plot
  cards: "Voltage profile" and "dQ/dV".
* With the drawer open: `test-artifacts/exp_layout_1280_restored_open.png`. The page is dimmed; the Edit Experiment Info drawer
  covers the right side with "Confirm all suggestions (7)", Display Name, the Identification heading and the amber Batch / Cell ID /
  Composition fields with outlined Confirm buttons. The page under it keeps its layout.

## Test runs (at `55d5b51`)

| Run | Files | Result | Time |
|---|---|---|---|
| non-visual chunk 1 (`test_a*`–`test_d*`) | 34 | 309 passed | 9:12 |
| non-visual chunk 2 (`test_e*`–`test_r*`) | 54 | 512 passed, 11 skipped, 4 deselected | 8:20 |
| non-visual chunk 3 (`test_s*`–`test_z*`) | 33 | 377 passed | 7:51 |
| visual: `test_visual_experiment_layout.py` alone, during the fix | 1 | 8 passed | 2:56 |
| visual group 1: `card_uniform` + `dashboard` | 2 | 11 passed | 5:13 |
| visual group 2: `drawer` + `drt` | 2 | 18 passed, 1 error (see below) | 6:52 |
| visual group 2 again, alone | 2 | 19 passed | 7:18 |
| visual group 3: `expand_parity` + `experiment_layout` | 2 | 29 passed | 15:44 |
| visual group 4: `library_layout` + `library_resize` | 2 | 2 passed | 1:11 |
| visual group 5: `overnight_a` + `phase_9b3` | 2 | 25 passed | 13:04 |
| visual group 6: `project_dialogs` + `real_compare_timing` | 2 | 4 passed | 2:38 |
| visual group 7: `smoke` + `step7_screens` | 2 | 32 passed | 9:49 |
| visual group 8: `ux3` + `ux4` | 2 | 8 passed | 3:59 |
| visual group 9: `xrd` + `xrd_card` | 2 | 12 passed | 5:27 |
| visual group 10: `xrd_smoothing` + `xrd_ux` | 2 | 7 passed | 3:53 |
| visual group 11: `xrd_ux2` | 1 | 9 passed | 4:14 |

`uv run ruff check`: all checks passed.

21 of the 27 visual files touch Experiment, Library or the drawer (they use the Library rows, the Experiment view or the drawer
selectors); all 21 ran, two files per pytest run, in one background loop. During group 2 Claude Code reported the loop as stopped for
low memory, but only its wrapper ended: the loop went on. The user then ended that group's pytest process tree (PID 14616) with
`taskkill /T /F`; group 2 finished with 18 passed and 1 error. My loop kept only the summary line, so which test errored and why is
not recorded. That error is consistent with the kill, but not proven to come from it. Run again on its own after the loop, the same
two files gave 19 passed with no error.

Memory and processes (free physical memory; browser = `chrom*` + `headless_shell*`):

```
23:37:30 before non-visual chunk 1  free 3.95 GB  python 2  chromium 0
23:46:51 before non-visual chunk 2  free 3.86 GB  python 2  chromium 0
23:55:19 before non-visual chunk 3  free 4.37 GB  python 2  chromium 0
00:03:39 before visual group 1      free 4.81 GB  python 2  browser 0
00:09:06 before visual group 2      free 4.84 GB  python 2  browser 0
(during group 2, after the stop notice: free 3.75 GB, later 2.61 GB while group 5 ran)
00:16:22 before visual group 3      free 4.65 GB  python 2  browser 0
00:32:46 before visual group 4      free 5.27 GB  python 2  browser 0
00:34:04 before visual group 5      free 5.25 GB  python 2  browser 0
00:47:37 before visual group 6      free 3.74 GB  python 2  browser 0
00:50:22 before visual group 7      free 4.06 GB  python 2  browser 0
01:00:22 before visual group 8      free 4.33 GB  python 2  browser 0
01:04:32 before visual group 9      free 4.33 GB  python 2  browser 0
01:10:16 before visual group 10     free 4.2 GB   python 2  browser 0
01:14:21 before visual group 11     free 4.49 GB  python 2  browser 0
01:18:48 after the last group       free 4.9 GB   python 2  browser 0
```

The two Python processes present throughout are the user's own running `kabal.exe` (not touched).
