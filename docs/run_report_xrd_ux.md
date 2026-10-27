# Run report: Phase 11d, XRD UX round (2026-10-27)

Unattended run, WIP commits, nothing pushed, no `/loop` (added as rule 22 of GEMINI.md). Design and every default:
`docs/phase_11_xrd_design.md`, section "Phase 11d". Numbers below come from test runs of this session; statements about the UI cite
images saved in `test-artifacts/` (git-ignored) that I opened, or values read from the DOM / figure by a test.

## 1. Status per item

| Item | Status | Notes |
|---|---|---|
| A1 stale / empty cards | **fixed, cause found** | The row / card stylesheets forced `display: flex !important` (and the layouts had an inline `display: flex`), which beats Panel's `visible=False`: the model said "hidden", the browser drew the card. Fix in `experiment_view.py` + `ui/visibility.py`. Visual test `test_visual_cards_follow_the_current_experiment` runs the sequence GCPL+EIS → XRD-only → GCPL-only → back → XRD-only and reads which card titles are visible each time (before the fix it failed on the first step: the XRD card showed for an experiment without XRD). I looked at `xrd_ux_cards_2_xrd_only.png`: only the XRD card is drawn. The summary card above it still shows the cycling fields ("Missing mass"); I did not change it. |
| A2 re-read filename metadata | done | Scan properties: "Re-read filename metadata" (this scan) and "Re-read all scans"; changes listed, user-set / confirmed values start unticked, applied values are amber (unconfirmed). Unit + UI tests. |
| A3 "-" as separator | done | `RC-B21` → batch B21; `LI-3p05V` still +3.05 V, `-0p13V` still −0.13 V (tests). |
| A4 heatmap y range | done | `data_y_range` (data min..max + 6 %, at least 0.05 V) for the potential heatmap and the operando figure; test with scans at −0.4…1.6 V in a cell cycled −0.6…2.4 V. |
| B1 plot buttons | done | `Profile · dQ/dV · Capacity & CE · Retention · Nyquist · Bode · DRT · XRD`, each only when a selected experiment has that data. Visual test reads the button texts for GCPL+EIS+XRD-only (all eight), then for the XRD-only experiment alone (only "XRD"). |
| B2 view selector | done | Inside the XRD controls: Cascade · Overlay · vs state of charge · Heatmap vs potential · Difference · Phase evolution (Operando only when it applies). |
| B3 pattern rows | done | "Scans" picker removed; one row per selected experiment (label above a full-width dropdown: Active processing · Raw · saved patterns by name). I first drew label and dropdown side by side: the screenshot showed the label cut ("B22 ·…"); changed to stacked, re-captured, label now reads "B22 · BBB1 · 3 scans". |
| B4 CIF picker | done | Search + check list (scrolls), colour + name legend; sticks below the patterns (cascade, state of charge). |
| B5 phase evolution | done | New kind `xrd_phase_evol`; area of each phase's strongest reflection (window ± w/2 around the calculated position, straight background removed) vs potential / time / index, normalisation chosen, one-line caption. Maths tested on synthetic Gaussians (area within 2 %). Reflection tracking is no longer offered; old panels still draw and open. |
| C1 processing simplified | done | One Baseline section with live preview, "Compare methods" toggle; the right-hand "Use …" block is gone. |
| C2 saved processed patterns | done | Recipe + metadata in `xrd_scans.meta_json` (no schema change), derived arrays cached by the service LRU; save / rename / delete; selectable in the workspace (Pattern, Peaks, Phases, ☆), in Compare (per experiment) and stored in dashboard panels. |
| C3 holder background | done | Scan type "Background (holder/capillary)"; only tagged scans are offered, default None; file upload into the field; warning for a chosen untagged scan (older projects). |
| C4 ☆ on Peaks and Phases | done | A ☆ on the head of the Pattern, Peaks and Phases plots (visual test checks it is visible on all three tabs). |
| D1 dashboard exactness | done (for the existing kinds + the new one) | Spec round trip tested for every kind (`test_plotspec.py` examples extended); the live-vs-panel comparison tests of 11c still pass with the new per-experiment choices. |
| D2 ⓘ recipe | done for XRD panels | Methods and values per scan (scans with the same recipe grouped), pattern version, display / analysis settings, Kabal / XRD engine / parser / figure-builder versions. Visual test clicks it on a dashboard with three XRD panels; I opened `xrd_dashboard.png` and then shortened the list by grouping identical recipes (that image was not re-captured after the grouping). |
| E UX quality | partly verified | Images I opened: `xrd_ux_cards_1`, `xrd_ux_cards_2`, `xrd_ux_compare_xrd_controls` (before and after the fixes), `xrd_ux_phase_evolution`, `xrd_ux_workspace_processing`, `xrd_dashboard`. Found and fixed: cut label, cut "Full range" button, wrong y title of the phase evolution ("counts · °" for a relative plot). Not opened: `xrd_ux_compare_buttons.png`, the older 11c PNGs. Debounced inputs keep the 11c behaviour; I added no new debounced field except the integration window, which is covered by the same watcher. |

## 2. Tests

* Full non-visual run (normal, with logging; `uv run pytest`): **997 passed, 11 skipped, 120 deselected** in 20 min. It was started before the last two small edits (removal of the "Plot" heading above the buttons, one test-assertion fix); afterwards I ran `test_xrd_ux_ui, test_xrd_ux_core, test_xrd_evolution, test_xrd_compare, test_xrd_ui, test_xrd_workspace_flow, test_compare_view, test_plotspec`: 151 passed. The golden electrochemistry tests are part of the full run and were not changed.
* Visual, one pytest process per group of 5 files:
  * group A (dashboard, drt, drt_evolution, expand_parity, overnight_a): 61 passed, 7 failed (29 min). Rerun alone: dashboard `size1`, overnight `a2_a3` and EIS panel-size passed (they had failed with `Page.goto` timeouts after a long process); the four `expand_parity_cycling` cases failed again for a real reason: my plot buttons plus a "Plot" heading pushed the shared controls 251 px below the Experiment layout, the test allows 230 px. Removed the heading, reran: 4 passed.
  * group B (phase_9b3, real_compare_timing, smoke, xrd, xrd_ux): 46 passed, 2 failed (13 min). Rerun alone: the smoke `expand_fullscreen` test (cycle stepper did not advance in the group run) passed; the XRD Compare test failed on a wrong assertion I had written (`"one colour" not in controls`, a phrase that is in a section note); removed it, passed.
  * perf files (`test_perf_*`): not run.
* New tests: `test_visual_xrd_ux.py` (3), `test_xrd_ux_ui.py` (9), `test_xrd_ux_core.py` (6), `test_xrd_evolution.py` (5); updated `test_xrd_compare.py`, `test_xrd_workspace_flow.py`, `test_xrd_ui.py`, `test_plotspec.py`, `test_visual_xrd.py` and the helper `visual_wait.compare_plot` (the other visual tests use buttons through it).

## 3. Defaults chosen without the user

Table in the design doc, 11d.5. Most visible: saved patterns have no table (recipe in `meta_json`); "also save for the other scans of this experiment" is on; a saved pattern is picked in Compare by name; phase evolution uses a ±0.5° window, a straight background and normalises to the largest area of each phase; the heatmap y pad is 6 %; values the user typed or confirmed are never pre-ticked when re-reading file names; ⓘ is only on XRD panels.

## 4. Open questions / not done

* Saved processed patterns are recipes; the "cached result" is the in-memory LRU, not stored in the project. If you want the arrays stored (survives a restart without recomputing) it needs a table, i.e. a schema bump (v12; Phase 8d would move to v13).
* Phase evolution is only as good as the CIF intensities (verified against Si only) and assumes the same strongest reflection is visible in every scan; overlapping reflections are not deconvolved.
* ⓘ exists for XRD panels only; cycling, EIS and DRT panels have no recipe button.
* The Processing tab's baseline preview has no ☆ (no dashboard kind for it).
* The Experiment summary card of an XRD-only experiment still shows cycling fields.
* Edit of a `xrd_phase_evol` panel goes through Compare (round trip tested); I did not click it in a browser.
* The old "reflection tracking" type is hidden from the selector but its controls and code remain for old panels.
* Still unverified from Phase 11: Mo `.raw`, STOE geometry / time header, the 0.3062 float, a real operando series, CIF intensities beyond Si.
