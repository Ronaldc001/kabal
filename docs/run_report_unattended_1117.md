# Unattended run of 2026-11-17: report

The run was **cut short by the usage limit**: parts A, B and C are built and committed. **Part D (XRD) has not been started**: no code
was changed for it; only the existing code was read. The full test run (`tools/run_tests.ps1`, 8 chunks) was **not run**.

## What was done

| part | commit | content | design notes |
|---|---|---|---|
| A: XPS 14e review | `901e21d` | a `.pro` joins the surface spectra of its position (one entry, views Surface spectra / Depth profile); selectable template cycle; "from cycle N use reference X" calibration rules shown on the plots and in the Cycles table; "likely over-fitting" warning for components closer than the smallest FWHM | `docs/phase_14_xps_design.md` 17.20 |
| B: XPS 14f | `35df7b2` | Compare ▸ XPS (Overlay / Stacked / Chemical states), samples in reaction-path order, surface-only solid / sputtered dashed, calibration-reference warning, Align spectra (reversible, per-spectrum shift in the legend), shares by chemical-state name (bars / vs potential), PlotSpec v4 kinds, ☆, Dashboard rendering and Edit | 17.21 |
| C: retention reference | `af7989c` | per-experiment reference cycle (fixed for the plot > panel > stored > suggestion), first-full-cycle suggestion when cycle 1 < 50 % of the median (amber until ✓ Confirm), > 110 % warning, stored in `rate_settings_json`, PlotSpec `reference_cycles`; Experiment card, Analyze, Compare, Dashboard. Fixes a bug: the Experiment card always used cycle 1 | `docs/phase_12_rate_capability_design.md` §22 |

The decisions taken unattended are listed in each design section.

## Tests run (related tests only)

| run | passed | failed | time | note |
|---|---|---|---|---|
| `test_xps_profile.py` (A) | 12 | 0 | 14 s | |
| the other XPS non-visual files (ui, fit_ui, quant_ui, background_ui, golden_local, stepper, storage, samples, fit, quant) | 117 | 0 → 2 fixed | 152 s | 2 failures were outdated test expectations (a monkeypatched signature, the import note text), fixed |
| `test_visual_xps_profile.py` | 2 | 0 | 48 s | |
| `test_xps_compare.py` (B) | 9 | 0 | 18 s | |
| `test_plotspec.py`, `test_rate_12e.py` | 93 | 0 | 13 s | after updating the pinned spec version 3 → 4 and adding the XPS examples |
| Compare / Dashboard / spec-capture regression set (9 files) | 155 | 0 | 353 s | |
| `test_visual_xps_compare.py` | 1 | 0 | 34 s | |
| `test_retention_reference.py` (C) | 7 | 0 | 6 s | |
| retention-related regression set (15 files) | 155 + 5 fixed | 0 | 296 s + 65 s | 5 failures: a variable clash in `spec_capture` (fixed in code), test expectations for the new footnotes / spec field (updated) |
| `test_visual_retention_reference.py` | 1 | 0 | 27 s | |

**Not run:** the 8-chunk full run and the visual files of the touched areas one by one, among them `test_visual_xps*.py` after B and C,
`test_visual_expand_parity.py`, `test_visual_smoke_experiment_compare.py` and `test_visual_xrd_ux.py`. Those three had their pinned
title "Retention vs cycle 1" changed to "Retention" without being run.

## Screenshots (1280 px, `test-artifacts/`, described in the design sections)

`xps_profile_1280_grouped_surface.png`, `xps_profile_1280_grouped_template_steps.png`, `xps_profile_1280_fitted.png`,
`xps_compare_1280_overlay_aligned.png`, `…_stacked.png`, `…_shares.png`, `…_dashboard.png`, `retention_ref_1280_card.png`,
`…_analyze.png`, `…_confirmed.png`.

## Left to do

1. **Part D (XRD), not started**:
   1. the Area tooltip. What was read: Area = trapezoid ∫I d2θ over each scan's whole measured range, at the end of its processing
      (after background, Kα2, baseline, smoothing; a Raw scan uses the counts as measured), in `core/xrd/processing.normalise`;
   2. the Reference peak (area) normalisation;
   3. the heatmap options (auto-fit on zoom, percentile clip, difference mode, log floor);
   4. peak-window tracking on the V2S3 series.
2. Run `tools/run_tests.ps1` (8 chunks) and the visual files of the touched areas.
3. Open questions (also in the design sections):
   - the 50 % "partial" and 110 % thresholds;
   - XPS panels follow the samples' current fits (no snapshot);
   - profiles imported as separate entries earlier today are not merged automatically;
   - XPS samples are chosen in the XPS controls, not by Library ticks.
