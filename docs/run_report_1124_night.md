# Night run 1124 (branch `night-1124`): Diagnose residual, group headers, test suite, export parity

All commits are local WIP on `night-1124`, not pushed; `main` and the `presentacion` tags are untouched.

## Part 1: XPS "Diagnose residual" (built; advisory only)

* Design: `docs/xps_model_search_design.md` (section 1 = this feature as built; section 2 = the later full model search, not built).
* Core: `src/kabal/core/xps/diagnose.py`. Store: `XpsStore.diagnose_residual / apply_diagnosis / diagnosis_snapshot /
  restore_diagnosis` (`subtracted` and `fit_data` take an optional background spec for fix e; nothing is stored by diagnosing).
  UI: `src/kabal/ui/xps_diagnose.py`, button **Diagnose residual** beside the Fit quality card of step ③, list under it in the side
  panel (no text inside any plot; the mini previews are SVG without text, checked in the browser: 0 `<text>` nodes).
* Structured residual: smoothed z = r/σ beyond ±2σ over at least the smallest FWHM; runs closer than 2 widths form one feature:
  bump / excess / S / W–M (a run 2.5× higher than every run of the other sign makes it a bump / excess).
* Fixes, each fitted weighted on a copy with the same constraints: (a) library state of the region's lines and the ticked elements
  (default: the elements in the model) within ±1 eV of a feature, centre ±0.3 eV; (b) free FWHM (project limits); (c) LA;
  (d) centre ±0.6 eV; (e) Shirley range re-detected (only when typed) / Tougaard.
* Ranking by ΔBIC versus the current model refitted; shown: ΔBIC, χ²/dof, Abbe, "✓ structure gone" (at the feature(s) the option
  was made for), "equally supported by the data" within ΔBIC 2. Left out, with the reason: failed fit, ΔBIC > −2, a new / changed
  component not significant or at a limit, a background that cannot be computed or whose χ²/dof is not lower. Background options
  are never ranked by ΔBIC (other data).
* Apply replaces the fit (and the background for e); Undo: the 5-s toast and a button that stays in the panel while the applied fit
  is shown. The list disappears when the region or the fit changes; the button is disabled without a current fit.
* Tests: `tests/test_xps_diagnose.py` (synthetic Poisson spectra: (a) missing component → "Add C-O" first, ΔBIC < −10, structure
  gone; (b) FWHM locked too narrow → "Free the FWHM" first; (c) LA-shaped peak → "LA" first; the input model unchanged in all;
  no structure → nothing proposed; element filter; background rules), `tests/test_xps_diagnose_ui.py` (nothing stored before
  Apply, Apply = the option's fit, Undo restores fit and background, list hidden after an edit),
  `tests/test_visual_xps_diagnose.py`, `tests/test_visual_xps_diagnose_real.py` (local only). All pass.

**Synthetic case in the app** (mixed O 1s + V 2p window seeded without OH; values read in the browser,
`test-artifacts/xps_diag_values.txt`): features 517.20 eV bump (61.3σ), 524.70 eV bump (32.0σ), 532.00 eV W/M (43.6σ). Options:
1. Add OH (O 1s, 531.8 eV), ΔBIC −25595.4, χ²/dof 190.52, ✓ structure gone; 2. LA for Lattice O, ΔBIC −13094.3, structure remains.
Left out: free FWHM (Lattice O at its centre limit), centre ±0.6 (ΔBIC +0.0), Shirley re-detected (χ²/dof 313.65 vs 267.33),
Tougaard (cannot be computed). The V 2p bumps get no library option because V is not ticked by default (no V component in the
model). Apply added OH to the table. Screenshots: `test-artifacts/xps_diag_before.png`, `xps_diag_list.png`,
`xps_diag_card_with_list.png`, `xps_diag_applied.png`.

**Your real W-shaped residual**: your `.batdb` projects are outside the repository and reading them was not allowed, so this used
your gitignored spectrum `tests/data/xps/Ronal_01_155_3_B21_prist_01.spe` in a fresh project (no chemical-state library), C 1s
after Detect peaks (3 components, χ²/dof 9.03). A scan of all real `.spe` files with Detect peaks found W shapes in 155 C 1s,
155 O 1s and 162 O 1s. Diagnose on 155 C 1s: W/M shape at 284.50 eV (283.40–290.70, 6.2σ); **nothing proposed**: free FWHM
and centre ±0.6 give ΔBIC ≈ 0, LA ends with C 1s #3 at its FWHM limit, Tougaard χ²/dof 14.64 vs 9.03. Screenshots
`test-artifacts/xps_diag_real_list.png`, `xps_diag_real_card_with_list.png`; values `xps_diag_real_values.txt`. With your library
(e.g. a C–O / O–C=O state) fix a would be tried there.

## Part 2: chemical-state group headers

The editor's group header is now the line alone (`O 1s`) when the group is empty and `O 1s · V` when it is set, plus the row count
(a Tabulator `groupHeader` through Panel's JS-placeholder marker). Read in the browser: `['O 1s(2)', 'V 2p3/2(1)']` (the count is
a separate span), screenshot `test-artifacts/xps_diag_state_groups.png`.

## Part 3: test suite

`tools/run_files.py` (psutil), one file per process, 30-min deadline, non-visual first then visual; list
`test-artifacts/logs/2026-11-24/1124n_all.txt` (328 files; it contains every file of the 1123b–1123hi and 1124 tonight lists).

**The run was stopped by Claude Code at file 239 of 328 because the machine was critically low on memory** (Kabal was open: a
`uv run kabal` started 2026-11-23 23:22 was running, ~0.8 GB; free memory afterwards 4.8 of 15.8 GB). No deadline was hit. All 238
non-visual files finished; no visual file finished (`test_visual_1121c.py` had finished its tests but not its summary line when
the run was stopped, so it is counted as not run). The 90 visual files are in
`test-artifacts/logs/2026-11-24/1124n_remaining.txt`; not restarted (resume with
`uv run --with psutil python tools/run_files.py --from-file test-artifacts/logs/2026-11-24/1124n_remaining.txt --tag 1124v`).

**Peak memory**: not recorded for this run. The tool printed it only in the final summary, which the stop prevented. Fixed
(`a4347a0`): each file's peak is now printed, and the summary and remaining list are rewritten after every file.

Non-visual result: 238 files, 2446 passed, 8 failed (6 files), 11 skipped, 0 errors, 4048 s. Four files report exit 5 (no test
collected: their tests are browser / perf-marked and deselected by default). The 6 failing files, all fixed and passing on rerun:

| file | cause | fix |
|---|---|---|
| test_figure_templates_storage.py | **app bug**: two templates created within the clock's resolution got the same `created_at`, so the list fell back to the random id | `created_at` strictly increasing (`19bd01b`) |
| test_branch_cycles.py | test (1123b, never run) missed the experiment's group row that `curve_entries` lists on purpose | expectation includes it (`5927a31`) |
| test_clean_plots_1123f.py (3) | test (1123f/h): compared "A (weak)" to the phase name "A"; `t.y or []` on numpy arrays | suffix stripped as the test's own loop does; `is not None` (`5927a31`) |
| test_plotspec.py | documented xps_shares example lacked the display fields added in 1122c | example completed (`bab0819`) |
| test_ui.py | sidebar whitelist predates the Clean plots shortcut bridge (1123f) | bridge added to the whitelist (`ec29b3c`) |
| test_xrd_stack_scale.py | 1123c test assumed 6 fixture scans; the fixture has always had 5 | count tied to the scans given (`e8efd2e`) |

Older visual failure found while building Part 4: `test_visual_xrd_refpanel.py` typed ×5 into the Display section, which is
folded by default; the test now opens it (`8125a5c`); passes.

## Part 4: export parity (camera button)

`tests/test_visual_export_parity.py`; pairs in `test-artifacts/export_parity/` (`<name>_screen.png`, `<name>_camera.png`), numbers in
`parity_values.txt`. Every camera PNG is exactly 4× the on-screen size. Mean |diff| after scaling the PNG down / pixels differing
> 40: cycling 3.01 / 2.80 %, dQ/dV Separate 0.58 / 0.34 %, XPS fit 4.94 / 3.47 %, XPS chemical states 2.96 / 2.71 %, XRD cascade
×5 √ sticks 3.41 / 3.11 %, EIS DRT 0.51 / 0.31 % (the residue is anti-aliasing of the resampling). Differences seen by eye:

1. **File names**: the XRD cascade downloads as `kabal_plot.png` and the dQ/dV Analyze plot as `Expanded_plot.png`; the others are
   named after the plot (`Voltage_profile`, `O1s_B23_mixed_01_pass-energy_27_eV`, `S2p_chemical-states_vs-reaction-path`, `DRT`).
2. **XPS fit**: the "✎ Edit legend" button is HTML (correctly absent from the PNG), but its space stays: an empty band between the
   x-axis title and the legend in the PNG.
3. **XPS chemical states**: on screen the "✎ Edit legend" button sits over the top-left of the plot area; in both, the legend box
   covers a stretch of the plot's top frame line.
4. **EIS DRT**: the legend sits on the bottom edge of the image (its lower border looks cut) in the PNG.
5. Cycling, dQ/dV Separate and the XRD cascade (×5 clipped at the top, √ sticks, guide lines, phase names, amber "?" labels):
   no difference seen.

None of these was changed tonight (report only).

## Commits on night-1124 (tonight)

`2135abb` Diagnose residual + group headers · `05d0ebe` real-spectrum visual test · `8125a5c` export parity test, refpanel test ·
`5927a31` older test expectations · `19bd01b` template creation order (app fix) · `bab0819` PlotSpec example · `ec29b3c` test_ui
sidebar · `e8efd2e` stack-scale count · `a4347a0` run_files progress / peak · plus this report.

## Open questions

1. Restart the 90 visual files (memory permitting, Kabal closed)?
2. Diagnose: should fix a also offer an **unnamed** component at the residual maximum when no library state is near (today it says
   nothing for that feature: Place peak remains the way)?
3. Export findings 1–4: fix (generic file names, Edit-legend gap, legend over the frame, DRT legend at the edge)?

## Per-file results (non-visual, this run before the fixes)

| file | passed | failed | skipped | errors | time (s) | status |
|---|---|---|---|---|---|---|
| test_active_mask_vectorised.py | 3 | 0 | 0 | 0 | 4.0 | ok |
| test_add_to_dashboard.py | 30 | 0 | 0 | 0 | 121.5 | ok |
| test_app_dispose.py | 2 | 0 | 0 | 0 | 10.1 | ok |
| test_app_style.py | 22 | 0 | 0 | 0 | 6.1 | ok |
| test_axis_range_controls.py | 5 | 0 | 0 | 0 | 13.2 | ok |
| test_axis_ranges.py | 5 | 0 | 0 | 0 | 5.1 | ok |
| test_axis_ticks.py | 11 | 0 | 0 | 0 | 13.2 | ok |
| test_biologic_parsers.py | 7 | 0 | 0 | 0 | 5.1 | ok |
| test_branch_1123c.py | 14 | 0 | 0 | 0 | 27.3 | ok |
| test_branch_cycles.py | 21 | 1 | 0 | 0 | 7.1 | exit 1 |
| test_busy.py | 16 | 0 | 0 | 0 | 6.1 | ok |
| test_catalog_query_batching.py | 2 | 0 | 0 | 0 | 5.1 | ok |
| test_clean_plots_1123f.py | 6 | 3 | 0 | 0 | 10.1 | exit 1 |
| test_compact_and_import_regressions.py | 5 | 0 | 0 | 0 | 25.3 | ok |
| test_compare_colors.py | 8 | 0 | 0 | 0 | 5.1 | ok |
| test_compare_drt.py | 7 | 0 | 0 | 0 | 18.2 | ok |
| test_compare_drt_evolution.py | 7 | 0 | 0 | 0 | 39.5 | ok |
| test_compare_load.py | 3 | 0 | 0 | 0 | 33.4 | ok |
| test_compare_selection.py | 6 | 0 | 0 | 0 | 22.3 | ok |
| test_compare_selection_persist.py | 6 | 0 | 0 | 0 | 34.5 | ok |
| test_compare_view.py | 6 | 0 | 0 | 0 | 23.3 | ok |
| test_composition_library.py | 8 | 0 | 0 | 0 | 7.1 | ok |
| test_concurrency.py | 2 | 0 | 0 | 0 | 7.1 | ok |
| test_connection_banner.py | 2 | 0 | 0 | 0 | 4.1 | ok |
| test_current_format.py | 7 | 0 | 0 | 0 | 5.1 | ok |
| test_current_note.py | 9 | 0 | 0 | 0 | 20.3 | ok |
| test_curve_colors.py | 5 | 0 | 0 | 0 | 4.1 | ok |
| test_cycle_numbers_stay_with_the_file.py | 3 | 0 | 0 | 0 | 5.1 | ok |
| test_cycle_origin.py | 10 | 0 | 0 | 0 | 7.1 | ok |
| test_cycle_pick_and_notes.py | 6 | 0 | 0 | 0 | 27.4 | ok |
| test_cycle_summary_cache.py | 5 | 0 | 0 | 0 | 4.0 | ok |
| test_dashboard_storage.py | 19 | 0 | 0 | 0 | 11.1 | ok |
| test_dashboard_view.py | 18 | 0 | 0 | 0 | 66.8 | ok |
| test_debug_click.py | 0 | 0 | 0 | 0 | 2.0 | exit 5 |
| test_decimation.py | 4 | 0 | 0 | 0 | 5.1 | ok |
| test_detect.py | 11 | 0 | 0 | 0 | 4.0 | ok |
| test_dialog_focus.py | 4 | 0 | 0 | 0 | 4.1 | ok |
| test_dqdv_analysis.py | 8 | 0 | 0 | 0 | 6.1 | ok |
| test_dqdv_settings.py | 19 | 0 | 0 | 0 | 12.2 | ok |
| test_dqdv_settings_ui.py | 10 | 0 | 0 | 0 | 53.7 | ok |
| test_dqdv_ui.py | 5 | 0 | 0 | 0 | 9.1 | ok |
| test_drawer.py | 8 | 0 | 0 | 0 | 10.1 | ok |
| test_drt_display.py | 20 | 0 | 0 | 0 | 6.1 | ok |
| test_drt_evolution_plots.py | 16 | 0 | 0 | 0 | 6.1 | ok |
| test_drt_evolution_ui.py | 10 | 0 | 0 | 0 | 42.6 | ok |
| test_drt_progress.py | 8 | 0 | 0 | 0 | 14.2 | ok |
| test_drt_storage.py | 7 | 0 | 0 | 0 | 8.1 | ok |
| test_drt_track_names_storage.py | 5 | 0 | 0 | 0 | 6.1 | ok |
| test_drt_tracking.py | 14 | 0 | 0 | 0 | 5.1 | ok |
| test_drt_tracking_real.py | 2 | 0 | 0 | 0 | 31.4 | ok |
| test_drt_ui.py | 18 | 0 | 0 | 0 | 33.4 | ok |
| test_editable_legend.py | 9 | 0 | 0 | 0 | 5.1 | ok |
| test_editable_legend_everywhere.py | 4 | 0 | 0 | 0 | 8.1 | ok |
| test_efficiency_analysis.py | 14 | 0 | 0 | 0 | 7.1 | ok |
| test_efficiency_ui.py | 9 | 0 | 0 | 0 | 9.1 | ok |
| test_eis_analysis_service.py | 7 | 0 | 0 | 0 | 7.1 | ok |
| test_eis_dashboard.py | 18 | 0 | 0 | 0 | 35.5 | ok |
| test_eis_engine.py | 29 | 0 | 0 | 0 | 7.1 | ok |
| test_eis_export.py | 8 | 0 | 0 | 0 | 18.2 | ok |
| test_eis_filter_ui.py | 8 | 0 | 0 | 0 | 33.4 | ok |
| test_eis_import.py | 6 | 0 | 0 | 0 | 5.1 | ok |
| test_eis_labels_real.py | 2 | 0 | 0 | 0 | 9.1 | ok |
| test_eis_plots.py | 18 | 0 | 0 | 0 | 7.1 | ok |
| test_eis_select.py | 10 | 0 | 0 | 0 | 4.0 | ok |
| test_eis_storage.py | 3 | 0 | 0 | 0 | 6.1 | ok |
| test_eis_ui.py | 4 | 0 | 0 | 0 | 15.2 | ok |
| test_experiment_description.py | 10 | 0 | 0 | 0 | 7.1 | ok |
| test_experiment_view.py | 9 | 0 | 0 | 0 | 36.5 | ok |
| test_export_f3.py | 12 | 0 | 0 | 0 | 10.1 | ok |
| test_export_paths.py | 4 | 0 | 0 | 0 | 5.1 | ok |
| test_export_preview.py | 3 | 0 | 0 | 0 | 6.1 | ok |
| test_figure_cache.py | 8 | 0 | 0 | 0 | 21.3 | ok |
| test_figure_metrics_log.py | 3 | 0 | 0 | 0 | 5.1 | ok |
| test_figure_style.py | 19 | 0 | 0 | 0 | 6.1 | ok |
| test_figure_template.py | 41 | 0 | 0 | 0 | 5.1 | ok |
| test_figure_templates_storage.py | 18 | 1 | 0 | 0 | 9.1 | exit 1 |
| test_figures_review.py | 9 | 0 | 0 | 0 | 8.1 | ok |
| test_figures_view.py | 34 | 0 | 0 | 0 | 53.7 | ok |
| test_filename_state_words.py | 18 | 0 | 0 | 0 | 5.1 | ok |
| test_filename_tokens.py | 49 | 0 | 0 | 0 | 5.1 | ok |
| test_formatting.py | 1 | 0 | 0 | 0 | 4.0 | ok |
| test_formulation_v14.py | 12 | 0 | 0 | 0 | 11.2 | ok |
| test_formulation_v15.py | 6 | 0 | 0 | 0 | 7.1 | ok |
| test_golden_9d1.py | 11 | 0 | 0 | 0 | 118.5 | ok |
| test_golden_smoke_9d1.py | 1 | 0 | 0 | 0 | 13.2 | ok |
| test_headless_dialogs.py | 7 | 0 | 0 | 0 | 20.3 | ok |
| test_import_extension.py | 2 | 0 | 0 | 0 | 5.1 | ok |
| test_import_progress.py | 7 | 0 | 0 | 0 | 7.1 | ok |
| test_import_weight.py | 2 | 0 | 0 | 0 | 8.1 | ok |
| test_kk_shared_cache.py | 2 | 0 | 0 | 0 | 5.1 | ok |
| test_kk_ui.py | 7 | 0 | 0 | 0 | 15.2 | ok |
| test_legacy_tabs_lazy.py | 3 | 0 | 0 | 0 | 18.2 | ok |
| test_legend_names_display_name.py | 10 | 0 | 0 | 0 | 5.1 | ok |
| test_legend_placement.py | 11 | 0 | 0 | 0 | 5.1 | ok |
| test_library_actions.py | 6 | 0 | 0 | 0 | 7.1 | ok |
| test_library_delete.py | 15 | 0 | 0 | 0 | 23.3 | ok |
| test_library_delete_mode.py | 4 | 0 | 0 | 0 | 17.2 | ok |
| test_library_select_all.py | 5 | 0 | 0 | 0 | 21.3 | ok |
| test_library_select_all_kinds.py | 2 | 0 | 0 | 0 | 10.1 | ok |
| test_line_styles.py | 12 | 0 | 0 | 0 | 5.1 | ok |
| test_linking.py | 15 | 0 | 0 | 0 | 6.1 | ok |
| test_local_mpr_e2e.py | 4 | 0 | 0 | 0 | 29.4 | ok |
| test_maccor_parser.py | 7 | 0 | 0 | 0 | 5.1 | ok |
| test_metadata_form_polish.py | 4 | 0 | 0 | 0 | 6.1 | ok |
| test_migration_v12.py | 2 | 0 | 0 | 0 | 5.1 | ok |
| test_migration_v19.py | 2 | 0 | 0 | 0 | 5.1 | ok |
| test_migration_v2.py | 4 | 0 | 0 | 0 | 6.1 | ok |
| test_migration_v4.py | 2 | 0 | 0 | 0 | 6.1 | ok |
| test_migration_v6.py | 6 | 0 | 1 | 0 | 12.2 | ok |
| test_molar_helper_and_holds.py | 11 | 0 | 0 | 0 | 4.0 | ok |
| test_mpr_metadata.py | 8 | 0 | 0 | 0 | 4.0 | ok |
| test_navigation_rules.py | 7 | 0 | 0 | 0 | 14.2 | ok |
| test_one_c_source.py | 7 | 0 | 0 | 0 | 5.1 | ok |
| test_one_c_typed.py | 6 | 0 | 0 | 0 | 12.2 | ok |
| test_open_project.py | 12 | 0 | 0 | 0 | 36.5 | ok |
| test_panel_render.py | 33 | 0 | 0 | 0 | 64.8 | ok |
| test_perf_bench_9d1.py | 0 | 0 | 4 | 0 | 4.1 | ok |
| test_perf_open_first_plot.py | 0 | 0 | 0 | 0 | 4.1 | exit 5 |
| test_perf_step0_browser.py | 0 | 0 | 0 | 0 | 4.1 | exit 5 |
| test_perf_step0_flaky.py | 0 | 0 | 0 | 0 | 4.1 | exit 5 |
| test_perf_step0_server.py | 0 | 0 | 6 | 0 | 4.1 | ok |
| test_phase12a_import.py | 12 | 0 | 0 | 0 | 4.0 | ok |
| test_phase8e2_fixes.py | 12 | 0 | 0 | 0 | 15.2 | ok |
| test_phase8g3_features.py | 8 | 0 | 0 | 0 | 18.2 | ok |
| test_plot_look.py | 12 | 0 | 0 | 0 | 5.1 | ok |
| test_plot_probe_sizes.py | 2 | 0 | 0 | 0 | 5.1 | ok |
| test_plot_style.py | 7 | 0 | 0 | 0 | 4.0 | ok |
| test_plot_text.py | 12 | 0 | 0 | 0 | 5.1 | ok |
| test_plotspec.py | 82 | 1 | 0 | 0 | 6.1 | exit 1 |
| test_png_dpi.py | 6 | 0 | 0 | 0 | 4.1 | ok |
| test_potential_scale.py | 9 | 0 | 0 | 0 | 8.1 | ok |
| test_potential_window.py | 10 | 0 | 0 | 0 | 20.3 | ok |
| test_profiles_analysis.py | 8 | 0 | 0 | 0 | 5.1 | ok |
| test_profiles_ui.py | 11 | 0 | 0 | 0 | 7.1 | ok |
| test_rate_12b.py | 13 | 0 | 0 | 0 | 5.1 | ok |
| test_rate_12e.py | 12 | 0 | 0 | 0 | 16.2 | ok |
| test_rate_bcd_golden.py | 4 | 0 | 0 | 0 | 5.1 | ok |
| test_rate_series_dialog.py | 3 | 0 | 0 | 0 | 7.1 | ok |
| test_rate_steps.py | 14 | 0 | 0 | 0 | 4.0 | ok |
| test_rate_views.py | 5 | 0 | 0 | 0 | 20.3 | ok |
| test_reference_electrode.py | 7 | 0 | 0 | 0 | 5.1 | ok |
| test_render_parity.py | 14 | 0 | 0 | 0 | 52.7 | ok |
| test_requirements.py | 7 | 0 | 0 | 0 | 4.0 | ok |
| test_retention_reference.py | 9 | 0 | 0 | 0 | 8.1 | ok |
| test_scale_chip.py | 4 | 0 | 0 | 0 | 20.2 | ok |
| test_section_cards.py | 4 | 0 | 0 | 0 | 6.1 | ok |
| test_segmentation.py | 6 | 0 | 0 | 0 | 4.0 | ok |
| test_series_editor.py | 14 | 0 | 0 | 0 | 40.5 | ok |
| test_session_restore.py | 3 | 0 | 0 | 0 | 18.2 | ok |
| test_smoke.py | 4 | 0 | 0 | 0 | 8.1 | ok |
| test_spec_capture.py | 19 | 0 | 0 | 0 | 52.9 | ok |
| test_storage.py | 16 | 0 | 0 | 0 | 16.2 | ok |
| test_style_panel.py | 16 | 0 | 0 | 0 | 57.7 | ok |
| test_ticks.py | 10 | 0 | 0 | 0 | 5.1 | ok |
| test_typeset.py | 33 | 0 | 0 | 0 | 4.1 | ok |
| test_ui.py | 31 | 1 | 0 | 0 | 49.7 | exit 1 |
| test_xps_1122g.py | 15 | 0 | 0 | 0 | 62.8 | ok |
| test_xps_1124.py | 23 | 0 | 0 | 0 | 52.7 | ok |
| test_xps_analyses.py | 8 | 0 | 0 | 0 | 15.2 | ok |
| test_xps_background.py | 15 | 0 | 0 | 0 | 6.1 | ok |
| test_xps_background_ui.py | 4 | 0 | 0 | 0 | 20.3 | ok |
| test_xps_calibrate_many.py | 10 | 0 | 0 | 0 | 33.4 | ok |
| test_xps_calibration_check.py | 6 | 0 | 0 | 0 | 11.1 | ok |
| test_xps_chemical_states.py | 7 | 0 | 0 | 0 | 35.5 | ok |
| test_xps_compare.py | 9 | 0 | 0 | 0 | 26.3 | ok |
| test_xps_compare_many.py | 2 | 0 | 0 | 0 | 16.2 | ok |
| test_xps_core.py | 48 | 0 | 0 | 0 | 6.1 | ok |
| test_xps_diagnose.py | 9 | 0 | 0 | 0 | 8.1 | ok |
| test_xps_diagnose_ui.py | 5 | 0 | 0 | 0 | 30.4 | ok |
| test_xps_fit.py | 18 | 0 | 0 | 0 | 6.1 | ok |
| test_xps_fit_targets.py | 5 | 0 | 0 | 0 | 19.2 | ok |
| test_xps_fit_ui.py | 19 | 0 | 0 | 0 | 81.0 | ok |
| test_xps_golden_local.py | 23 | 0 | 0 | 0 | 14.2 | ok |
| test_xps_identify.py | 8 | 0 | 0 | 0 | 6.1 | ok |
| test_xps_la_local.py | 2 | 0 | 0 | 0 | 6.1 | ok |
| test_xps_line_match.py | 30 | 0 | 0 | 0 | 18.3 | ok |
| test_xps_mixed_regions.py | 9 | 0 | 0 | 0 | 29.4 | ok |
| test_xps_nd_chart.py | 24 | 0 | 0 | 0 | 25.3 | ok |
| test_xps_pass_energy.py | 7 | 0 | 0 | 0 | 30.4 | ok |
| test_xps_profile.py | 12 | 0 | 0 | 0 | 18.2 | ok |
| test_xps_quant.py | 5 | 0 | 0 | 0 | 6.1 | ok |
| test_xps_quant_ui.py | 5 | 0 | 0 | 0 | 32.4 | ok |
| test_xps_samples.py | 9 | 0 | 0 | 0 | 7.1 | ok |
| test_xps_shirley_stability.py | 3 | 0 | 0 | 0 | 5.1 | ok |
| test_xps_snapshot_regroup.py | 7 | 0 | 0 | 0 | 27.4 | ok |
| test_xps_stepper.py | 6 | 0 | 0 | 0 | 5.1 | ok |
| test_xps_storage.py | 12 | 0 | 0 | 0 | 9.1 | ok |
| test_xps_template_links.py | 11 | 0 | 0 | 0 | 29.4 | ok |
| test_xps_templates.py | 9 | 0 | 0 | 0 | 23.3 | ok |
| test_xps_ui.py | 18 | 0 | 0 | 0 | 65.9 | ok |
| test_xps_workflow_tools.py | 16 | 0 | 0 | 0 | 50.6 | ok |
| test_xrd_batch_suggestion.py | 8 | 0 | 0 | 0 | 5.1 | ok |
| test_xrd_compare.py | 23 | 0 | 0 | 0 | 117.6 | ok |
| test_xrd_compare_figures.py | 15 | 0 | 0 | 0 | 25.4 | ok |
| test_xrd_compare_multi.py | 5 | 0 | 0 | 0 | 39.5 | ok |
| test_xrd_detect_1123g.py | 12 | 0 | 0 | 0 | 8.1 | ok |
| test_xrd_difference.py | 7 | 0 | 0 | 0 | 7.1 | ok |
| test_xrd_evolution.py | 18 | 0 | 0 | 0 | 10.1 | ok |
| test_xrd_formats.py | 10 | 0 | 0 | 0 | 5.1 | ok |
| test_xrd_geometry_axis.py | 3 | 0 | 0 | 0 | 5.1 | ok |
| test_xrd_heatmap_colour.py | 5 | 0 | 0 | 0 | 13.2 | ok |
| test_xrd_heatmap_norm.py | 5 | 0 | 0 | 0 | 5.1 | ok |
| test_xrd_identify.py | 9 | 0 | 0 | 0 | 5.1 | ok |
| test_xrd_identify_display.py | 10 | 0 | 0 | 0 | 15.2 | ok |
| test_xrd_identify_real.py | 1 | 0 | 0 | 0 | 8.1 | ok |
| test_xrd_identify_ui.py | 3 | 0 | 0 | 0 | 26.4 | ok |
| test_xrd_integration_core.py | 28 | 0 | 0 | 0 | 7.1 | ok |
| test_xrd_label_text.py | 4 | 0 | 0 | 0 | 13.2 | ok |
| test_xrd_normalisation.py | 15 | 0 | 0 | 0 | 39.5 | ok |
| test_xrd_overlay_refs.py | 6 | 0 | 0 | 0 | 14.2 | ok |
| test_xrd_part_d.py | 20 | 0 | 0 | 0 | 9.1 | ok |
| test_xrd_path.py | 15 | 0 | 0 | 0 | 12.2 | ok |
| test_xrd_path_direction.py | 5 | 0 | 0 | 0 | 16.2 | ok |
| test_xrd_peaks.py | 9 | 0 | 0 | 0 | 7.1 | ok |
| test_xrd_phases.py | 6 | 0 | 0 | 0 | 5.1 | ok |
| test_xrd_plots.py | 10 | 0 | 0 | 0 | 9.1 | ok |
| test_xrd_processing.py | 14 | 0 | 0 | 0 | 8.1 | ok |
| test_xrd_production_1123h.py | 19 | 0 | 0 | 0 | 10.1 | ok |
| test_xrd_ref_display.py | 13 | 0 | 0 | 0 | 18.3 | ok |
| test_xrd_references.py | 11 | 0 | 0 | 0 | 55.8 | ok |
| test_xrd_refpanel_1123i.py | 17 | 0 | 0 | 0 | 19.3 | ok |
| test_xrd_render.py | 10 | 0 | 0 | 0 | 13.2 | ok |
| test_xrd_scan_order_ui.py | 1 | 0 | 0 | 0 | 10.1 | ok |
| test_xrd_semiquant.py | 8 | 0 | 0 | 0 | 6.1 | ok |
| test_xrd_semiquant_ui.py | 6 | 0 | 0 | 0 | 22.3 | ok |
| test_xrd_service.py | 9 | 0 | 0 | 0 | 10.1 | ok |
| test_xrd_smoothing_path.py | 6 | 0 | 0 | 0 | 26.4 | ok |
| test_xrd_soc_profile_choice.py | 2 | 0 | 0 | 0 | 13.2 | ok |
| test_xrd_stack_scale.py | 23 | 1 | 0 | 0 | 14.2 | exit 1 |
| test_xrd_state_form.py | 1 | 0 | 0 | 0 | 8.1 | ok |
| test_xrd_storage.py | 13 | 0 | 0 | 0 | 8.1 | ok |
| test_xrd_ui.py | 25 | 0 | 0 | 0 | 100.3 | ok |
| test_xrd_ux2.py | 21 | 0 | 0 | 0 | 6.1 | ok |
| test_xrd_ux_core.py | 6 | 0 | 0 | 0 | 6.1 | ok |
| test_xrd_ux_ui.py | 9 | 0 | 0 | 0 | 41.5 | ok |
| test_xrd_window_axes.py | 5 | 0 | 0 | 0 | 5.1 | ok |
| test_xrd_windows_in_q.py | 5 | 0 | 0 | 0 | 7.1 | ok |
| test_xrd_workspace_flow.py | 15 | 0 | 0 | 0 | 55.7 | ok |
