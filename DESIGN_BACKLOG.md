# DESIGN_BACKLOG.md — Visual & UX Backlog for Phase 8 Polish

This document tracks visual, styling, and UX improvements identified during Phase 4 manual reviews to be addressed during **Phase 8 (Polish and export)**.

---

## 1. Typography & Font Loading
- [ ] **IBM Plex font loading**: IBM Plex Sans and IBM Plex Mono do not seem to load properly in the browser (UI falls back to default system font). Verify the `@import` / Google Fonts CSS links and font-family declarations across all Panel templates and components.
- [ ] **Type hierarchy & scale**: Helper texts are disproportionately small (e.g. "Ready to display", Danger Zone description) when placed next to large widget labels. Establish a consistent, cohesive type scale for headers, field labels, values (monospace), and helper/status subtext.

## 2. Layout & Spacing
- [ ] **Duplicated headings**: Remove redundant section vs card titles:
  - "Notes" section heading followed immediately by "Experiment Notes" input label.
  - "Files" section heading followed immediately by "Linked Files (N)" card title.
- [ ] **Orphan helper texts**: Helper and status texts (e.g. "Optional", "Cell nominal capacity basis") can appear separated or misaligned with their respective inputs. Ensure tight, unified grouping inside each field container.
- [ ] **Input width ergonomics**: "Cell Role" dropdown spans full width; short inputs and selectors should use compact, proportional widths rather than stretching across the entire column.

## 3. Data Panel & Navigation
- [ ] **Data panel row structure**: Comparison checkbox is rendered outside the row container; integrate it directly inside the clickable experiment row card.
- [ ] **Missing start date formatting**: Experiments without a detected start date currently render as `"— ·"`; format cleanly without trailing separator when date is missing.
- [ ] **Manual merge of two experiments**: Manual merge of two experiments, for files whose descriptions differ only by a typo.

## 4. Header & Component Styling
- [ ] **Header actions visual weight**: Header action buttons ("New Project", "Open Project", "Save Copy...", "Import Files...", "Import Folder...") currently look like plain text; style them with recognizable button borders, hover states, and clear clickable affordances.

## 5. Plots & Visualization
- [ ] **Plotly modebar overlap**: The "— Charge - - Discharge" style key overlaps the Plotly modebar in profile plots. Position or pad the style key annotation / modebar cleanly.
- [ ] **Colorbar title clipping**: The cycle colorbar title is clipped on the right ("Cy…") due to right margin constraints; allocate sufficient right margin and title offset.

## 6. Performance
- [ ] **Performance: build Plotly figures as plain dicts (or skip validation)** — cProfile shows ~0.72 s of 1.38 s in Plotly property validation/deepcopy for B23 · T02. Re-profile a warm second call first (0.43 s of the first call was one-time imports).

## 7. EIS / Spectroscopy
- [ ] **EIS/PEIS import: Nyquist/Bode plots, later DRT**

## 8. Storage & Timeseries Format
- [ ] **Parquet+zstd timeseries storage**:
  Benchmarked during Phase 8h optimization on a real 6-experiment project (`dump3_copy.batdb` with 698,042 rows):
  - **Storage footprint comparison**:
    - Original v5 database: 287,584,256 bytes (274.26 MB)
    - DuckDB v6 with ART index (`idx_timeseries_dataset_id`): 20,459,520 bytes (19.51 MB, 78 blocks)
    - DuckDB v6 without ART index (ordered storage only): 11,808,768 bytes (11.26 MB, 45 blocks, 95.89% overall reduction)
    - DuckDB `timeseries` pure data blocks: 10,747,904 bytes (41 blocks, 10.25 MiB)
    - Parquet (zstd level 3): 7,163,685 bytes (6.83 MB)
    - Parquet (zstd level 9): 6,989,835 bytes (6.67 MB)
    - Parquet (zstd level 19): 5,498,507 bytes (5.24 MB)
    - Parquet (zstd level 9 + delta-encoded integer microseconds): 5,633,688 bytes (5.37 MB)
  - **ART Index vs Ordered Storage Benchmark**:
    - With ART index: 1 Exp Read 91.73 ms (Total 259.53 ms) | 3 Exp Read 228.38 ms (Total 683.80 ms)
    - Without ART index (Zone maps): 1 Exp Read 53.85 ms (Total 170.47 ms) | 3 Exp Read 160.95 ms (Total 520.24 ms)
    - **Speedup**: Read time is 29.5% - 41.3% faster without the ART index, because DuckDB zone-map skipping on ordered storage avoids ART tree traversal and random pointer lookups.
    - **Space Saved**: Dropping the ART index reduced the database file by 8,650,752 bytes (-42.28%), shrinking the file from 19.51 MB to 11.26 MB (free blocks = 0).
  - **Load performance breakdown (read / merge / derive)**:
    - 1 Experiment (EXP-0003, ~116k-122k rows):
      - DuckDB v6 (no index): Read 53.85 ms | Merge 10.27 ms | Derive 106.36 ms | Total 170.47 ms
      - Parquet zstd-9: Read 58.24 ms | Merge 9.64 ms | Derive 90.63 ms | Total 158.52 ms
    - 3 Experiments (Compare: EXP-0003, EXP-0004, EXP-0005, ~350k-366k rows):
      - DuckDB v6 (no index): Read 160.95 ms | Merge 31.39 ms | Derive 327.90 ms | Total 520.24 ms
      - Parquet zstd-9: Read 175.47 ms | Merge 30.17 ms | Derive 286.82 ms | Total 492.46 ms
  - **Conclusion & Status**:
    - **Row Count Note**: The Parquet benchmark scanned raw member rows directly (`WHERE dataset_id IN (...)`, 121,682 rows for EXP-0003 and 366,400 rows for 3 experiments), whereas DuckDB's unified experiment query dynamic merge on read deduplicates boundary points across sequential member files (producing 115,921 and 349,117 unified points respectively).
    - **Decision**: Parquet timeseries storage is **deferred**. DuckDB v6 (without ART index, using physical float32 V/I and zone-map filter skipping on ordered storage) matches Parquet load speed (170 ms vs 158 ms) while bringing project size to 11.26 MB (within ~1 MB of raw table data) and maintaining strict ACID transactions and single-file portable `.batdb` project integrity without managing external sidecar files.

## 9. Cyclic voltammetry
- [ ] **Cyclic voltammetry (CV) card** — will occupy the right half of the EIS row in the Experiment view; CV workspace with tabs like EIS (to be designed). Until then the right half of that row stays empty (no placeholder); the EIS card keeps its half width.

## 10. Known intermittent test (revisit in Phase 10 — Dashboard redesign)
- [ ] `tests/test_visual_smoke.py::test_visual_smoke_auto_legend_placement` fails intermittently with `Legend overlaps line curve point at (560, 808)` on a standard Compare Dashboard card. Measured alone (2026-10-23): with the plot-size probe active 3 of 5 and 1 of 10 runs failed; with the probe's polling disabled 1 of 6 and 2 of 10 failed; one failure in 4 runs of a 4-test group and one in 3 group runs. Not caused by the probe or by EIS/DRT; cause not found. Revisit when the Dashboard is redesigned (Phase 10); until then it is a known intermittent failure, not a regression.
- Update 2026-10-23 (after Phase 9b.2): failed once in the full visual run (group of 5, same point `(560, 808)`, Compare Dashboard card) and 1 of 3 runs alone; the probe is event-driven since the cleanup after 9c.

## 11. Import: group files into one experiment by EC-Lab filename root
- [ ] **Group files into one experiment by EC-Lab filename root.** EC-Lab appends `_NN_TECHNIQUE` (2-digit step + technique, e.g. OCV, PEIS, GCPL, MB, BCD, CV) and optionally `_Cnn` (channel). Root = name minus that suffix; if the name contains `__`, the root ends there (user convention, e.g. `ZQ6__02_PEIS_C13`). Group same root + same folder; confirm with consecutive start/end times and same channel when available; on conflict do not merge and warn. The import dialog shows the proposed grouping with manual split/merge. The root is used only for grouping, never parsed for metadata (GEMINI.md rule 18). Example currently split: `15072026_LFPBN-2_200DipsLGPS_PelletSE_LI-3p05V_2p1mgLFP_0{1..5}_{OCV,PEIS,PEIS,OCV,BCD}.mpr`.
- Update 2026-11-04 (Phase 12a): the root is now read for `_NN_TECH` suffixes **without** a channel too (`_01_BCD`, only known EC-Lab tags) and for `_PEISFINAL`; members of one root are ordered by NN; the import dialog shows a *Rate series* block with *Assemble these N files into one experiment* for files of one root at different currents (untick = one experiment per file). Still open: manual split / merge of arbitrary groups, and a consecutive-time check before grouping.
- Update 2026-10-24 (Phase 9d.1 step 8): the legend test is **not** intermittent by nature, it hides a real overlap. With the shared wait helper (`tests/visual_wait.py`: busy start, busy end, Plotly quiet) the check always sees the settled Compare Dashboard, and it then fails every time (8 of 8 standalone runs, message `Legend overlaps line curve point at (560, 808)`), on the code of the commit before Phase 9d.1 too (3 of 3 runs at `6e00b60`). The Capacity & CE card of the smoke app (traces: `Discharge`, `CE`, `B25 · ZQ3` only: XCL08 has no cycle summary) puts its legend at top left (`x 0.01, y 0.99`), where the capacity curve passes. The figures of that view are identical before and after 9d.1 (golden snapshot of the smoke data). The old pattern (`wait_for_timeout(300)` + `not busy`) let the check run before the plot was drawn (no `.legend` element: the plot is skipped), so it passed or failed depending on timing; every speed-up of the app made it fail more often (1 of 3 runs after the cycle-summary cache, 3 of 3 after the vectorised mask). To fix in Phase 10: the auto legend placement of the efficiency plot must avoid the curves (or the test must exempt it).

- **Resolved 2026-10-24 (after Phase 9d.1):** the Capacity & CE legend overlap was a size-estimate error, not a y2 problem. `choose_legend_placement` now takes the real layout margins and card size, tests each axis in its own normalised coordinates (CE on y2) and tests the segments between points; the legend test passed 3 of 3 runs alone and in the group of 5 (full group run: 61 of 62 visual tests passed, the failure being the clipping test below). The clipping test `test_visual_smoke_plots_region_scroll_and_no_clipping` had the same wait race and now uses `visual_wait.idle` (5 of 5 passes, about 44 s of its 60 s limit).

## 12. Phase 9d leftovers (performance)
Measurements below are live (Chromium + server, real ZQ6 / T02 / XCL08, seconds from the click, `tests/test_perf_open_first_plot.py`, opt-in with `KABAL_PERF=1`), taken while another app instance was running on the machine, so absolute values are noisy (run to run about 15 %).
- [ ] **Experiment open is still 3.6-4.0 s live for ZQ6 and T02 (target < 2 s).** After Phase 9d.1 plus the deferred EIS card, the first cycling plot is visible at 3.6-3.7 s (ZQ6) and 4.0-5.6 s (T02), 2.6-3.1 s (XCL08), 2.3-4.0 s (ZQ6 again). The server block "Opening experiment" itself is 2.8-3.4 s (ZQ6), 3.0-4.7 s (T02), 1.7-2.2 s (XCL08), 1.5-2.8 s (ZQ6 again).
- [ ] **Summary card, legacy-tab updates and session save are still in the main (overlay) task.** `ExperimentView.refresh` renders the summary card and the cycling plots; `_on_item_inspected` then updates the legacy views / Data tab (`_legacy_update`) and saves the session, all before the overlay ends. In the live traces the first cycling plot was drawn 0.9-1.7 s before the overlay was gone (ZQ6 baseline: drawn at 2.2-2.6 s, overlay gone at 3.6-4.3 s). Next step: move them (and the other non-visible work) into the same deferred follow-up task as the EIS card (`BusyController.run_after_busy`), and re-measure with `test_perf_open_first_plot.py`.
- [ ] **Two extra "Fitting plot…" redraws on opening XCL08 and on re-opening ZQ6 (about 0.25 s each).** The Nyquist plot-size probe alternates between two inner sizes (561 x 541 and 631 x 637 were read in a debug run) depending on the experiment's figure, so each open triggers `_on_plot_size` redraws; with the EIS card deferred they now run after the overlay instead of under it. Time to fully idle is therefore about the same or up to about 1 s later than before the deferral for T02 and repeat opens, even though the first plot is visible 1.0-1.8 s sooner on first opens. Options: make the card Nyquist inner area independent of tick-label widths (fixed plot margins), or skip the redraw when only the range, not the pixel size, would change.
- [ ] **Light figures (float32 / rounded x-y, no per-point `customdata` in profile and dQ/dV traces).** Not started. Baseline from Phase 9d Step 0: 2.3-5 MB over the websocket per open, 30-110 ms serialisation per figure, browser rendering 0.2-0.6 s per action; measure first (expected gain not verified).
- [ ] **DRT background precompute / parallel compute.** Decision 2026-10-24: DRT stays computed live on demand; Phase 9d.1 added progress ("Computing DRT… n of N spectra"), a watchdog that restarts per finished spectrum, and a Cancel button. Cold compute measured in Step 0: 33-37 s for 19 spectra.

## 13. XRD follow-ups
- [ ] **Persist per-scan Peaks settings (prominence, min distance, k) so measured references and phase evolution reuse the user's fit instead of defaults.** Today they use the Peaks-tab starting values (2 %, 0.2°, k = 3) plus the chosen data version (see `docs/run_report_consolidation.md`).

## 14. Metadata
- [ ] **Optional Control tag (yes / no) for control cells.** Added 2026-11-01 (review round 3). Words such as `CTRL_FOR` stay only in the verbatim description (not parsed into a field). The analyses already read `cell_role` (`active` / `control`, e.g. `core/analysis/profiles.py`, `core/analysis/dqdv.py`); how the tag maps to it is to be designed.

## 15. Visual tests
- [ ] **The pytest process still grows by roughly 30-40 MB per visual test** with the `visual_isolation` cleanup on (cause not found; measured with `KABAL_MEM_REPORT`, see `docs/run_report_review_round.md`, review round 3, step 4). Until fixed, run the visual suite in groups of two files.
- [ ] **pytest process grows to ~3.5 GB over a long run: find which fixtures keep apps/figures/DB connections alive.** Seen 2026-11-15 (Phase 14a): a run of 70 listed test files (the visual ones deselected) and one of 56 non-visual files were killed for low memory with the pytest process at 3.3 GB and 3.5 GB (runs of 52 files finished). Until fixed, full runs go through `tools/run_tests.ps1` (small chunks, one process each).
- [ ] **test_visual_smoke: one intermittent failure in full-file runs** (not reproducible alone; idle-wait fix `b466520` not proven). Next time: run 3× with separate logs to identify the test. Seen 2026-11-15: 1 failed + 28 passed, then 29 passed, in two full runs after the fix. Seen again 2026-11-15 (Phase 14a runs), a different test each time: `test_visual_smoke_import_modal_dimensions` (#4: the modal was visible, then had no bounding box; 1 failed + 28 passed; it passed 3 of 3 alone), then `test_visual_smoke_busy_sequence_select_units_compare` (#19, the run was stopped for low memory before pytest printed the message; name from the collection order). **Split 2026-11-16** into `test_visual_smoke_import_library.py` (7 tests), `test_visual_smoke_experiment_compare.py` (14) and `test_visual_smoke_busy_overlay.py` (8), shared code in `tests/visual_smoke_common.py`; each run 3 times with `tools/run_tests.ps1 -Visual -Only`: busy_overlay 3 of 3 runs green (24/24 tests); import_library 1 of 3 (19/21: `panels_and_dimensions` Page.goto 10 s timeout, `import_modal_dimensions` bounding box None); experiment_compare 1 of 3 (run 2: 10/14, four Page.goto 10 s timeouts on the first tests; run 3: 13 passed, then the 60 s pytest-timeout in `eis_nyquist_and_compare` while the Nyquist plot was rendering, which ends the process without a summary). Most failures are the first `page.goto` (10 s) on a freshly started app server: every split file now starts its own server, so each pays the cold start the single file paid once. Candidate fix: warm the server up in `serve_smoke_app` (one request with a long timeout) before the first test. **Warm-up built 2026-11-16** (`visual_smoke_common.warm_up`: the first page loaded once in its own browser context and waited to idle before the first test; first-page / navigation timeout 30 s, `FIRST_PAGE_TIMEOUT_MS`). Each file 3 times again (free memory 4975–5128 MB before every run): busy_overlay 3 of 3 runs green (24/24); import_library 2 of 3 (20/21: `import_modal_dimensions` bounding box None right after the modal was visible, the old flake); experiment_compare 2 of 3 (41/42: `compare_selection_sync_and_toggle_fit`, the Library checkbox read once right after the chip ✕, before it re-rendered). **No first-page timeout in any of the 9 runs** (0 `Page.goto: Timeout` in the logs). Left: the two flakes above read the DOM once instead of waiting for the expected state (`expect(...).to_have_*` / a bounding-box poll would fix them). **Fixed 2026-11-16:** `import_modal_dimensions` polls the bounding box (10 s deadline); `compare_selection_sync_and_toggle_fit` waits for the checkbox states. That first fix still failed 2 of 3 runs with row 0 checked after 10 s: the chips follow the selection order, not the Library order, so the first chip is not always row 0. The test now requires exactly one of the two rows unchecked after the ✕ and re-checks that one. Each file 3 times after the fixes (free memory 7197–7696 MB): import_library 3 of 3 (21/21); experiment_compare 3 of 3 (42/42).
- [ ] **`test_figure_templates_storage.py::test_create_starts_from_kabal_screen_with_a_unique_name` is order-dependent.** Seen 2026-11-16
  (full run, chunk 3; it passed 5 of 5 alone). `project_templates` orders by `created_at, template_id`. Two templates created in the
  same timestamp tick are ordered by their random ids, so the expected `[a, b]` can come back as `[b, a]`. Candidate fix: a creation
  counter, or the test sorting by name.
