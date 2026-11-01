# Review round: Compare regression, Library action bar, metadata, scan state, potential scale, schema v12

Commits (none pushed): `5f77834` Compare picker regression · `2b5d9f2` schema v12 · `40207f9` Library action bar · `d9c822f` + `b80ee68` metadata editor ·
`240d957` scan state in Experiment · `74fe015` potential scale · `704c33d` scan list layout + step 7 screenshot test.

## Step 1 (batch parsing): no code change, open question
`parse_xrd_filename` takes a batch only from a token `B\d+`. `2026_10_05_V2S3-Li2S_1-1M_MIX_RC` has tokens `2026, 10, 05, V2S3, Li2S, 1, 1M, MIX, RC`;
none is a batch token, so "No batch" is the documented behaviour, not a bug. Reading a batch from this name would be guessing (GEMINI rules 4, 10, 18).
"Re-read filename metadata" already exists (xrd_view); the new Library "Assign batch…" sets the batch of many scans at once.
**Needs your decision:** which part of such a name is the batch (if any)?

## Step 8 (test runs): incomplete, stopped on browser crashes
* Non-visual suite (after step 5): 1074 passed, 11 skipped, 140 deselected (visual).
* Visual group 1 (dashboard, drt, drt_evolution, expand_parity, library_resize): 52 passed.
* Visual group 2 (overnight_a, phase_9b3, phase_evolution_fixture, real_compare_timing, reference_scale): 19 passed, 10 errors, **all** `BrowserContext.new_page:
  Target crashed` at test setup (browser died, no assertion failed): phase_9b3 x2, phase_evolution_fixture, real_compare_timing, reference_scale x2, overnight_a x3.
  The two reference_scale tests passed when run alone earlier in this session.
* Visual group 3 (smoke, step7_screens, ux3, ux4, xrd) was stopped mid-run; group 4 (xrd_consolidation, xrd_ux, xrd_ux2) was not run in the group run.
  The new / changed tests of this round (ux2 action bar, scan list, stays-inside, mixed selection; step7 screens; the SOC test in test_visual_xrd) passed when run alone.
**Gaps to run next, in groups of 2-3 files:** the 10 errored tests above; group 3 and group 4 files.

## Second round (this file's follow-up)
Commits: `42d93ca` batch (3 sources) · `391b0fb` plot-button highlight · `fdc09f5` one-row Actions menu · `40e7afe` chip in the header row · `e42e78b` cascade width · `e2bba8c` batch spellings + screenshots.
Batch rule: manual > `B<number>` token > suggestion from the material text after the date (see docs/phase_11_xrd_design.md, 11f).
The four "real names" were not all given: the 10-05 name is the one in the PRD/design docs; `PSD7004_..._LPSCL_RC` and the B21 name come from the test data; the 10-27 name was
truncated in the request, so `2026_10_27_LPSCL_3-4mSc_RC` in the tests is an assumed ending.

Visual runs (groups of 3 files, one pytest process each, 10 s pause, free memory 6.4-6.7 GB before every group, no crash):
* the 10 errored tests of the first run + overnight_a/phase_9b3/phase_evolution_fixture nodes: 7 passed
* real_compare_timing + reference_scale + ux3: 10 passed
* smoke + ux4 + xrd: 37 passed, 1 failed (smoke metadata tab: the action bar's hidden batch editor had a "Batch" label that the test's locator hit first; label removed, test passes)
* xrd_consolidation + xrd_ux + xrd_ux2: 15 passed
Not re-run after this round's changes: dashboard, drt, drt_evolution, expand_parity, library_resize (52 passed before the round).

# Run of 2026-10-31: composition, state / reaction path, Library layout, UI style, star (commits, none pushed)

`240cd02` composition (schema v13) · `ad2dccd` state, cycle, reaction path · `023db51` Library flex column · `a7d8718` dashboard button · `2490c6e` XRD card + style guide · plus the test / report commit after it.
Design notes and defaults: `docs/phase_11_xrd_design.md` sections 11g.1-11g.4; style guide: `docs/ui_style.md`.

## Changes that contradict earlier rules (done on your request)
* GEMINI rule 18 and PRD 6.2 / 7.4 said file names are never interpreted. They now allow composition, state, cycle and a `0p05C` token (amber until confirmed; the C-rate is only
  metadata `experiments.filename_c_rate`, never used in a calculation). Both files were edited. The material-based batch suggestion was removed.
* The Library "Confirm suggested batches" action is now "Confirm batches from file names".

## Step 7: test runs
* Non-visual suite: 1104 passed, 11 skipped, 152 deselected (visual). 1 failure (`test_migration_v12` asserted schema == 12; fixed to 13, passes) and 9 errors
  (`fixture 'caplog' not found`, caused by my own `-p no:logging` flag, not by the code; the three files pass when run normally: 12 passed).
* **Visual suite: NOT run as groups.** The first group (dashboard, drt, drt_evolution) was started with 4.83 GB free; Claude Code then stopped the run because the system was
  critically low on memory. Nothing was restarted. Results of that group are unknown.
* Visual tests that were run alone earlier in this session and passed: `test_visual_library_layout` (1), `test_visual_xrd_card` (3), `test_visual_step7_screens -k composition` (1).
* Visual tests edited but **not re-run**: `test_visual_xrd_ux2` (scan list now a dropdown + cycle), `test_visual_xrd` (Window label), `test_visual_xrd_ux` (one star in the title),
  `test_visual_dashboard` / `test_visual_overnight_a` (star text; `test_visual_dashboard` also asserts the star sits clear of Expand: the star is now wider, so this may fail).
  Everything else in the 20 visual files is unverified after the style change (global segmented-control fill, star size, Library layout).
**To run next, when memory allows, in groups of 2-3 files:** all 20 visual files, starting with dashboard, xrd_ux2, xrd, xrd_ux, overnight_a.

## Screenshots (1280 x 720; viewed in this session)
`test-artifacts/step6_xrd_card_before.png` (built from commit 023db51 in a git worktree under the git-ignored `scratch/before_wt`, which I created and left in place),
`step6_xrd_card_after.png`, `step6_star_in_dashboard.png`, `step6_library_by_composition.png`, `step6_library_filters_open.png`.

# Review round 3 (2026-11-01): generic composition, Full screen, compact headers, visual-test memory, full visual run

Non-visual suite at the end: 1150 passed, 11 skipped, 159 deselected (visual); ruff clean.

Commits (none pushed): `bc6ef57` generic composition · `8cb1b6b` dashboard "⛶ Full screen" · `a8313e9` one-line card headers · `6c48ed2` visual-test cleanup + memory
recorder · `d15a3ce` EIS footer + drt tests · then test updates for the round-2 cards (`overnight_a`, `step7_screens`, `smoke`).

## Step 1: generic composition (`core/filename_tokens.parse_material`)
Formulas only from element symbols with a digit; project dictionary (seeded LFP, NMC, NCM, LCO, LTO, LPSCl, LGPS, LPS; Project ▾ Composition dictionary…; learns the unknown parts
of a confirmed or typed composition); composite with `-`; ratio `1-1M` or `only`; adjacent formulas split (`V2S3Li2S` -> `V2S3-Li2S`). Results of the names in the brief
(unit tests): `…CTRL_FOR_1-1M-V2S3-Li2S_0p05C` -> `1-1M V2S3-Li2S` + description `CTRL for`; `…_1-3M_TiS2-Li2S_…` -> `1-3M TiS2-Li2S`; `…_V2S3_only_…` ->
`V2S3 only`; `…_LFP_0p1C_…` -> `LFP`; no material -> empty (amber "not detected"); the XRD name -> `1-1M V2S3-Li2S`.
**Decided (2026-11-01):** the description is returned by the parser but not stored separately: it is already in the verbatim `experiments.description`. Backlog
items added: an optional Control tag for control cells (`DESIGN_BACKLOG.md` §14) and the visual-test memory growth (§15).

## Step 4: visual-test memory
* One browser per session (pytest-playwright `browser` is session-scoped; no test launches its own: checked with grep); context and page are closed per test by pytest-playwright.
* New autouse fixture `visual_isolation` (conftest): after every visual test it stops the Panel servers the test started, closes the database of every KabalApp it created,
  clears the figure cache and Panel caches and collects garbage. `KABAL_NO_LEAK_FIX=1` turns it off.
* `KABAL_MEM_REPORT=<csv>` records, at the start and end of each test, the pytest process working set (current, peak) and the summed working set of its child
  processes (Playwright driver + Chromium) (`tests/visual_memory.py`, ctypes + PowerShell, no new dependency). Files in `test-artifacts/mem/`.
* Before / after (one pytest process per file, MB at the end of the file): `xrd_card` 465 -> 404 (peak 465 -> 419), `card_uniform` 484 -> 407 (peak 484 -> 461).
  Browser processes stayed flat at 309-320 MB (5 processes) in both. **Not eliminated:** the pytest process still grows by roughly 30-40 MB per test with the cleanup on;
  the cause was not found in this round.
* Peak per file in the step-5 run (MB; one pytest process per GROUP of two files, so the second file of a group includes what the first left): expand_parity 1762 (after drt),
  overnight_a 1100, ux3 1100 (after overnight_a), drt 1061, xrd_ux2 866, dashboard 827, phase_9b3 762, drt_evolution 719, xrd 660, card_uniform 592,
  real_compare_timing 548, smoke 536, xrd_consolidation 534, step7_screens 427, xrd_ux 373, reference_scale 359, library_resize 347, ux4 335, library_layout 270,
  phase_evolution_fixture 253. Browser processes: 307-350 MB throughout.

## Step 5: visual run (groups of 2, 10 s pauses, free memory 2.64-6.75 GB before each group, never below 2 GB)
| group | files | result |
|---|---|---|
| g1 | dashboard, xrd_ux2 | 16 passed |
| g2 | xrd_ux, xrd | 10 passed |
| g3 | drt, expand_parity | 33 passed, 4 failed -> fixed (see below), the 4 pass |
| g4 | overnight_a, ux3 | 22 passed, 1 failed -> fixed, passes |
| g5 | ux4, step7_screens | 4 passed, 1 failed -> fixed, passes |
| g6 | library_layout, library_resize | 2 passed |
| g7 | reference_scale, phase_9b3 | 11 passed |
| g8 | phase_evolution_fixture, real_compare_timing | 2 passed |
| g9 | drt_evolution, xrd_consolidation | 10 passed |
| g10 | smoke, card_uniform | 32 passed, 2 failed -> fixed, the 2 pass |
| earlier in this round | xrd_card (5), card_uniform headers (2) | passed |

All failures were tests that still described the cards before round 2 (status beside Analyze, a square Nyquist box, dQ/dV fields on the card, the scan list on the XRD
card, plots blocked without active mass). One was a real layout defect: at 1280 px the EIS footer wrapped KK and DRT onto two lines; the footer is now two lines (what is
shown, then KK · DRT). The fixed tests were re-run alone (not the whole group again).
