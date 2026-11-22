# Round 1122c — run report

Six parts, committed locally per part (not pushed). Numbers below were computed in this session from the files named, or read
from test output; screenshots are in `test-artifacts/` (git-ignored).

## Part 1 — "Seed from chemical states" matching

`core/xps/line_match.py` matches library lines to a region's line ignoring case, spaces, `_{}` and a spin-orbit suffix: `P 2p3/2`,
`P 2p 3/2`, `P2p3/2`, `p 2p`, `P 2p` (and `P 2p (2)` labels) all give `P 2p`; the same for S / Cl / Ti / V 2p and d / f lines
(`Mo 3d5/2`, `Au 4f 7/2`). A PHI label with a bare trailing digit (`V 2p3`) reads as 3/2, for matching only. The library text is
stored as typed. Used by Seed, the far-from-library-energy warning, the name suggestions, Apply fit model (region lookup) and the
fit templates.

Spin-orbit, per state name: the 3/2 (5/2, 7/2) entry is the main peak; a 1/2 (3/2, 5/2) entry of the same name is the partner, never a
component — the note shows the implied splitting next to the doublet table's, amber when they differ by more than 0.1 eV (for Ti /
V 2p, whose splitting is fitted, outside the table's range ± 0.1 eV). An untagged entry is the main peak, and the Seed note says so.
A lone 1/2 entry seeds the doublet at its energy minus the table splitting, and says so (without a table splitting it is left out,
said).

No match: the error names the line looked for and the closest library lines; same-element entries whose energy lies in the
region's calibrated range are listed with "Use these by energy? Use / Cancel". Another element's entries are never offered.

Tests: `tests/test_xps_line_match.py` (30). Screenshot: `test-artifacts/xps_1122c_seed_p2p.png` (synthetic P 2p, library entries
`P 2p3/2`, `P 2p1/2`, `P2p 3/2`, `p 2p`).

## Part 2 — regions measured more than once at the same pass energy (no code change)

Read with `core.xps.formats_phi` from every `.spe` / `.pro` in `tests/data/xps/` (scratch script, not committed).

| Sample | Region | PE | Copies (file · region · acquired) | Same PE? |
|---|---|---|---|---|
| B25_05V_Dch_01 (depth profile) | Ti 2p | 55 eV | file 164 (`Ronal_01_164_13_B25_05V_Dch_01_1.pro`, FileDate 2026-11-10), regions 2, 4, 6 of each cycle; time table (s) cycle 0/1/2: r2 333/1261/2188, r4 654/1582/2509, r6 933/1860/2787 | **yes — the only case** |
| B25_035V_Dch_01 | C 1s | 55 vs 27 eV | file 120 (PE 55) and file 151 (PE 27), both 2026-11-09 | no (different PE) |

No other sample has a region twice at one pass energy.

Ti 2p copies of file 164, per cycle. Calibration: C 1s maximum moved to 284.8 eV (shift +3.10 eV in each cycle). Main peak = maximum
of the 5-point-smoothed data minus a straight line between the 5-point end means (the automatic Shirley returned NaN on these weak
windows, so a linear baseline is used here); FWHM from `measured_peak_fwhm` (capped at 3.00 eV: "3.00" means ≥ 3.0); "area" =
integral above that line. The instrument's own area table (`c/s * eV`) is given too.

| Cycle | Copy | Main peak (eV, calibrated) | FWHM (eV) | Height (c/s) | Area (linear) | File area table |
|---|---|---|---|---|---|---|
| 0 | r2 | 458.40 | 2.77 | 1512 | 9850 | 1591.96 |
| 0 | r4 | 458.00 | ≥ 3.00 | 1594 | 10534 | 1651.61 |
| 0 | r6 | 458.20 | ≥ 3.00 | 1547 | 11199 | 1765.24 |
| 1 | r2 | 458.60 | 2.38 | 1719 | 11623 | 1756.93 |
| 1 | r4 | 458.40 | 2.90 | 1757 | 12004 | 1972.32 |
| 1 | r6 | 458.40 | 2.88 | 1719 | 11809 | 1812.66 |
| 2 | r2 | 457.60 | ≥ 3.00 | 1785 | 11967 | 2072.24 |
| 2 | r4 | 458.40 | 2.61 | 1852 | 12209 | 1799.00 |
| 2 | r6 | 458.30 | ≥ 3.00 | 1835 | 13017 | 1983.67 |

Pairs (later vs first copy of the cycle): shift −0.40 / −0.20 eV (cycle 0), −0.20 / −0.20 eV (cycle 1), +0.80 / +0.70 eV (cycle 2);
height ratio 1.054 / 1.023, 1.022 / 1.000, 1.037 / 1.028; area ratio 1.069 / 1.137, 1.033 / 1.016, 1.020 / 1.088. Extra features:
the later copy, scaled to the first's area, minus the first leaves differences of +5.9 to +13.5 % and −7.0 to −14.5 % of the main
height at energies that change from pair to pair (no repeated position or sign), i.e. at the noise level of these weak windows
(Ti 2p height about 1500–1850 c/s on a mean of about 6000 c/s). **No feature that marks X-ray damage was found**; the peak
positions come from smoothed maxima on a 0.1 eV grid of noisy data and are not more precise than a few tenths of an eV.

Copy Kabal uses by default: `core/xps/samples.py` `default_copy` — lowest pass energy, then file order, then region index. All three
are PE 55 in one file, so the **first, region 2** (acquired first in every cycle). For B25_035V_Dch_01 C 1s the default is the PE 27
copy (file 151). I did not check how the Depth profile view itself picks among the three Ti 2p copies.

## Part 3 — templates, constraints, parsimony

Constraints that existed before this round (reported first, as asked):

| Constraint | Where | UI |
|---|---|---|
| Centre window (`center_min` / `center_max`) | Seed, Apply fit model (± window) | step ③ "± window (eV)" next to Seed; shown in the table Status ("centre ± 0.3 eV"); not editable per component |
| FWHM bounds | project-wide `FitLimits` 0.5–6 eV | step ③ "Smallest / Largest FWHM (eV)" |
| FWHM / centre / area / % Lorentzian fixed | per component | details ▸ "Advanced: keep values fixed, link components" |
| Links: centre + offset, FWHM equal, area × ratio | per component | same Advanced card |
| Area ≥ 0 | always (fit bound) | none (not shown) |
| Doublet splitting (fixed or range), ratio, FWHM policy | project doublet table | "Doublet table…" |

Built:

1. **Choose chemical states** checklist under Seed (matched as in part 1); only ticked states are seeded.
2. Constraint columns in the components table: `± eV` (centre window around the library energy, default 0.3), `FWHM min` /
   `FWHM max` (defaults 0.5×–1.5× the measured main peak, never above 2.5 eV unless typed; empty = project limits), `FWHM lock`,
   `FWHM link` (own / shared (region) / another component). A component ending on a bound shows "⚠ at limit (…)" in amber in Status.
   Area ≥ 0 stays a fixed bound.
3. Fit templates (`core/xps/templates.py`): line, states by name, doublet settings, line shape, constraints and links, name and
   pass energy, in the project (`app_meta` `xps_fit_templates`: **no schema migration**). Listed in step ③ and in Compare.
4. **Apply template to ticked samples**: seeds every state at its library energy + the sample's calibration, constraints, fit;
   "Remove non-significant components and refit" (default on): drop the least significant (area < 3σ, the existing rule), refit,
   repeat; then drop a component whose removal lowers the BIC. Dropped states are stored as not detected with area + 2σ as upper
   bound. Per-sample result: R², kept, dropped with bound, at a limit. Active analysis only; one pass energy (the template's);
   Preview first. The last component is never dropped (it stays flagged).

Tests: `tests/test_xps_templates.py` (9). Screenshots: `xps_1122c_constraints.png`, `xps_1122c_template_applied.png`.

Finding (not changed, pre-existing, 14b): with the **automatic** Shirley range the endpoints sit at the side minima of noisy data,
so the background ends about one noise σ low (synthetic S 2p, σ 30 c/s: background ≈ 470 c/s against a true 500). An absent state
at the edge of its window then absorbs that offset and stays (it was dropped in only 2 of 12 noise seeds; seed 1: area 44, 1σ 10). The template
test therefore uses typed window ends with 20-point averages. Open question below.

## Part 4 — Chemical states chart, charges

A. "Missing values: Gap | n.d. | Connect over gaps" (default n.d.) for Lines and Bars, "Show upper bound", a note when sample models
differ with "Apply a template to all"; PlotSpec `display.missing` / `display.show_bound`; the ☆ snapshot keeps the bounds. Source CSV
and the analysis export write `n.d.` with the bound in its own column. Unfitted / missing regions stay out of the plot and in the
"N of M" note (as before).

B. `core/typeset.py`: explicit `^{3-}`, `^3-`, `_{4}` win; `PS4 3-` → PS₄³⁻, `P2S7 4-` → P₂S₇⁴⁻, `P3-` → P³⁻, `S2-` → S²⁻, `Li+`
→ Li⁺; `P-P`, `P-S-P`, `S-S`, `Li-In` unchanged; true minus; stored text unchanged.

Tests: `tests/test_xps_nd_chart.py` (24). Screenshots: `xps_1122c_states_lines.png`, `xps_1122c_states_bars.png`.

## Part 5 — full suite, one file per process (PARTIAL: stopped for a PC restart)

Driver: scratch `run_files.py`, run with `uv run --with psutil` (psutil only for that run; `pyproject.toml` / `uv.lock` unchanged).
Order: chunk 6 of the old 8-chunk split (`test_scale_chip.py` .. `test_xps_profile.py`, all rerun), chunks 7 and 8, every visual file,
then the files touched in parts 1–4. 30-min deadline per file; no file reached it. The run was stopped by hand during
`test_visual_expand_parity.py` (not counted; it is the first of the remaining files). Driver and every child process were killed;
none was left (checked with the process list).

**90 of 157 files finished: 891 tests passed, 3 failed, 0 skipped; 67 files remain**
(`test-artifacts/logs/2026-11-22/1122c_remaining.txt`). Per-file logs: `test-artifacts/logs/2026-11-22/1122c_<file>.log`.

| file | passed | failed | skipped | time (s) | peak memory (MB) |
|---|---|---|---|---|---|
| test_scale_chip.py | 4 | 0 | 0 | 20.2 | 470 |
| test_section_cards.py | 4 | 0 | 0 | 6.1 | 235 |
| test_segmentation.py | 6 | 0 | 0 | 3.0 | 147 |
| test_series_editor.py | 14 | 0 | 0 | 46.4 | 735 |
| test_session_restore.py | 3 | 0 | 0 | 20.2 | 461 |
| test_smoke.py | 4 | 0 | 0 | 8.1 | 233 |
| test_spec_capture.py | 19 | 0 | 0 | 48.4 | 382 |
| test_storage.py | 16 | 0 | 0 | 16.1 | 463 |
| test_style_panel.py | 16 | 0 | 0 | 78.7 | 990 |
| test_ticks.py | 10 | 0 | 0 | 4.0 | 180 |
| test_typeset.py | 33 | 0 | 0 | 4.0 | 158 |
| test_ui.py | 32 | 0 | 0 | 54.5 | 918 |
| test_xps_analyses.py | 8 | 0 | 0 | 13.1 | 345 |
| test_xps_background.py | 15 | 0 | 0 | 5.0 | 188 |
| test_xps_background_ui.py | 4 | 0 | 0 | 21.2 | 468 |
| test_xps_calibrate_many.py | 10 | 0 | 0 | 35.3 | 659 |
| test_xps_calibration_check.py | 6 | 0 | 0 | 10.1 | 343 |
| test_xps_chemical_states.py | 7 | 0 | 0 | 33.3 | 584 |
| test_xps_compare.py | 9 | 0 | 0 | 28.3 | 574 |
| test_xps_compare_many.py | 2 | 0 | 0 | 16.1 | 410 |
| test_xps_core.py | 48 | 0 | 0 | 5.0 | 213 |
| test_xps_fit.py | 18 | 0 | 0 | 6.1 | 212 |
| test_xps_fit_ui.py | 19 | 0 | 0 | 81.7 | 1047 |
| test_xps_golden_local.py | 23 | 0 | 0 | 16.4 | 305 |
| test_xps_identify.py | 8 | 0 | 0 | 6.1 | 212 |
| test_xps_la_local.py | 2 | 0 | 0 | 6.1 | 210 |
| test_xps_pass_energy.py | 7 | 0 | 0 | 34.3 | 618 |
| test_xps_profile.py | 12 | 0 | 0 | 19.2 | 404 |
| test_xps_quant.py | 5 | 0 | 0 | 4.0 | 166 |
| test_xps_quant_ui.py | 5 | 0 | 0 | 30.3 | 521 |
| test_xps_samples.py | 9 | 0 | 0 | 7.1 | 242 |
| test_xps_snapshot_regroup.py | 7 | 0 | 0 | 31.3 | 580 |
| test_xps_stepper.py | 6 | 0 | 0 | 5.1 | 203 |
| test_xps_storage.py | 12 | 0 | 0 | 9.1 | 261 |
| test_xps_ui.py | 18 | 0 | 0 | 71.7 | 1044 |
| test_xps_workflow_tools.py | 16 | 0 | 0 | 57.5 | 842 |
| test_xrd_batch_suggestion.py | 8 | 0 | 0 | 7.1 | 215 |
| test_xrd_compare.py | 23 | 0 | 0 | 143.4 | 1388 |
| test_xrd_compare_figures.py | 15 | 0 | 0 | 16.2 | 322 |
| test_xrd_compare_multi.py | 5 | 0 | 0 | 32.3 | 467 |
| test_xrd_difference.py | 7 | 0 | 0 | 5.0 | 202 |
| test_xrd_evolution.py | 18 | 0 | 0 | 9.1 | 271 |
| test_xrd_formats.py | 10 | 0 | 0 | 5.0 | 157 |
| test_xrd_geometry_axis.py | 3 | 0 | 0 | 5.1 | 154 |
| test_xrd_heatmap_colour.py | 5 | 0 | 0 | 11.1 | 293 |
| test_xrd_heatmap_norm.py | 5 | 0 | 0 | 4.0 | 157 |
| test_xrd_identify.py | 9 | 0 | 0 | 4.0 | 159 |
| test_xrd_identify_real.py | 1 | 0 | 0 | 6.1 | 248 |
| test_xrd_identify_ui.py | 3 | 0 | 0 | 22.2 | 448 |
| test_xrd_integration_core.py | 28 | 0 | 0 | 6.1 | 212 |
| test_xrd_label_text.py | 4 | 0 | 0 | 13.1 | 293 |
| test_xrd_normalisation.py | 15 | 0 | 0 | 44.5 | 553 |
| test_xrd_overlay_refs.py | 6 | 0 | 0 | 13.1 | 292 |
| test_xrd_part_d.py | 20 | 0 | 0 | 8.1 | 262 |
| test_xrd_path.py | 15 | 0 | 0 | 11.1 | 283 |
| test_xrd_path_direction.py | 5 | 0 | 0 | 14.1 | 352 |
| test_xrd_peaks.py | 9 | 0 | 0 | 7.1 | 200 |
| test_xrd_phases.py | 6 | 0 | 0 | 4.0 | 161 |
| test_xrd_plots.py | 10 | 0 | 0 | 7.1 | 244 |
| test_xrd_processing.py | 14 | 0 | 0 | 6.1 | 215 |
| test_xrd_references.py | 11 | 0 | 0 | 56.5 | 790 |
| test_xrd_render.py | 10 | 0 | 0 | 13.1 | 309 |
| test_xrd_scan_order_ui.py | 1 | 0 | 0 | 11.1 | 290 |
| test_xrd_semiquant.py | 8 | 0 | 0 | 5.0 | 202 |
| test_xrd_semiquant_ui.py | 6 | 0 | 0 | 24.2 | 456 |
| test_xrd_service.py | 9 | 0 | 0 | 10.1 | 316 |
| test_xrd_smoothing_path.py | 6 | 0 | 0 | 31.3 | 569 |
| test_xrd_soc_profile_choice.py | 2 | 0 | 0 | 16.2 | 339 |
| test_xrd_state_form.py | 1 | 0 | 0 | 9.1 | 283 |
| test_xrd_storage.py | 13 | 0 | 0 | 8.1 | 212 |
| test_xrd_ui.py | 25 | 0 | 0 | 123.2 | 1484 |
| test_xrd_ux2.py | 21 | 0 | 0 | 7.1 | 237 |
| test_xrd_ux_core.py | 6 | 0 | 0 | 5.0 | 208 |
| test_xrd_ux_ui.py | 9 | 0 | 0 | 48.4 | 718 |
| test_xrd_window_axes.py | 5 | 0 | 0 | 4.0 | 156 |
| test_xrd_windows_in_q.py | 5 | 0 | 0 | 7.1 | 241 |
| test_xrd_workspace_flow.py | 15 | 0 | 0 | 67.6 | 916 |
| test_visual_1121c.py | 8 | 0 | 0 | 250.2 | 1603 |
| test_visual_1122.py | 2 | 0 | 0 | 49.4 | 1124 |
| test_visual_auto_ticks.py | 3 | 0 | 0 | 94.8 | 1450 |
| test_visual_card_uniform.py | 5 | 0 | 0 | 104.8 | 1451 |
| test_visual_compare_load.py | 1 | 0 | 0 | 30.2 | 1161 |
| test_visual_confirm_close.py | 3 | 0 | 0 | 59.5 | 1347 |
| test_visual_connection_banner.py | 2 | 0 | 0 | 31.2 | 880 |
| test_visual_current_note.py | 2 | 0 | 0 | 71.6 | 1388 |
| test_visual_dashboard.py | 6 | 0 | 0 | 187.5 | 1636 |
| test_visual_drawer.py | 2 | 1 | 0 | 77.6 | 1268 |
| test_visual_drt.py | 16 | 0 | 0 | 315.5 | 1977 |
| test_visual_drt_evolution.py | 7 | 1 | 0 | 202.6 | 1872 |
| test_visual_editable_legend.py | 0 | 1 | 0 | 49.4 | 1104 |

Failures (not yet investigated; whether new or older is still to be determined — none of these files was edited in this round):

* `test_visual_drawer.py::test_visual_drawer_is_at_most_90_vw_on_a_narrow_window` — `assert no_overflow` (the sheet-width assert passed).
* `test_visual_drt_evolution.py::test_visual_compare_one_plot_cascade_heatmap_and_tracking` — `assert len(labels) == 14`: 7.
* `test_visual_editable_legend.py::test_visual_drag_the_legend_and_edit_a_name_on_the_plot` — Playwright `Locator.text_content`
  timeout (10 s).

## Part 6

Not started (runs after the remaining Part 5 files).
