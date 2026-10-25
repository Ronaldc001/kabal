# Overnight report, 2026-10-25 (Phase 10, rounds A, B, C)

Everything below was done unattended on the local machine; **nothing was pushed**, nothing was deleted except my own uncommitted
scratch files. Commits are "WIP" commits, one or more per item (full list in section 6). Rules 14 / 15 / 20 apply to this report:
numbers come from the data or from test runs of this session; visual statements cite a saved image (`test-artifacts/`, git-ignored)
or values read from the DOM by a test.

## 1. Status per item

| Item | Status | What / why |
|---|---|---|
| **A1** ☆ in Experiment adds silently | **Not reproduced** (test added) | In the code the click only opens the dialog; a panel is added only by *Add panel*. A browser test clicks the stars of three cards with two dashboards in the project and checks that the dialog opens every time and that the panel counts in the database do not change (`tests/test_visual_overnight_a.py::test_visual_a1_...`, image `a1_star_dialog.png`). If it still happens on your project, I need the exact steps (open question Q1). |
| **A2** ☆ in every expanded view | **Done** for Experiment expands and Compare; EIS workspace tabs done through 10.6 / 10.7 | The expanded Experiment view has its own ☆ (image `a2_expanded_star.png`). It found a real bug: the *Add to dashboard* dialog opened **behind** the full-screen view (z-index 1000 vs 10000); fixed (the override lived in `metadata_editor.py`; the busy overlay stays above). The dialog on top of the expanded view: `a2_expanded_star_dialog.png`. Compare has the star in its side panel for the four cycling plot types. The EIS workspace tabs Nyquist / Bode / KK / DRT (Overlay) have a star (10.6 / 10.7). |
| **A3** Edit opens the expanded view | **Done** (cycling plots); EIS panels still not editable | A single-experiment panel opens the **expanded view of its card** with its side panel, and the Update panel / Cancel box sits in that side panel (`a3_edit_expanded.png`). A multi-experiment panel (or one the Experiment view cannot show) opens the Compare plot with the banner above it. While fixing this I found that the controls set when a spec is loaded (cycles, direction, units, grid, peaks...) were not updated **in the browser** (`discard_events` keeps the browser's copy stale): now a plain assignment under the view's guard flag; a browser test checks the dQ/dV fields. |
| **A4** Expand and Present on dashboard panels | **Done** | Every panel card has *⤢ Expand* (full screen, Esc closes, ‹ › and the arrow keys move between panels, counter `n / N`); the toolbar has *▶ Present* (browser full screen, one panel per screen, ← / → wrap around, Esc leaves both). Browser tests read `document.fullscreenElement` and the counter (`a4_expand.png`, `a4_present_1.png`, `a4_present_4.png`). A key pressed while the next panel is still drawing is ignored (the busy controller allows one task). |
| **A5** Remove the One plot / Dashboard toggle and the old Compare Dashboard | **Done** | The toggle, the four-plot grid, its cards, panes, `_render_dashboard`, `set_layout_mode` and the dead tests are gone. The 10.3 equality test now compares the panel figure with the Compare **One plot** figure. The local Compare golden snapshots were rewritten **after** checking that every x / y array of the old `dash_*` snapshots appears in the new One-plot figures (the One plot has extra legend traces only; styling keys differ in `showlegend`). PRD 11.1.1 updated. Leftover (harmless): the CSS constants of the removed grid and `CompareDRTCard`'s "dash" slot. |
| **A6** Compare Expand distorted | **Done / root cause found** | (a) Compare is now laid out like the expanded Experiment plot: a 300 px side panel (chips, cycles, direction, units, plot type stacked, dQ/dV settings, shape, ☆) next to the 4:3 plot (`a5_a6_compare_dqdv.png`, `a6_resize_1903.png`). (b) The "distortion": Panel's own `resize_layout()` gives a Plotly figure an **explicit pixel width and height**, and `Plotly.Plots.resize()` returns at once for such a figure, so after the window (or the library width) changed, the figure kept the old size: it read 414 px high in a box that was 759 px high, or stayed too large and was cut. Reproduced by a test (resize 1903 → 1280 → 1903 → 1100, library collapse / open) and fixed in `app.py` (clear the explicit size before resizing). This affects every Plotly pane, not only Compare. |
| **A7** Legend clipped on the right | **Not reproduced as such; same root cause fixed** | With the real ZQ6 and T02 names ("B22 · ZQ6", "B23 · T02"), every plot type, Discharge and Both, at 1903×960 and 1280×720, no legend text crosses the plot's right edge and the legend box stays inside the plot (browser test `test_visual_a7_...`, images `a7_legend_*_{1903,1280}.png`). The clipped legend you saw is what a figure that kept a stale **larger** size looks like (A6 root cause); the resize test checks "no legend text clipped on the right" after each size change. |
| **B** 10.5b dQ/dV settings | **Done** | See section 3. The Compare default change is its own commit; the 1 vs 2 mV comparison on ZQ6 and T02 is in section 4. |
| **C 10.6** Nyquist, Bode, KK | **Partly** | Renderer, capture, stars (EIS card, workspace tabs), tests. **Not done:** Edit of EIS panels; stars for Compare's Nyquist / Bode (open question Q2). |
| **C 10.7** DRT | **Partly** | DRT **Overlay** only: cache-only render, "Not computed · Compute (≈ N s)", cancellable compute with progress, star in the workspace DRT tab. **Not done:** Cascade, Heatmap, Peak tracking; Edit. |

## 2. Fixes found on the way (not asked, but needed)

* **Dialogs above full-screen views** (A2): `#pn-Modal` z-index 1000 → 10001 in `metadata_editor.py`; busy overlay 10002 in `kabal.css`.
* **Controls loaded from a spec were stale in the browser** (A3): `spec_capture._silent` used `discard_events`, which also stops the model sync. Now a plain assignment; the views keep their handlers quiet with `_updating_view_controls` (Experiment) and a new `_applying_spec` flag (Compare).
* **Figure size after a resize** (A6 / A7), see above.
* **Compare's advanced settings card has been hidden since Phase 8g.4** (`settings_card.visible = False`): the design note 13.3(3) said "Compare keeps its advanced inputs", which was wrong. The ΔV / window / order fields therefore got a section in the side panel (`b_dqdv_fields_compare.png`); the hidden inputs stay bound to the same setting.
* **Compare's One-plot star was never refreshed** (the ★ of the plot did not follow the dashboards); `refresh_stars` now refreshes it.

## 3. Step 10.5b (shared dQ/dV settings)

* `core/analysis/dqdv.py`: one definition of the default and range (ΔV 1 mV, 0.5–10 mV; window 10 mV; order 3, 1–9); the spec schema enforces the ΔV range (test).
* Project setting in `app_meta` (`CatalogManager.get_dqdv_settings / set_dqdv_settings`; invalid stored values fall back to the defaults; kept by reopen and Compact: tests).
* `ui/dqdv_settings.py`: `DqdvSettings` (values, persistence, listeners, edit session) and `DqdvFields`. Visible and editable in the Experiment dQ/dV card, in its expanded view, in the Compare side panel; the Properties inputs are bound too (the Properties panel itself is hidden in every mode today, so they are not visible: open question Q5).
* Spec: capture writes the view's values; `EXPERIMENT_DQDV` and the dQ/dV branch of `experiment_edit_problem` removed; every single-experiment dQ/dV panel (colour by cycle) now edits in the Experiment view. Applying a spec starts a **session**: its values show in every view and are **never saved**; Update panel / Cancel / leaving for the Dashboard end it and put the project values back. The edit box says when the panel's values differ from the project's (browser-independent unit tests).
* Experiment dQ/dV figure and its cache key follow step, window and order (test: back to the first values gives the first figure from the cache).
* **Golden effect of the 1 mV default:** only the Compare dQ/dV figures differ (the grid has twice the points: e.g. 1036 → 2072 for the first trace; every differing path was under `one_dqdv` / `dQ/dV`); the Experiment snapshots and the core results are unchanged. The four local Compare snapshots were rewritten in that commit.

## 4. 1 mV vs 2 mV on ZQ6 and T02 (computed from the data)

Computed with `tests/tool_dqdv_step_comparison.py` (`uv run pytest tests/tool_dqdv_step_comparison.py -s`) on the real files in
`tests/data/local_mpr` (ZQ6 = "1-3M V2S3 Li2S", T02 = "1-8M V2S3 Li2S"), nominal capacity (mAh/V), Compare's other settings
(smoothing window 10 mV, order 3, peak prominence 0.05 of the signal span, at most 3 peaks per half-cycle), all cycles, charge and discharge.

What the numbers say (from the two summary lines the tool prints):

* Peaks that exist at both steps (same half-cycle, within 20 mV): ZQ6 20 pairs, T02 31 pairs. Largest position difference **17.0 mV** (ZQ6) and **11.0 mV** (T02); largest relative height difference **1.04 %** (ZQ6) and **0.94 %** (T02).
* Peaks without a partner at the other step: ZQ6 1, T02 7 (ZQ6 cycle 4 discharge shows 1.2711 V and 1.3211 V at 1 mV but only 1.3201 V at 2 mV; T02 cycle 4 charge has 2.3917 V at 1 mV only, cycle 5 charge 2.3944 V at 2 mV only, cycle 9 discharge −0.5961 V at 1 mV only). These are weak or edge peaks near the prominence threshold, not new features of the curve (I did not inspect the curves for this statement; it is the pattern of the table).
* The 17 mV difference of ZQ6 is a broad peak (cycle 2 charge: 1.0666 V at 1 mV, 1.0836 V at 2 mV, same height 1.366 mAh/V).

Full table (V of the peak, height in mAh/V in brackets):

**ZQ6 (B22 · ZQ6 · 2026-09-16)**

| cycle | half-cycle | peaks at 1 mV: V (height mAh/V) | peaks at 2 mV: V (height mAh/V) |
|---|---|---|---|
| 1 | charge | -0.4710 V (2.487); 1.1250 V (1.619); 2.1120 V (2.858) | -0.4710 V (2.494); 1.1250 V (1.615); 2.1110 V (2.866) |
| 1 | discharge | -0.5558 V (-5.166); -0.3628 V (-3.764); 1.2092 V (-1.323) | -0.5558 V (-5.175); -0.3638 V (-3.771); 1.2122 V (-1.321) |
| 2 | charge | -0.4734 V (2.677); 1.0666 V (1.366); 1.9516 V (3.362) | -0.4724 V (2.667); 1.0836 V (1.366); 1.9516 V (3.36) |
| 2 | discharge | -0.5579 V (-4.916); 1.2501 V (-3.139) | -0.5579 V (-4.951); 1.2401 V (-3.138) |
| 3 | charge | -0.4744 V (2.583); 1.0616 V (1.313); 1.9256 V (4.049) | -0.4724 V (2.586); 1.0616 V (1.313); 1.9276 V (4.007) |
| 3 | discharge | -0.5619 V (-4.663); 1.2621 V (-3.885) | -0.5619 V (-4.684); 1.2621 V (-3.885) |
| 4 | charge | -0.4729 V (2.542); 1.0831 V (1.255) | -0.4729 V (2.53); 1.0751 V (1.257) |
| 4 | discharge | -0.5569 V (-4.473); 1.2711 V (-3.699); 1.3211 V (-3.947) | -0.5639 V (-4.448); 1.3201 V (-3.915) |

**T02 (B23 · T02 · 2026-09-16)**

| cycle | half-cycle | peaks at 1 mV: V (height mAh/V) | peaks at 2 mV: V (height mAh/V) |
|---|---|---|---|
| 1 | charge | -0.3953 V (0.9941); 0.6307 V (1.111); 1.1087 V (1.157) | -0.3943 V (0.9868); 0.6317 V (1.108); 1.1177 V (1.154) |
| 1 | discharge | -0.5661 V (-5.94); 1.1609 V (-0.8511) | -0.5681 V (-5.935); 1.1619 V (-0.8472) |
| 2 | charge | -0.4233 V (1.469); 1.0657 V (1.061) | -0.4223 V (1.469); 1.0677 V (1.06) |
| 2 | discharge | -0.5771 V (-4.945) | -0.5761 V (-4.939) |
| 3 | charge | -0.4429 V (1.671); 1.0521 V (0.9961) | -0.4409 V (1.687); 1.0531 V (0.9973) |
| 3 | discharge | no peak | no peak |
| 4 | charge | -0.4483 V (1.785); 1.0827 V (0.9573); 2.3917 V (0.4392) | -0.4473 V (1.785); 1.0787 V (0.9553) |
| 4 | discharge | -0.5852 V (-4.404) | -0.5842 V (-4.366) |
| 5 | charge | -0.4486 V (1.775); 1.0834 V (0.9296) | -0.4496 V (1.765); 1.0584 V (0.9297); 2.3944 V (0.5179) |
| 5 | discharge | 1.2709 V (-0.6011) | 1.2679 V (-0.6001) |
| 6 | charge | -0.4596 V (1.773); 1.0834 V (0.9052); 1.7864 V (0.7883) | -0.4596 V (1.78); 1.0804 V (0.9071); 1.7844 V (0.7891) |
| 6 | discharge | 1.2949 V (-0.798) | 1.2959 V (-0.7964) |
| 7 | charge | -0.4551 V (1.703); 1.0849 V (0.8859); 1.7939 V (1.258) | -0.4571 V (1.711); 1.0849 V (0.8901); 1.7929 V (1.257) |
| 7 | discharge | 1.2999 V (-1.167) | 1.3019 V (-1.166) |
| 8 | charge | -0.4567 V (1.615); 1.0983 V (0.8666); 1.7903 V (1.818) | -0.4567 V (1.614); 1.1213 V (0.868); 1.7973 V (1.814) |
| 8 | discharge | 1.3070 V (-1.48) | 1.3060 V (-1.478) |
| 9 | charge | -0.4554 V (1.545); 1.0866 V (0.8553); 1.7936 V (2.482) | -0.4544 V (1.544); 1.0956 V (0.8547); 1.7976 V (2.481) |
| 9 | discharge | -0.5961 V (-4.179); 1.3249 V (-1.871) | 1.3359 V (-1.875) |
| 10 | discharge | 1.3513 V (-2.428) | 1.3483 V (-2.439) |

## 5. Tests

* Full non-visual suite at the end: **765 passed, 10 skipped** (`uv run pytest`, 9 min 38 s); `uv run ruff check`: all checks passed.
* Visual tests, one pytest process per group of 5, in file order (83 tests):

| Group | Tests (file::name, shortened) | Result |
|---|---|---|
| group_00 | perf_open_first_plot::open_first_plot_times; perf_step0_browser::browser_flows; perf_step0_flaky::smoke_auto_legend_placement; perf_step0_flaky::legend_vs_slow_paths; dashboard::mode_switch_empty_state_and_creating_a_dashboard | 1 passed, 4 skipped in 23.51s |
| group_01 | dashboard::grid_places_panels_by_size_and_draws_every_plot[chromium-size0]; dashboard::size_menu_picker_and_columns; dashboard::star_dialog_dashboard_and_edit_round_trip; dashboard::compare_cards_and_one_plot_have_a_star; drt::normal_card_shows_only_nyquist_and_status_line[chromium-size0] | 5 passed in 112.67s (0:01:52) |
| group_02 | drt::status_links_open_the_right_tab_esc_closes_and_last_tab_is_remembered; drt::workspace_tab_controls_inside_panel_plot_sizing_and_png_per_tab[chromium-; drt::kk_tab_residuals_summary_options_and_exclusion; drt::drt_tab_peaks_top_axis_and_criterion; drt::compare_drt_overlay | 5 passed in 68.69s (0:01:08) |
| group_03 | drt::compare_one_plot_offers_nyquist_bode_and_drt; drt::max_z_zoom_with_equal_axes_in_card_and_workspace[chromium-size0]; drt::layout_no_horizontal_scroll_square_plot_follows_library[chromium-size0]; drt::drt_lambda_manual_sensitivity_and_criterion; drt::shared_state_kk_threshold_updates_the_drt_tab | 5 passed in 90.01s (0:01:30) |
| group_04 | drt::drt_progress_on_the_overlay_and_cancel_button; drt_evolution::cascade_view[chromium-size0]; drt_evolution::heatmap_view[chromium-size0]; drt_evolution::tracking_view[chromium-size0]; drt_evolution::tracking_before_cycling_as_cycle_zero | 5 passed in 83.51s (0:01:23) |
| group_05 | drt_evolution::compare_one_plot_cascade_heatmap_and_tracking; overnight_a::a1_star_always_opens_the_dialog; overnight_a::a2_a3_star_in_expanded_view_and_edit_opens_the_expanded_view; overnight_a::a4_panel_expand; overnight_a::a4_present_one_panel_per_screen | 5 passed in 131.78s (0:02:11) |
| group_06 | overnight_a::a5_a6_compare_is_one_plot_area_with_a_side_panel; overnight_a::a7_compare_legend_fits_with_real_experiment_names[chromium-size0]; overnight_a::a6_compare_plot_fits_its_wrapper[chromium-size0]; overnight_a::a6_resizing_the_window_refits_the_compare_plot; overnight_a::b_dqdv_fields_in_experiment_card_expanded_view_and_compare | 5 passed in 193.99s (0:03:13) |
| group_07 | phase_9b3::card_follows_cycles_and_direction_and_workspace_opens_from_it; phase_9b3::workspace_filter_on_every_tab_potential_window_and_persistence; phase_9b3::cascade_labels_outside_plot_area_normalize_and_tau_crop[chromium-si; phase_9b3::compare_cascade_labels_outside_plot_areas; phase_9b3::heatmap_colour_scale_options_and_clip_note[chromium-size0] | 5 passed in 109.42s (0:01:49) |
| group_08 | phase_9b3::compare_heatmap_has_one_colour_scale_and_says_so; real_compare_timing::compare_one_plot_timing_on_real_jj6_and_r02_cold_and_cach; smoke::smoke_panels_and_dimensions; smoke::smoke_no_overlapping_text_in_data_rows; smoke::smoke_metadata_tab_shows_all_fields_for_empty_experiment | 5 passed in 84.35s (0:01:24) |
| group_09 | smoke::smoke_import_modal_dimensions; smoke::smoke_profiles_tab_renders_and_exports_vector_svg; smoke::smoke_quick_buttons_fit_and_toggles_styled; smoke::smoke_dqdv_tab_renders_peaks_and_exports_vector_svg; smoke::smoke_efficiency_tab_renders_and_exports_vector_svg | 3 failed, 2 passed in 60.08s (0:01:00) |
| group_10 | smoke::smoke_toggling_experiment_updates_traces_without_navigation; smoke::smoke_collapsing_library_increases_plot_width; smoke::smoke_experiment_mode_renders_summary_and_three_plots; smoke::smoke_experiment_mode_expand_and_restore; smoke::smoke_cycle_table_modal_shows_visible_rows | 5 passed in 38.65s |
| group_11 | smoke::smoke_edit_side_sheet_no_horizontal_overflow; smoke::smoke_plot_bounding_box_constant_across_regenerations; smoke::smoke_direction_mode_selector_in_experiment_bar; smoke::import_dialog_layout; smoke::smoke_controls_bar_and_busy_indicator | 5 passed in 44.30s |
| group_12 | smoke::smoke_busy_sequence_select_units_compare; smoke::smoke_expand_fullscreen_aspect_ratio_and_controls; smoke::smoke_experiment_view_card_headers_and_no_overlaps; smoke::smoke_compare_layout_and_sizing; smoke::smoke_view_switching_and_plot_resizing | 5 passed in 57.74s |
| group_13 | smoke::smoke_plots_region_scroll_and_no_clipping; smoke::smoke_compare_one_plot_with_one_and_three_experiments; smoke::smoke_auto_legend_placement; smoke::compare_selection_sync_and_toggle_fit; smoke::compact_then_switch_experiments_no_error_toast | 5 passed in 80.91s (0:01:20) |
| group_14 | smoke::smoke_eis_nyquist_and_compare; dashboard::grid_places_panels_by_size_and_draws_every_plot[chromium-size1]; drt::normal_card_shows_only_nyquist_and_status_line[chromium-size1]; drt::workspace_tab_controls_inside_panel_plot_sizing_and_png_per_tab[chromium-; drt::max_z_zoom_with_equal_axes_in_card_and_workspace[chromium-size1] | 5 passed in 75.23s (0:01:15) |
| group_15 | drt::layout_no_horizontal_scroll_square_plot_follows_library[chromium-size1]; drt_evolution::cascade_view[chromium-size1]; drt_evolution::heatmap_view[chromium-size1]; drt_evolution::tracking_view[chromium-size1]; overnight_a::a7_compare_legend_fits_with_real_experiment_names[chromium-size1] | 5 passed in 126.16s (0:02:06) |
| group_16 | overnight_a::a6_compare_plot_fits_its_wrapper[chromium-size1]; phase_9b3::cascade_labels_outside_plot_area_normalize_and_tau_crop[chromium-si; phase_9b3::heatmap_colour_scale_options_and_clip_note[chromium-size1] | 3 passed in 70.07s (0:01:10) |

  Group 09 had 3 failures: three Compare export smoke tests still clicked the removed *One plot* button (test code, not app code). Fixed; the three rerun alone: **3 passed**. The 4 skipped tests of group 00 are the opt-in performance benchmarks.
* New test files: `tests/test_visual_overnight_a.py` (A1–A7, B), `tests/test_dqdv_settings.py`, `tests/test_dqdv_settings_ui.py`, `tests/test_eis_dashboard.py`.
* One observation during development, not reproduced after the A6 fix: a single browser run that resized the window inside one session and then switched the Compare plot type made no progress for about ten minutes (I killed that pytest process). The same flows with the fix ran normally (resize test 3 sizes, 50 s). If the app ever freezes after a window resize, the first suspect is the resize / Panel `resize_layout` loop.

## 6. Commits (oldest first, after `0f2de80`)

* `de14023` test(10.5 A1): the star on the Experiment cards only opens the add dialog (existing / new dashboard, title, size); nothing is added by the click, thre…
* `1f55d23` feat(10.5 A2/A3): star in the expanded Experiment view; Edit of a dashboard panel opens the expanded view of its card with an Update panel / Cancel bo…
* `0f87ee4` feat(10.5 A4): dashboard panels get Expand (full screen, Esc closes, arrows move) and the toolbar a Present mode (browser full screen, one panel per s…
* `6660f09` refactor(10.5 A5): Compare is one plot area; the One plot | Dashboard toggle and the four-plot Compare Dashboard are removed (Dashboard v1 replaces it…
* `54e8070` feat(10.5 A6): Compare is laid out like the expanded Experiment plot: a side panel with the chips and controls (cycles, direction, units, plot type st…
* `86eb7ee` fix(10.5 A6/A7): a figure keeps the size Panel gave it when the window or the library width changes (Plots.resize returns at once for a figure with an…
* `ce527a5` test(10.5 A5): browser test of the one-plot-area Compare with its side panel (no layout toggle, no four-plot layout) (WIP)
* `6dbdcef` feat(10.5b): Compare dQ/dV default step 2 mV -> 1 mV (PRD 9.2: default 1 mV), also the default of the spec schema and of the cycling inputs; only the …
* `168fc41` feat(10.5b): dQ/dV settings backend - one constant for the default and the range (core/analysis/dqdv.py, used by the spec schema, the project setting …
* `44b51db` feat(10.5b): dQ/dV settings in the views - DqdvSettings (one value per project, saved to the project, shown in every view, edit sessions that never re…
* `d70e0e1` feat(10.6): Nyquist, Bode and Lin-KK panels - spectra selection by the workspace filter (filter, then All / One / Pick) or by the compact card's rule …
* `8f122da` feat(10.7): DRT overlay panels, cache only - opening a dashboard never runs the DRT engine; a panel without cached results says 'Not computed' and off…
* `8677ed7` test(10.7): the 'not available yet' checks use a DRT view that has no renderer yet (cascade) (WIP)
* `b688518` test: three Compare export smoke tests no longer click the removed One plot toggle (WIP)

## 7. Open questions (nothing was decided on these)

* **Q1 (A1).** Which exact steps produce a silent add on your project? In the code and in the browser test the click only opens the dialog. If the dialog opened but you did not notice it (it opens at the left of the window), tell me and I will move / mark it better.
* **Q2 (10.6, data selection).** The spec has `spectra.by = "cycles"` for "spectra follow the cycles / direction". The **Experiment card** and **Compare** select spectra by *different* rules (the card: spectra *adjacent to* the selected cycles in the selected direction, by their labels; Compare: the spectra whose own cycle number is among the selected cycles, with the first spectrum as a fallback). I implemented only the card's rule and therefore do **not** offer ☆ for Compare's Nyquist / Bode. Which rule should `by = "cycles"` mean, or should the spec get a second value?
* **Q3 (10.7).** The initial "seconds per spectrum" for the *Compute (≈ N s)* estimate is **1.3 s**, the middle of the 1.2–1.4 s of Step 0 (the design only says "initial value the Step 0 measurement"). It is replaced progressively by the mean of what the project's computations really took (including the second, common-λ pass). OK, or another initial value?
* **Q4 (10.6 / 10.7 scope).** Edit for EIS and DRT panels (needs loading spectra selection, KK and DRT options into the workspace state), and the Cascade, Heatmap and Peak-tracking panels, were not done: each needs the evolution controls' display state (`EvolutionControls.display_state()` in the design) and a decision about how a panel without a cache shows several experiments.
* **Q5.** The Properties panel is hidden in every mode; its dQ/dV inputs are bound to the project setting but cannot be seen. Remove them, or show the panel again?
* **Q6.** The Compare golden snapshots, the old `dash_*` ones, no longer exist; the new ones (`one_*` keys, local and git-ignored) were written after a data check but are only as old as this round. Regenerate with `KABAL_GOLDEN=write uv run pytest tests/test_golden_9d1.py tests/test_golden_smoke_9d1.py -k compare`.
* **Q7.** Present mode asks the browser for full screen from the button's own click (a browser only allows it from a user gesture). It works in headless Chromium (tested); I did not test other browsers.
