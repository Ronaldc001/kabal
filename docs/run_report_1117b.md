# Run of 2026-11-17 (second run): report

Four parts, one commit each (no push). Design notes: `docs/phase_14_xps_design.md` 17.23, `docs/phase_12_rate_capability_design.md` 23,
`docs/phase_10_xrd_plan.md` "10D as built".

| part | commit | content |
|---|---|---|
| 3 XRD part D (done first: the tree held its uncommitted partial work) | `9403cf4` | Area tooltip; Reference peak (area) normalisation with window, shading and missing / shifted / broadened warnings; heatmap clip, difference, noise gate, per-column normalisation; Peak windows view (area, centre, FWHM ±1σ), ☆-able; `test_xrd_heatmap_norm.py` fixed |
| 1 XPS Compare | `71c6994` | Align window default / any order / drag / no-peak box; "Calibrate all ticked samples" with preview, skip list, undo; legend that scales |
| 2 Cycle reference | `2bc4af1` | "Treat cycle N as cycle 1" (all cycling plots), obvious "Reference cycle" + "Skip partial first cycle" |
| 4 Performance | `5a7273d` | scipy imported on first use: `import kabal.ui.app` 7.5 s → 4.5 s |

## Things to know first
* **1a "at most 3 XPS samples" was not reproduced.** Code, a Panel test and a real browser (7 ticked samples → 7 traces) all drew every
  sample; real PHI files give 5–7 spectra per line. I fixed two look-alike defects (legend eating the plot; a sample lacking the region
  only noted) — see 17.23. If you still see 3, I need the sample set.
* **Greyed earlier cycles (2b) not built**: earlier cycles are hidden only. Rate settings keyed by cycle count the new numbering.
* **Capacity & CE and the Rate card have no reference cycle**, so "Reference cycle / Skip partial" is in Retention; their options carry the
  Cycle numbering box (in the Cycles section).
* The full 8-chunk `tools/run_tests.ps1` was **not run**; only the related files below.
* Reference window on the XRD pattern is typed, not dragged (open).

## Performance (measured here, idle machine)
`import kabal.ui.app`: 6.51 s → 4.51 s (`-X importtime`: scipy.signal chain was 2.3 s, loaded via `core/plotspec → core/analysis/dqdv`).
Remaining import is panel (2.3 s) and pandas (1.1 s). `KabalApp` build: 2.9–3.2 s before and after (2467 Panel objects; the XPS
section, XRD cards and Compare are the largest; not changed). I could not reproduce ~9 s; likely machine load.

## Tests
| run | result |
|---|---|
| `test_xrd_part_d.py`, `test_xrd_heatmap_norm.py`, `test_plotspec.py` | 108 passed |
| XRD related (compare, render, storage, ui, workspace, ux) | 65+ passed after updating two pinned view lists |
| `test_visual_xrd_part_d.py` (1280 px) | passed |
| XPS: `test_xps_compare*`, `test_xps_calibrate_many`, `test_xps_ui` | 37 passed |
| `test_visual_xps_compare_many.py`, `test_visual_xps_compare.py` | 3 passed |
| `test_cycle_origin.py` | 10 passed |
| cycling / spec / storage regression set (13 files) | 166 passed + 2 fixed expectations (spec fields) |
| `test_ui`, `test_figures_review`, `test_storage`, `test_migration_v6`, `test_import_extension` | 65 passed, 1 skipped |
| `test_visual_retention_reference.py` | 2 passed |
| lazy-import regression set (17 files) + `test_import_weight.py` | 258 + 2 passed |
| `test_visual_smoke_experiment_compare` | 14 passed (450 s) |
| `test_visual_xrd_ux` | 2 passed + 1 fixed (pinned "Peak windows") and re-run alone: passed |
| `test_visual_xrd_ux2` | 9 passed |
| `ruff check` | clean |

## Screenshots (1280 px, `test-artifacts/`, described from the images)
* `xrd_partd_heatmap_column_1280.png`: Compare heatmap with the new controls (mode, normalisation, scale, "Normalise each 2θ column",
  clip percentile 99, noise gate k 3) and the column-normalised map; the left strip is black (outside the data).
* `xrd_partd_peak_windows_1280.png`: Reference peak card and Peak windows card with the placeholder text box.
* `xps_compare_many_1280.png`, `xps_compare_1280_align_window.png`: seven samples; shaded blue Align window and amber "No peak in this
  window (none of the 7 spectra)" box; wrapped legend above the plot.
* `xps_compare_1280_calibrate_all_preview.png`: preview table (sample, peak, shift, now) and "Apply to 7 samples".
* `retention_ref_1280_analyze.png`, `cycle_numbering_1280_suggestion.png`, `…_applied.png`, `…_confirmed.png`: Reference cycle
  "Auto (each experiment)" with the ticked "Skip partial first cycle"; the amber suggestion "Use cycle 2"; Capacity plot with x from 1 to 5.

## Open questions
1. 1a: which samples showed only 3?
2. Greyed earlier cycles: wanted in the capacity / retention plots only (reusing the grey ✕), or everywhere?
3. Should changing N carry over the stored retention reference / excluded cycles?
4. XRD ref window: drag on the pattern plot?
5. Lazy construction of the XPS / XRD cards to cut the 3 s build?
