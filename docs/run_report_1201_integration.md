# Integration run 2026-12-01: integration-1201 = perf-1130 + night-1124

Unattended night run. Branch `integration-1201` from `perf-1130` (which holds fix-1128 and xrd-ux-1128), night-1124 merged into it.
Nothing pushed; `main` unchanged. Logs and summaries: `test-artifacts/logs/2026-12-01/` (git-ignored).

## Merge conflicts and resolutions

| file | conflict | resolution |
|---|---|---|
| tests/test_clean_plots_1123f.py | both branches fixed the "(weak)" legend check, comments differ | perf-1130 side kept (same code) |
| tests/test_plotspec.py | both added missing / show_bound to the xps_shares example | perf-1130 side kept (same code) |
| tests/test_ui.py | both allowed CleanPlotsBridge in the sidebar | perf-1130 side kept (same code) |
| tests/test_xrd_stack_scale.py | both expect 6 labels (5 fixture scans + 1) | perf-1130 side kept (same code) |
| src/kabal/ui/app_style.py + tests/test_branch_cycles.py | no text conflict, but opposite intents: perf-1130 part 4 removed the experiment's own row from `curve_entries`, night-1124's test expects it | night-1124 kept: the series table uses that row as the group header colour (review 2026-11-15); the perf-1130 change to `curve_entries` was reverted |

## Fixes (new / older / merge)

| what | kind | change |
|---|---|---|
| test_current_note (dashboard footnotes) | new, from 1201 part 3 (20-cycle default) | expectation includes "showing 20 of 31 cycles" (information, not a warning) |
| test_golden_9d1, test_golden_smoke_9d1 | new, from 1201 part 2 (full-resolution profiles) | every difference was a profile trace's point count (2000 -> full); snapshots rewritten (git-ignored; old ones in test-artifacts/golden_backup_before_1201) |
| test_one_c_typed | new, from 1201 part 3 (side panel filled when opened) | the test expands the plot before reading its 1C field |
| test_visual_rate_12b (top bar wraps) | new, from 1201 part 3 | APP: "Showing 20 of N cycles · Show all" is its own group after Units |
| test_visual_export_paths (camera size) | older, since 1123k | expects the 1123k camera (as on screen, x4) |
| test_visual_overnight_a (30-min deadline) | older | a7 clicked has-text('Both'), which matched "Same for both" (1123b); the 60 s autouse interrupt ignored the 240 s timeout and hung the teardown |
| 9 XRD visual files | older, inherited from xrd-ux-1128 | selectors / order follow the 1128 layout (toolbar on the plot, Identify under the plot, tables and Settings closed by default) |
| visual interrupt_main timers | older (harness) | fire after pytest-timeout, never before (tests/visual_wait.interrupt_limit) |
| tools/run_files.py | tooling | free memory before visual files; leftovers killed and reported; only its own children by pid |

Timing-marginal (not changed): test_visual_xrd, test_visual_xrd_1120_semiquant, test_visual_phase_9b3, test_visual_xrd_consolidation pass
every test with a 180 s per-test limit (final rows below come from that run) but have tests close to the 60 s default; their totals
are close to the 2026-11-23 run, so no app slowdown was found.

## Leftover processes

- After test_visual_overnight_a hit its deadline: one Playwright chrome-headless-shell (killed by the runner).
- Non-visual files 125-139 list "pytest python.exe" leftovers: false positives, my own manual pytest runs killed by the first version
  of the runner's check (fixed in 0accaef; since then only the file's own children are matched by pid).
- After I stopped a hung re-run by hand (test_visual_xrd before the interrupt fix): its pytest, node driver and 4 Chromium processes
  survived the runner's death and were killed by pid.
- At the end of the run: none (checked).

## Non-visual

| file | passed | failed | skipped | time (s) | peak MB | free MB before | leftovers | first run | final |
|---|---|---|---|---|---|---|---|---|---|
| test_active_mask_vectorised.py | 3 | 0 | 0 | 4.0 | 181 |  |  | ok | ok |
| test_add_to_dashboard.py | 30 | 0 | 0 | 133.2 | 457 |  |  | ok | ok |
| test_app_dispose.py | 2 | 0 | 0 | 11.1 | 343 |  |  | ok | ok |
| test_app_style.py | 22 | 0 | 0 | 7.1 | 216 |  |  | ok | ok |
| test_axis_range_controls.py | 5 | 0 | 0 | 15.1 | 372 |  |  | ok | ok |
| test_axis_ranges.py | 5 | 0 | 0 | 5.1 | 211 |  |  | ok | ok |
| test_axis_ticks.py | 11 | 0 | 0 | 16.2 | 374 |  |  | ok | ok |
| test_biologic_parsers.py | 7 | 0 | 0 | 5.0 | 207 |  |  | ok | ok |
| test_branch_1123c.py | 14 | 0 | 0 | 28.3 | 536 |  |  | ok | ok |
| test_branch_cycles.py | 22 | 0 | 0 | 7.1 | 266 |  |  | ok | ok |
| test_busy.py | 16 | 0 | 0 | 6.1 | 192 |  |  | ok | ok |
| test_catalog_query_batching.py | 2 | 0 | 0 | 5.0 | 214 |  |  | ok | ok |
| test_cif_1128.py | 14 | 0 | 0 | 6.1 | 216 |  |  | ok | ok |
| test_clean_plots_1123f.py | 9 | 0 | 0 | 10.1 | 322 |  |  | ok | ok |
| test_compact_and_import_regressions.py | 5 | 0 | 0 | 25.2 | 743 |  |  | ok | ok |
| test_compare_colors.py | 8 | 0 | 0 | 5.0 | 213 |  |  | ok | ok |
| test_compare_drt.py | 7 | 0 | 0 | 17.2 | 361 |  |  | ok | ok |
| test_compare_drt_evolution.py | 7 | 0 | 0 | 36.3 | 386 |  |  | ok | ok |
| test_compare_load.py | 3 | 0 | 0 | 24.2 | 386 |  |  | ok | ok |
| test_compare_selection.py | 6 | 0 | 0 | 21.2 | 375 |  |  | ok | ok |
| test_compare_selection_persist.py | 6 | 0 | 0 | 33.3 | 448 |  |  | ok | ok |
| test_compare_view.py | 6 | 0 | 0 | 19.2 | 362 |  |  | ok | ok |
| test_composition_library.py | 8 | 0 | 0 | 7.1 | 238 |  |  | ok | ok |
| test_concurrency.py | 2 | 0 | 0 | 7.1 | 220 |  |  | ok | ok |
| test_connection_banner.py | 2 | 0 | 0 | 4.0 | 181 |  |  | ok | ok |
| test_current_format.py | 7 | 0 | 0 | 5.0 | 233 |  |  | ok | ok |
| test_current_note.py | 9 | 0 | 0 | 17.3 | 419 |  |  | 1 failed (exit 1) | ok |
| test_curve_colors.py | 5 | 0 | 0 | 4.0 | 180 |  |  | ok | ok |
| test_cycle_numbers_stay_with_the_file.py | 3 | 0 | 0 | 5.0 | 233 |  |  | ok | ok |
| test_cycle_origin.py | 10 | 0 | 0 | 7.1 | 229 |  |  | ok | ok |
| test_cycle_pick_and_notes.py | 6 | 0 | 0 | 25.2 | 438 |  |  | ok | ok |
| test_cycle_source_1201.py | 10 | 0 | 0 | 7.1 | 253 |  |  | ok | ok |
| test_cycle_subset_1201.py | 6 | 0 | 0 | 10.1 | 284 |  |  | ok | ok |
| test_cycle_summary_cache.py | 5 | 0 | 0 | 4.0 | 180 |  |  | ok | ok |
| test_dashboard_storage.py | 19 | 0 | 0 | 11.1 | 233 |  |  | ok | ok |
| test_dashboard_view.py | 18 | 0 | 0 | 66.6 | 450 |  |  | ok | ok |
| test_debug_click.py | 0 | 0 | 0 | 1.0 | 16 |  |  | exit 5 | exit 5 |
| test_decimation.py | 4 | 0 | 0 | 5.0 | 211 |  |  | ok | ok |
| test_detect.py | 11 | 0 | 0 | 4.0 | 180 |  |  | ok | ok |
| test_dialog_focus.py | 4 | 0 | 0 | 4.0 | 177 |  |  | ok | ok |
| test_display_budget_1130.py | 4 | 0 | 0 | 5.0 | 194 |  |  | ok | ok |
| test_dqdv_analysis.py | 8 | 0 | 0 | 5.0 | 234 |  |  | ok | ok |
| test_dqdv_settings.py | 19 | 0 | 0 | 11.1 | 325 |  |  | ok | ok |
| test_dqdv_settings_ui.py | 10 | 0 | 0 | 49.5 | 445 |  |  | ok | ok |
| test_dqdv_ui.py | 5 | 0 | 0 | 8.1 | 301 |  |  | ok | ok |
| test_drawer.py | 8 | 0 | 0 | 10.1 | 281 |  |  | ok | ok |
| test_drt_display.py | 20 | 0 | 0 | 7.1 | 220 |  |  | ok | ok |
| test_drt_evolution_plots.py | 16 | 0 | 0 | 6.1 | 245 |  |  | ok | ok |
| test_drt_evolution_ui.py | 10 | 0 | 0 | 42.4 | 439 |  |  | ok | ok |
| test_drt_progress.py | 8 | 0 | 0 | 14.1 | 285 |  |  | ok | ok |
| test_drt_storage.py | 7 | 0 | 0 | 8.1 | 289 |  |  | ok | ok |
| test_drt_track_names_storage.py | 5 | 0 | 0 | 6.1 | 216 |  |  | ok | ok |
| test_drt_tracking.py | 14 | 0 | 0 | 5.0 | 219 |  |  | ok | ok |
| test_drt_tracking_real.py | 2 | 0 | 0 | 31.3 | 376 |  |  | ok | ok |
| test_drt_ui.py | 18 | 0 | 0 | 33.3 | 397 |  |  | ok | ok |
| test_editable_legend.py | 9 | 0 | 0 | 5.0 | 211 |  |  | ok | ok |
| test_editable_legend_everywhere.py | 4 | 0 | 0 | 8.1 | 206 |  |  | ok | ok |
| test_efficiency_analysis.py | 14 | 0 | 0 | 8.1 | 241 |  |  | ok | ok |
| test_efficiency_ui.py | 9 | 0 | 0 | 9.1 | 269 |  |  | ok | ok |
| test_eis_analysis_service.py | 7 | 0 | 0 | 7.1 | 240 |  |  | ok | ok |
| test_eis_dashboard.py | 18 | 0 | 0 | 35.3 | 415 |  |  | ok | ok |
| test_eis_engine.py | 29 | 0 | 0 | 7.1 | 267 |  |  | ok | ok |
| test_eis_export.py | 8 | 0 | 0 | 18.2 | 366 |  |  | ok | ok |
| test_eis_filter_ui.py | 8 | 0 | 0 | 32.3 | 416 |  |  | ok | ok |
| test_eis_import.py | 6 | 0 | 0 | 5.0 | 209 |  |  | ok | ok |
| test_eis_labels_real.py | 2 | 0 | 0 | 9.1 | 291 |  |  | ok | ok |
| test_eis_plots.py | 18 | 0 | 0 | 7.1 | 270 |  |  | ok | ok |
| test_eis_select.py | 10 | 0 | 0 | 4.0 | 182 |  |  | ok | ok |
| test_eis_storage.py | 3 | 0 | 0 | 6.1 | 207 |  |  | ok | ok |
| test_eis_ui.py | 4 | 0 | 0 | 14.1 | 333 |  |  | ok | ok |
| test_experiment_description.py | 10 | 0 | 0 | 7.1 | 217 |  |  | ok | ok |
| test_experiment_view.py | 9 | 0 | 0 | 38.4 | 556 |  |  | ok | ok |
| test_export_f3.py | 12 | 0 | 0 | 10.1 | 350 |  |  | ok | ok |
| test_export_full_resolution_1201.py | 3 | 0 | 0 | 6.1 | 255 |  |  | ok | ok |
| test_export_paths.py | 4 | 0 | 0 | 5.0 | 214 |  |  | ok | ok |
| test_export_preview.py | 3 | 0 | 0 | 5.1 | 215 |  |  | ok | ok |
| test_figure_cache.py | 8 | 0 | 0 | 19.2 | 356 |  |  | ok | ok |
| test_figure_metrics_log.py | 3 | 0 | 0 | 4.0 | 181 |  |  | ok | ok |
| test_figure_style.py | 19 | 0 | 0 | 6.0 | 212 |  |  | ok | ok |
| test_figure_template.py | 41 | 0 | 0 | 4.0 | 186 |  |  | ok | ok |
| test_figure_templates_storage.py | 19 | 0 | 0 | 9.1 | 222 |  |  | ok | ok |
| test_figures_review.py | 9 | 0 | 0 | 8.1 | 251 |  |  | ok | ok |
| test_figures_view.py | 34 | 0 | 0 | 61.6 | 326 |  |  | ok | ok |
| test_filename_state_words.py | 18 | 0 | 0 | 5.0 | 196 |  |  | ok | ok |
| test_filename_tokens.py | 49 | 0 | 0 | 4.0 | 185 |  |  | ok | ok |
| test_formatting.py | 1 | 0 | 0 | 4.0 | 182 |  |  | ok | ok |
| test_formulation_v14.py | 12 | 0 | 0 | 11.1 | 245 |  |  | ok | ok |
| test_formulation_v15.py | 6 | 0 | 0 | 7.1 | 235 |  |  | ok | ok |
| test_golden_9d1.py | 11 | 0 | 0 | 134.3 | 1261 |  |  | 7 failed (exit 1) | ok |
| test_golden_smoke_9d1.py | 1 | 0 | 0 | 12.2 | 392 |  |  | 1 failed (exit 1) | ok |
| test_headless_dialogs.py | 7 | 0 | 0 | 20.2 | 283 |  |  | ok | ok |
| test_import_extension.py | 2 | 0 | 0 | 5.0 | 225 |  |  | ok | ok |
| test_import_progress.py | 7 | 0 | 0 | 7.1 | 207 |  |  | ok | ok |
| test_import_weight.py | 2 | 0 | 0 | 8.1 | 320 |  |  | ok | ok |
| test_keep_views_1130.py | 4 | 0 | 0 | 11.1 | 284 |  |  | ok | ok |
| test_kk_shared_cache.py | 2 | 0 | 0 | 5.0 | 222 |  |  | ok | ok |
| test_kk_ui.py | 7 | 0 | 0 | 15.1 | 316 |  |  | ok | ok |
| test_legacy_tabs_lazy.py | 3 | 0 | 0 | 18.2 | 423 |  |  | ok | ok |
| test_legend_names_display_name.py | 10 | 0 | 0 | 5.0 | 212 |  |  | ok | ok |
| test_legend_placement.py | 11 | 0 | 0 | 5.0 | 211 |  |  | ok | ok |
| test_library_actions.py | 6 | 0 | 0 | 6.0 | 213 |  |  | ok | ok |
| test_library_delete.py | 15 | 0 | 0 | 23.2 | 415 |  |  | ok | ok |
| test_library_delete_mode.py | 4 | 0 | 0 | 16.1 | 336 |  |  | ok | ok |
| test_library_select_all.py | 5 | 0 | 0 | 19.2 | 336 |  |  | ok | ok |
| test_library_select_all_kinds.py | 2 | 0 | 0 | 10.1 | 277 |  |  | ok | ok |
| test_line_styles.py | 12 | 0 | 0 | 5.0 | 211 |  |  | ok | ok |
| test_linking.py | 15 | 0 | 0 | 5.0 | 206 |  |  | ok | ok |
| test_local_mpr_e2e.py | 4 | 0 | 0 | 30.3 | 647 |  |  | ok | ok |
| test_maccor_parser.py | 7 | 0 | 0 | 5.0 | 195 |  |  | ok | ok |
| test_metadata_form_polish.py | 4 | 0 | 0 | 6.1 | 222 |  |  | ok | ok |
| test_migration_v12.py | 2 | 0 | 0 | 5.0 | 211 |  |  | ok | ok |
| test_migration_v19.py | 2 | 0 | 0 | 5.0 | 203 |  |  | ok | ok |
| test_migration_v2.py | 4 | 0 | 0 | 6.1 | 214 |  |  | ok | ok |
| test_migration_v4.py | 2 | 0 | 0 | 6.1 | 215 |  |  | ok | ok |
| test_migration_v6.py | 6 | 0 | 1 | 12.1 | 316 |  |  | ok | ok |
| test_mixed_runs_1130.py | 11 | 0 | 0 | 8.1 | 234 |  |  | ok | ok |
| test_molar_helper_and_holds.py | 11 | 0 | 0 | 4.0 | 183 |  |  | ok | ok |
| test_mpr_metadata.py | 8 | 0 | 0 | 5.0 | 195 |  |  | ok | ok |
| test_navigation_rules.py | 7 | 0 | 0 | 15.1 | 334 |  |  | ok | ok |
| test_one_c_source.py | 7 | 0 | 0 | 5.1 | 217 |  |  | ok | ok |
| test_one_c_typed.py | 6 | 0 | 0 | 12.2 | 378 |  |  | 1 failed (exit 1) | ok |
| test_open_project.py | 12 | 0 | 0 | 36.3 | 314 |  |  | ok | ok |
| test_panel_render.py | 33 | 0 | 0 | 50.4 | 450 |  |  | ok | ok |
| test_perf_1130.py | 0 | 0 | 1 | 2.0 | 101 |  |  | ok | ok |
| test_perf_1130_browser.py | 0 | 0 | 0 | 4.0 | 184 |  | pytest python.exe pid 432 | exit 5 | exit 5 |
| test_perf_bench_9d1.py | 0 | 0 | 4 | 5.1 | 190 |  | pytest python.exe pid 15492; pytest python.exe pid 19308 | ok | ok |
| test_perf_open_1201.py | 0 | 0 | 1 | 2.0 | 81 |  | pytest python.exe pid 16184; pytest python.exe pid 21880 | ok | ok |
| test_perf_open_first_plot.py | 0 | 0 | 0 | 5.0 | 191 |  | pytest python.exe pid 6796 | exit 5 | exit 5 |
| test_perf_step0_browser.py | 0 | 0 | 0 | 4.0 | 178 |  |  | exit 5 | exit 5 |
| test_perf_step0_flaky.py | 0 | 0 | 0 | 4.0 | 181 |  |  | exit 5 | exit 5 |
| test_perf_step0_server.py | 0 | 0 | 6 | 4.0 | 187 |  | pytest python.exe pid 21760 | ok | ok |
| test_phase12a_import.py | 12 | 0 | 0 | 5.0 | 192 |  | pytest python.exe pid 3120; pytest python.exe pid 19512 | ok | ok |
| test_phase8e2_fixes.py | 12 | 0 | 0 | 20.2 | 360 |  | pytest python.exe pid 10904; pytest python.exe pid 11436; pytest python.exe pid 22140; pytest python.exe pid 25796 | ok | ok |
| test_phase8g3_features.py | 8 | 0 | 0 | 21.2 | 346 |  |  | ok | ok |
| test_plot_look.py | 12 | 0 | 0 | 5.1 | 212 |  | pytest python.exe pid 19036; pytest python.exe pid 25632 | ok | ok |
| test_plot_probe_sizes.py | 2 | 0 | 0 | 5.0 | 207 |  | pytest python.exe pid 8296 | ok | ok |
| test_plot_style.py | 7 | 0 | 0 | 5.0 | 195 |  |  | ok | ok |
| test_plot_text.py | 12 | 0 | 0 | 6.1 | 211 |  | pytest python.exe pid 5280; pytest python.exe pid 21324 | ok | ok |
| test_plotspec.py | 83 | 0 | 0 | 6.1 | 230 |  | pytest python.exe pid 8368 | ok | ok |
| test_png_dpi.py | 6 | 0 | 0 | 4.0 | 177 |  |  | ok | ok |
| test_potential_scale.py | 9 | 0 | 0 | 7.1 | 295 |  |  | ok | ok |
| test_potential_window.py | 10 | 0 | 0 | 16.1 | 408 |  |  | ok | ok |
| test_profiles_analysis.py | 8 | 0 | 0 | 5.1 | 236 |  |  | ok | ok |
| test_profiles_ui.py | 11 | 0 | 0 | 7.1 | 243 |  |  | ok | ok |
| test_rate_12b.py | 13 | 0 | 0 | 5.1 | 213 |  |  | ok | ok |
| test_rate_12e.py | 12 | 0 | 0 | 15.1 | 398 |  |  | ok | ok |
| test_rate_bcd_golden.py | 4 | 0 | 0 | 5.0 | 225 |  |  | ok | ok |
| test_rate_series_dialog.py | 3 | 0 | 0 | 7.1 | 240 |  |  | ok | ok |
| test_rate_steps.py | 14 | 0 | 0 | 5.0 | 182 |  |  | ok | ok |
| test_rate_views.py | 5 | 0 | 0 | 20.2 | 414 |  |  | ok | ok |
| test_reference_electrode.py | 7 | 0 | 0 | 5.1 | 214 |  |  | ok | ok |
| test_render_parity.py | 14 | 0 | 0 | 48.4 | 423 |  |  | ok | ok |
| test_requirements.py | 7 | 0 | 0 | 4.0 | 182 |  |  | ok | ok |
| test_retention_reference.py | 9 | 0 | 0 | 8.1 | 276 |  |  | ok | ok |
| test_scale_chip.py | 4 | 0 | 0 | 19.2 | 358 |  |  | ok | ok |
| test_section_cards.py | 4 | 0 | 0 | 6.1 | 246 |  |  | ok | ok |
| test_segmentation.py | 6 | 0 | 0 | 4.0 | 182 |  |  | ok | ok |
| test_series_editor.py | 14 | 0 | 0 | 37.3 | 420 |  |  | ok | ok |
| test_session_restore.py | 3 | 0 | 0 | 18.2 | 497 |  |  | ok | ok |
| test_smoke.py | 4 | 0 | 0 | 8.1 | 244 |  |  | ok | ok |
| test_spec_capture.py | 19 | 0 | 0 | 48.4 | 415 |  |  | ok | ok |
| test_storage.py | 16 | 0 | 0 | 16.1 | 486 |  |  | ok | ok |
| test_style_panel.py | 16 | 0 | 0 | 56.5 | 430 |  |  | ok | ok |
| test_tabular_1128.py | 11 | 0 | 0 | 5.0 | 205 |  |  | ok | ok |
| test_ticks.py | 10 | 0 | 0 | 5.0 | 206 |  |  | ok | ok |
| test_typeset.py | 33 | 0 | 0 | 4.0 | 185 |  |  | ok | ok |
| test_ui.py | 32 | 0 | 0 | 50.5 | 416 |  |  | ok | ok |
| test_xps_1122g.py | 15 | 0 | 0 | 57.5 | 418 |  |  | ok | ok |
| test_xps_1124.py | 23 | 0 | 0 | 53.5 | 412 |  |  | ok | ok |
| test_xps_analyses.py | 8 | 0 | 0 | 13.1 | 348 |  |  | ok | ok |
| test_xps_background.py | 15 | 0 | 0 | 5.1 | 220 |  |  | ok | ok |
| test_xps_background_ui.py | 4 | 0 | 0 | 20.2 | 371 |  |  | ok | ok |
| test_xps_calibrate_many.py | 10 | 0 | 0 | 34.3 | 380 |  |  | ok | ok |
| test_xps_calibration_check.py | 6 | 0 | 0 | 11.1 | 357 |  |  | ok | ok |
| test_xps_chemical_states.py | 7 | 0 | 0 | 35.3 | 392 |  |  | ok | ok |
| test_xps_compare.py | 9 | 0 | 0 | 27.2 | 391 |  |  | ok | ok |
| test_xps_compare_many.py | 2 | 0 | 0 | 16.1 | 389 |  |  | ok | ok |
| test_xps_core.py | 48 | 0 | 0 | 6.1 | 247 |  |  | ok | ok |
| test_xps_diagnose.py | 9 | 0 | 0 | 7.1 | 249 |  |  | ok | ok |
| test_xps_diagnose_ui.py | 5 | 0 | 0 | 30.3 | 380 |  |  | ok | ok |
| test_xps_fit.py | 18 | 0 | 0 | 6.1 | 247 |  |  | ok | ok |
| test_xps_fit_targets.py | 5 | 0 | 0 | 19.2 | 390 |  |  | ok | ok |
| test_xps_fit_ui.py | 19 | 0 | 0 | 81.7 | 407 |  |  | ok | ok |
| test_xps_golden_local.py | 23 | 0 | 0 | 14.1 | 315 |  |  | ok | ok |
| test_xps_identify.py | 8 | 0 | 0 | 6.1 | 241 |  |  | ok | ok |
| test_xps_la_local.py | 2 | 0 | 0 | 6.1 | 251 |  |  | ok | ok |
| test_xps_line_match.py | 30 | 0 | 0 | 17.2 | 375 |  |  | ok | ok |
| test_xps_mixed_regions.py | 9 | 0 | 0 | 30.3 | 391 |  |  | ok | ok |
| test_xps_nd_chart.py | 24 | 0 | 0 | 25.2 | 393 |  |  | ok | ok |
| test_xps_pass_energy.py | 7 | 0 | 0 | 30.3 | 395 |  |  | ok | ok |
| test_xps_profile.py | 12 | 0 | 0 | 18.2 | 383 |  |  | ok | ok |
| test_xps_quant.py | 5 | 0 | 0 | 5.0 | 223 |  |  | ok | ok |
| test_xps_quant_ui.py | 5 | 0 | 0 | 29.2 | 380 |  |  | ok | ok |
| test_xps_samples.py | 9 | 0 | 0 | 7.1 | 272 |  |  | ok | ok |
| test_xps_shirley_stability.py | 3 | 0 | 0 | 5.0 | 219 |  |  | ok | ok |
| test_xps_snapshot_regroup.py | 7 | 0 | 0 | 26.2 | 388 |  |  | ok | ok |
| test_xps_stepper.py | 6 | 0 | 0 | 5.0 | 207 |  |  | ok | ok |
| test_xps_storage.py | 12 | 0 | 0 | 9.1 | 268 |  |  | ok | ok |
| test_xps_template_links.py | 11 | 0 | 0 | 28.2 | 379 |  |  | ok | ok |
| test_xps_templates.py | 9 | 0 | 0 | 23.2 | 382 |  |  | ok | ok |
| test_xps_ui.py | 18 | 0 | 0 | 65.6 | 434 |  |  | ok | ok |
| test_xps_workflow_tools.py | 16 | 0 | 0 | 50.5 | 414 |  |  | ok | ok |
| test_xrd_assignment_1128.py | 4 | 0 | 0 | 4.0 | 181 |  |  | ok | ok |
| test_xrd_batch_suggestion.py | 8 | 0 | 0 | 5.0 | 206 |  |  | ok | ok |
| test_xrd_compare.py | 23 | 0 | 0 | 102.9 | 457 |  |  | ok | ok |
| test_xrd_compare_figures.py | 15 | 0 | 0 | 13.1 | 336 |  |  | ok | ok |
| test_xrd_compare_multi.py | 5 | 0 | 0 | 27.2 | 332 |  |  | ok | ok |
| test_xrd_detect_1123g.py | 12 | 0 | 0 | 6.1 | 268 |  |  | ok | ok |
| test_xrd_difference.py | 7 | 0 | 0 | 6.1 | 232 |  |  | ok | ok |
| test_xrd_evolution.py | 18 | 0 | 0 | 8.1 | 285 |  |  | ok | ok |
| test_xrd_formats.py | 10 | 0 | 0 | 4.1 | 183 |  |  | ok | ok |
| test_xrd_geometry_axis.py | 3 | 0 | 0 | 4.0 | 182 |  |  | ok | ok |
| test_xrd_heatmap_colour.py | 5 | 0 | 0 | 9.1 | 301 |  |  | ok | ok |
| test_xrd_heatmap_norm.py | 5 | 0 | 0 | 4.0 | 183 |  |  | ok | ok |
| test_xrd_identify.py | 9 | 0 | 0 | 4.0 | 182 |  |  | ok | ok |
| test_xrd_identify_display.py | 10 | 0 | 0 | 11.1 | 356 |  |  | ok | ok |
| test_xrd_identify_real.py | 1 | 0 | 0 | 6.1 | 271 |  |  | ok | ok |
| test_xrd_identify_ui.py | 3 | 0 | 0 | 19.2 | 388 |  |  | ok | ok |
| test_xrd_integration_core.py | 28 | 0 | 0 | 6.1 | 247 |  |  | ok | ok |
| test_xrd_label_text.py | 4 | 0 | 0 | 11.1 | 299 |  |  | ok | ok |
| test_xrd_normalisation.py | 15 | 0 | 0 | 29.3 | 408 |  |  | ok | ok |
| test_xrd_overlay_refs.py | 6 | 0 | 0 | 11.1 | 299 |  |  | ok | ok |
| test_xrd_part_d.py | 20 | 0 | 0 | 8.1 | 267 |  |  | ok | ok |
| test_xrd_path.py | 15 | 0 | 0 | 10.1 | 296 |  |  | ok | ok |
| test_xrd_path_direction.py | 5 | 0 | 0 | 12.1 | 364 |  |  | ok | ok |
| test_xrd_peaks.py | 9 | 0 | 0 | 6.0 | 234 |  |  | ok | ok |
| test_xrd_phases.py | 6 | 0 | 0 | 4.0 | 189 |  |  | ok | ok |
| test_xrd_plots.py | 10 | 0 | 0 | 6.0 | 270 |  |  | ok | ok |
| test_xrd_processing.py | 14 | 0 | 0 | 6.0 | 250 |  |  | ok | ok |
| test_xrd_production_1123h.py | 19 | 0 | 0 | 8.1 | 284 |  |  | ok | ok |
| test_xrd_ref_display.py | 13 | 0 | 0 | 13.1 | 365 |  |  | ok | ok |
| test_xrd_references.py | 11 | 0 | 0 | 42.4 | 404 |  |  | ok | ok |
| test_xrd_refpanel_1123i.py | 17 | 0 | 0 | 17.2 | 378 |  |  | ok | ok |
| test_xrd_render.py | 10 | 0 | 0 | 12.1 | 325 |  |  | ok | ok |
| test_xrd_scan_order_ui.py | 1 | 0 | 0 | 9.1 | 300 |  |  | ok | ok |
| test_xrd_semiquant.py | 8 | 0 | 0 | 6.1 | 243 |  |  | ok | ok |
| test_xrd_semiquant_ui.py | 6 | 0 | 0 | 20.2 | 384 |  |  | ok | ok |
| test_xrd_service.py | 9 | 0 | 0 | 9.1 | 332 |  |  | ok | ok |
| test_xrd_smoothing_path.py | 6 | 0 | 0 | 25.2 | 375 |  |  | ok | ok |
| test_xrd_soc_profile_choice.py | 2 | 0 | 0 | 12.1 | 307 |  |  | ok | ok |
| test_xrd_stack_scale.py | 24 | 0 | 0 | 14.1 | 310 |  |  | ok | ok |
| test_xrd_state_form.py | 1 | 0 | 0 | 8.1 | 295 |  |  | ok | ok |
| test_xrd_storage.py | 13 | 0 | 0 | 8.1 | 228 |  |  | ok | ok |
| test_xrd_ui.py | 25 | 0 | 0 | 93.8 | 468 |  |  | ok | ok |
| test_xrd_ux2.py | 21 | 0 | 0 | 6.0 | 250 |  |  | ok | ok |
| test_xrd_ux_core.py | 6 | 0 | 0 | 5.1 | 226 |  |  | ok | ok |
| test_xrd_ux_ui.py | 9 | 0 | 0 | 38.3 | 420 |  |  | ok | ok |
| test_xrd_window_axes.py | 5 | 0 | 0 | 4.0 | 178 |  |  | ok | ok |
| test_xrd_windows_in_q.py | 5 | 0 | 0 | 6.1 | 260 |  |  | ok | ok |
| test_xrd_workspace_flow.py | 15 | 0 | 0 | 53.5 | 396 |  |  | ok | ok |

## Visual

| file | passed | failed | skipped | time (s) | peak MB | free MB before | leftovers | first run | final |
|---|---|---|---|---|---|---|---|---|---|
| test_visual_1121c.py | 8 | 0 | 0 | 257.0 | 1752 | 7435 |  | ok | ok |
| test_visual_1122.py | 2 | 0 | 0 | 49.8 | 1179 | 7500 |  | ok | ok |
| test_visual_auto_ticks.py | 3 | 0 | 0 | 101.7 | 1479 | 7475 |  | ok | ok |
| test_visual_camera_png.py | 1 | 0 | 0 | 32.5 | 1131 | 7508 |  | ok | ok |
| test_visual_card_uniform.py | 5 | 0 | 0 | 109.8 | 1444 | 7521 |  | ok | ok |
| test_visual_clean_plots.py | 1 | 0 | 0 | 29.5 | 993 | 7513 |  | ok | ok |
| test_visual_compare_load.py | 1 | 0 | 0 | 31.5 | 1166 | 7492 |  | ok | ok |
| test_visual_confirm_close.py | 3 | 0 | 0 | 61.0 | 1344 | 7439 |  | ok | ok |
| test_visual_connection_banner.py | 2 | 0 | 0 | 33.5 | 902 | 7472 |  | ok | ok |
| test_visual_current_note.py | 2 | 0 | 0 | 76.3 | 1384 | 7471 |  | ok | ok |
| test_visual_dashboard.py | 6 | 0 | 0 | 198.2 | 1618 | 7428 |  | ok | ok |
| test_visual_dqdv_branches.py | 1 | 0 | 0 | 38.6 | 1209 | 7460 |  | ok | ok |
| test_visual_drawer.py | 3 | 0 | 0 | 85.3 | 1275 | 7441 |  | ok | ok |
| test_visual_drt.py | 16 | 0 | 0 | 331.4 | 2062 | 7495 |  | ok | ok |
| test_visual_drt_evolution.py | 8 | 0 | 0 | 228.8 | 1956 | 7524 |  | ok | ok |
| test_visual_editable_legend.py | 1 | 0 | 0 | 47.7 | 1100 | 7543 |  | ok | ok |
| test_visual_expand_parity.py | 21 | 0 | 0 | 763.1 | 2697 | 7554 |  | ok | ok |
| test_visual_experiment_layout.py | 8 | 0 | 0 | 195.0 | 1544 | 7501 |  | ok | ok |
| test_visual_export_f3.py | 5 | 0 | 0 | 137.2 | 1700 | 7562 |  | ok | ok |
| test_visual_export_parity.py | 6 | 0 | 0 | 195.0 | 1631 | 7431 |  | ok | ok |
| test_visual_export_paths.py | 2 | 0 | 0 | 58.2 | 1247 | 4094 |  | 1 failed (exit 1) | ok |
| test_visual_export_preview.py | 1 | 0 | 0 | 55.9 | 1746 | 7485 |  | ok | ok |
| test_visual_figures.py | 3 | 0 | 0 | 97.0 | 1260 | 5222 |  | ok | ok |
| test_visual_hover_1128.py | 4 | 0 | 0 | 137.1 | 1423 | 7507 |  | ok | ok |
| test_visual_import_busy.py | 1 | 0 | 0 | 26.4 | 955 | 7515 |  | ok | ok |
| test_visual_kaleido_f0.py | 6 | 0 | 0 | 13.4 | 1127 | 7581 |  | ok | ok |
| test_visual_legend_everywhere.py | 4 | 0 | 0 | 162.5 | 1439 | 7555 |  | ok | ok |
| test_visual_library_1120.py | 1 | 0 | 0 | 28.4 | 1006 | 7525 |  | ok | ok |
| test_visual_library_delete.py | 2 | 0 | 0 | 39.6 | 966 | 7563 |  | ok | ok |
| test_visual_library_layout.py | 1 | 0 | 0 | 26.4 | 979 | 7524 |  | ok | ok |
| test_visual_library_resize.py | 1 | 0 | 0 | 47.8 | 1211 | 7549 |  | ok | ok |
| test_visual_open_project.py | 1 | 0 | 0 | 25.4 | 917 | 7481 |  | ok | ok |
| test_visual_overnight_a.py | 17 | 0 | 0 | 712.2 | 2494 | 2875 |  | deadline | ok |
| test_visual_phase_9b3.py | 8 | 0 | 0 | 281.3 | 1888 | 5363 |  | exit 1 | ok |
| test_visual_phase_evolution_fixture.py | 1 | 0 | 0 | 8.2 | 641 | 4212 |  | ok | ok |
| test_visual_png_dpi.py | 1 | 0 | 0 | 9.2 | 786 | 4280 |  | ok | ok |
| test_visual_project_dialogs.py | 3 | 0 | 0 | 63.5 | 1023 | 4160 |  | ok | ok |
| test_visual_rate_12b.py | 2 | 0 | 0 | 74.8 | 1482 | 5536 |  | 1 failed (exit 1) | ok |
| test_visual_rate_12e.py | 1 | 0 | 0 | 54.5 | 1274 | 3562 |  | ok | ok |
| test_visual_rate_capacity.py | 1 | 0 | 0 | 39.1 | 1223 | 3415 |  | ok | ok |
| test_visual_real_compare_timing.py | 1 | 0 | 0 | 135.8 | 1634 | 3512 |  | ok | ok |
| test_visual_reference_scale.py | 3 | 0 | 0 | 114.8 | 1432 | 5404 |  | 1 failed (exit 1) | ok |
| test_visual_render_guard.py | 1 | 0 | 0 | 53.8 | 1208 | 3186 |  | ok | ok |
| test_visual_retention_reference.py | 2 | 0 | 0 | 69.0 | 1241 | 3320 |  | ok | ok |
| test_visual_review_1110.py | 2 | 0 | 0 | 103.7 | 1277 | 3359 |  | ok | ok |
| test_visual_series_editor.py | 1 | 0 | 0 | 44.2 | 1135 | 3113 |  | ok | ok |
| test_visual_series_table.py | 1 | 0 | 0 | 62.5 | 1210 | 3173 |  | ok | ok |
| test_visual_smoke_busy_overlay.py | 8 | 0 | 0 | 241.3 | 1542 | 3249 |  | ok | ok |
| test_visual_smoke_experiment_compare.py | 14 | 0 | 0 | 389.9 | 1731 | 3430 |  | ok | ok |
| test_visual_smoke_import_library.py | 7 | 0 | 0 | 134.1 | 1445 | 5360 |  | ok | ok |
| test_visual_startup.py | 1 | 0 | 0 | 30.6 | 1245 | 5353 |  | ok | ok |
| test_visual_step7_screens.py | 3 | 0 | 0 | 100.0 | 1294 | 5351 |  | ok | ok |
| test_visual_style_f2.py | 2 | 0 | 0 | 96.8 | 1327 | 5435 |  | ok | ok |
| test_visual_ux3.py | 6 | 0 | 0 | 195.2 | 1652 | 5408 |  | ok | ok |
| test_visual_ux4.py | 2 | 0 | 0 | 87.7 | 1339 | 4019 |  | ok | ok |
| test_visual_xps.py | 4 | 0 | 0 | 96.8 | 1250 | 4739 |  | ok | ok |
| test_visual_xps_1122c.py | 6 | 0 | 0 | 218.3 | 1544 | 4992 |  | ok | ok |
| test_visual_xps_1122f.py | 1 | 0 | 0 | 39.8 | 1212 | 4145 |  | ok | ok |
| test_visual_xps_1122g.py | 2 | 0 | 0 | 79.5 | 1352 | 4761 |  | ok | ok |
| test_visual_xps_1124_tidy.py | 1 | 0 | 0 | 39.8 | 1177 | 4598 |  | ok | ok |
| test_visual_xps_analyses.py | 1 | 0 | 0 | 58.0 | 1127 | 4850 |  | ok | ok |
| test_visual_xps_background.py | 1 | 0 | 0 | 37.7 | 997 | 4952 |  | ok | ok |
| test_visual_xps_calibrate_all.py | 1 | 0 | 0 | 36.7 | 1156 | 4796 |  | ok | ok |
| test_visual_xps_calibration_check.py | 1 | 0 | 0 | 26.5 | 1069 | 4830 |  | ok | ok |
| test_visual_xps_chemical_states.py | 3 | 0 | 0 | 126.6 | 1916 | 4761 |  | ok | ok |
| test_visual_xps_compare.py | 1 | 0 | 0 | 49.0 | 1236 | 4767 |  | ok | ok |
| test_visual_xps_compare_many.py | 2 | 0 | 0 | 81.7 | 1301 | 4878 |  | ok | ok |
| test_visual_xps_diagnose.py | 2 | 0 | 0 | 68.3 | 1286 | 4915 |  | ok | ok |
| test_visual_xps_diagnose_real.py | 1 | 0 | 0 | 38.8 | 1233 | 4888 |  | ok | ok |
| test_visual_xps_fit.py | 2 | 0 | 0 | 102.4 | 1340 | 5061 |  | ok | ok |
| test_visual_xps_guide.py | 2 | 0 | 0 | 104.0 | 1319 | 4451 |  | ok | ok |
| test_visual_xps_layout.py | 2 | 0 | 0 | 106.0 | 1295 | 5473 |  | exit 1 | ok |
| test_visual_xps_profile.py | 2 | 0 | 0 | 68.8 | 1170 | 3562 |  | ok | ok |
| test_visual_xps_stepper_mockups.py | 3 | 0 | 0 | 9.3 | 474 | 3870 |  | ok | ok |
| test_visual_xrd.py | 7 | 0 | 0 | 264.0 | 1903 | 5293 |  | 1 failed (exit 1) | ok |
| test_visual_xrd_1119.py | 5 | 0 | 0 | 218.3 | 1546 | 5529 |  | 1 failed (exit 1) | ok |
| test_visual_xrd_1120_labels.py | 2 | 0 | 0 | 113.6 | 1294 | 4291 |  | ok | ok |
| test_visual_xrd_1120_layout.py | 8 | 0 | 0 | 308.5 | 1784 | 5438 |  | 1 failed (exit 1) | ok |
| test_visual_xrd_1120_semiquant.py | 3 | 0 | 0 | 189.9 | 1413 | 5293 |  | 3 failed (exit 1) | ok |
| test_visual_xrd_card.py | 5 | 0 | 0 | 135.2 | 1342 | 5462 |  | 1 failed (exit 1) | ok |
| test_visual_xrd_card_norm.py | 2 | 0 | 0 | 54.2 | 1154 | 5775 |  | ok | ok |
| test_visual_xrd_consolidation.py | 2 | 0 | 0 | 104.3 | 1304 | 5304 |  | exit 1 | ok |
| test_visual_xrd_identify_two_phases.py | 1 | 0 | 0 | 53.3 | 1203 | 5484 |  | 1 failed (exit 1) | ok |
| test_visual_xrd_layout_1128.py | 2 | 0 | 0 | 102.1 | 1268 | 5758 |  | ok | ok |
| test_visual_xrd_overlay_refs.py | 1 | 0 | 0 | 43.0 | 1240 | 5529 |  | ok | ok |
| test_visual_xrd_part_d.py | 1 | 0 | 0 | 42.9 | 1134 | 5626 |  | ok | ok |
| test_visual_xrd_ref_sticks.py | 1 | 0 | 0 | 46.0 | 1147 | 5618 |  | ok | ok |
| test_visual_xrd_refpanel.py | 1 | 0 | 0 | 57.2 | 1145 | 5593 |  | ok | ok |
| test_visual_xrd_smoothing.py | 4 | 0 | 0 | 120.7 | 1356 | 5718 |  | ok | ok |
| test_visual_xrd_stack_scale.py | 1 | 0 | 0 | 48.0 | 1135 | 5491 |  | 1 failed (exit 1) | ok |
| test_visual_xrd_ux.py | 3 | 0 | 0 | 132.0 | 1487 | 5452 |  | 1 failed (exit 1) | ok |
| test_visual_xrd_ux2.py | 9 | 0 | 0 | 289.7 | 1743 | 5705 |  | ok | ok |
