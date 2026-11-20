# Run report 2026-11-19 / 20: legend mode, display names, XRD Parts 1–4

Rules 14 / 15 / 20 apply: every number below was computed in this run or read from a log / screenshot saved in this run (paths given);
screenshots are in `test-artifacts/` (git-ignored) and were looked at before being described.

## Commits (main, not pushed)

```text
3801929 Test: the template sidebar holds only the zero-size bridges (busy overlay, Edit legend toggle), no inspector
fa8e932 Test: Scan properties has State and Cycle again (the user's item 4 of 2026-11-20 reverses the chips-only rule)
b40da4a XRD reaction path direction: Pristine → Discharge → Charge | Pristine → Charge → Discharge | Auto
9e4860c File-name parser: Disc / Dis / Dist / Chg / Chrg / Cha, "Dis To Cha" = charged, 1:1M ratios, composition before the batch, "1.65 V"
30be575 XRD scan properties: State and Cycle fields, one stored value with the chips and the Library's "Set state…"
08d5b3f Library: every row tickable in "Select to delete" mode (XRD scans, XPS samples); the header button is a trash icon
af51c9a WIP: XRD "Identify peaks" against the checked references (Compare cascade / vs state of charge, workspace Phases tab)
a126a9f XRD scan order: Potential | Reaction path | Acquisition order in the cascade, "vs state of charge" and the heatmap
9dda96d XRD reference phases: several CIF / peak-list files at once
fc168c8 XRD heatmap: split label clear of the plot; the clip percentile greyed out while saturating
3db1783 PlotSpec example of xrd_heatmap lists the new colour settings (saturate_pct, colour_mode, split_pct)
8007096 XRD heatmap: manual saturation and a two-scale colour bar
4641f9b Labels: a name read from the file is not a display name (schema v19, experiments.name_source)
af8c28a Legend: standard clicks in normal mode, dragging and renaming only in "Edit legend" mode
```

## What was built

### (a) Legend: standard clicks, "✎ Edit legend" mode

* Normal mode: a click on a legend entry hides / shows the curve, a double click isolates it (Plotly's standard). The plot's config has no
  legend edits.
* A small "✎ Edit legend" button under each legend (`ui/legend_mode.LegendModeBridge`, one bridge for the app; each `StyledPlotly`
  carries the class `kabal-sp-<n>`) switches that one plot into edit mode: drag the box, click a name to rename it; "✓ Done" leaves it.
  Position and names are stored in the look / PlotSpec as before. Experiment, Analyze, Compare and Dashboard (every `StyledPlotly`).
* Screenshots: `legend_mode_normal.png` (the outlined "✎ Edit legend" pill under the legend's bottom-right corner),
  `legend_mode_editing.png` (the same pill filled dark blue, "✓ Done"), `legend_mode_done_click.png`. Values (`legend_values.txt`): the
  plot's `edits.legendPosition` was false in normal mode and true in edit mode; after Done a click on "Renamed cell" set its 4 traces
  (and the 8 "Cell 1" traces of its group) to `legendonly`.

### (b) Labels: a name read from the file is not a display name

* Precedence: per-plot legend name > display name typed or confirmed by the user > "Batch · Cell" > the stored (file) name > id.
* Schema **v19**: `experiments.name_source` (`none` | `file` | `user`) and `name_confirmed`; real migration with the automatic backup.
  Existing names: generated → `none`; a name matching the base name or the start of a member file's name (case and separators ignored) →
  `file` (unconfirmed); any other name → `user` (it was typed in the metadata editor). Every decision is archived in
  `app_meta['v19_name_sources']`.
* Metadata editor: typing the Display Name sets `user`; a file-read name is shown amber under the field with "Use as display name".
  Editing the description no longer overwrites a typed or file-read name (it used to replace any name with the generated one).
* `test_requirements::test_warning_label_uses_render_time_experiment_label` and
  `test_xrd_ui::test_compare_plots_what_has_data_and_lists_the_experiments_without` pass again. The expectations changed on 2026-11-19
  morning for the opposite rule (`test_phase8g3_features`, `test_series_editor`) are back to batch · cell.

### XRD Part 1: heatmap colour control

See `docs/phase_10_xrd_plan.md`, "Round of 2026-11-19 / 20". Values read from the figure (`xrd1119_values_part1.txt`, √ scale, synthetic
3-scan project): default colour range 0.125–0.348; with saturation at 50 % the top became 0.571 (the default clip percentile already
saturated lower than 50 % of the maximum on the √ scale, so 50 % RAISED the top) and the bar carried "≥ 50 %"; with two scales the colour
scale had 17 stops (10 Viridis + 7 red) and one split tick "20 %". The "20 %" label's left edge is 5.5 px right of the plot area
(measured at 1280 px). With the slider below 100 % the clip-percentile field is disabled and the note reads "In effect: saturation at
50 % of the maximum (the clip percentile is not used while the slider is below 100 %)".
Screenshots: `xrd1119_heatmap_saturate_controls.png`, `xrd1119_heatmap_saturated.png`, `xrd1119_heatmap_two_scale_controls.png`,
`xrd1119_heatmap_two_scale.png` (Viridis up to a black "20 %" tick, red above, "≥ 50 %" over the bar), `xrd1119_heatmap_page_1280.png`.

### XRD Part 2: several CIF files at once

Both uploads take several files; each is added on its own. Browser check (`xrd1119_values_part2.txt`): two peak lists chosen in one pick
through the real file input → "Added 2 references to the library: 'PhaseA_1119', 'PhaseB_1119'." Screenshot
`xrd1119_refs_multi_upload.png` ("2 files" in the chooser, both listed). Two CIF files at once are covered by a unit test (gemmi).

### XRD Part 3: scan order

Values read from the figures (`xrd1119_values_part3.txt`; the visual project's three scans have no state, so every label is amber "?"):
cascade labels `? 0.10 · x0`, `? 0.90 · x1`, `? 1.50 · x2` in `#b45309`; "vs state of charge" y ticks `? 0.10`, `? 0.90`, `? 1.50`;
heatmap y ticks `? 0.10 · x0` … Unit tests check the user's example order and labels (`P 1.65`, `D 0.50`, `D −0.40`, `C 0.50`,
`C 2.10`, then the unknown scan). Screenshots `xrd1119_order_{cascade,soc,heatmap}_{control,path}.png`. The selector is a dropdown in
the View section: three buttons did not fit the side panel at 1280 px (the first try cut off "Acquisition order").

### XRD Part 4: Identify peaks

Design and score in `docs/phase_10_xrd_plan.md` (section C extended). Browser checks:
* Compare cascade (`xrd1119_values_part4.txt`): with a Si-like peak list and an unrelated phase ticked, the Si list scored 0.77 ("2 of 3
  strongest found · Δd/d +0.08 % (expanded, spread 0.07 %) · intensity 0.98") and was drawn; the other scored 0.00 and was not drawn. The
  top scan (x2, its first peak at 28.6° by construction of the test project) got "?" instead: 0.16° from Si (111) at 28.44°, outside
  ±0.15°. Screenshots `xrd1119_identify_cascade.png`, `xrd1119_identify_controls.png`, `xrd1119_identify_results.png`.
* Workspace Phases tab (`xrd1119_values_part4_workspace.txt`): a red ● on both peaks above their 2θ labels, a legend entry per phase.
  Screenshots `xrd1119_identify_workspace_plot.png`, `xrd1119_identify_workspace_controls.png`.

**On the user's V2S3 / LPSCl series** (`tests/test_xrd_identify_real.py`, local files, values in `test-artifacts/xrd1119_real_identify.txt`).
No CIF file exists in the repository or in its project files (checked read-only: no reference library in any `.batdb` of the repo), so
the references were the series' own MEASURED spectra: PSD7004 (LPSCl, marked known present) and PSD7013 (V2S3 reagent); processing SNIP;
tolerance ±0.15°.

See `test-artifacts/xrd1119_real_identify.txt`. B21 pristine: LPSCl (known) score 0.93, 4 of 5 strongest found, Δd/d +0.39 % (spread 0.03 %), zero-shift estimate −0.165°; V2S3 reagent 0.64 (2 of 5). V2S3-Li2S mix: LPSCl 0.59 (2 of 5), V2S3 reagent 0.59 (3 of 5); 36 peaks, 14 unexplained.

Reading of these numbers (not a conclusion about the samples): a measured reference's "reflections" are the peaks detected in that scan,
so a reagent with an impurity carries the impurity's lines too. Phases with 2 of their 5 strongest lines found still reach ~0.5–0.6,
because two coherent lines and good intensities lift the score (see the open questions). In the B21 pristine composite the LPSCl lines
sit at Δd/d +0.39 % with a spread of 0.03 %, and the zero-shift estimate is −0.165°: a constant 2θ offset (sample height) and a lattice
expansion both move the lines; the estimate should be applied (or the offset checked) before reading Δd/d as a lattice change.

## Tests

| Run | Result |
|---|---|
| XRD + PlotSpec + Library, 9 groups of ≤ 5 files | all passed after 1 fix (stale test: no State field in the form) |
| run_tests.ps1 chunks 1–8 | 198 / 268 / 353 / 153 (1 skipped) / 282 (10 skipped) / 322 / 278 / 217 passed, 0 failed (chunk 6 after 1 fix: the sidebar now holds two bridges) |
| Library visual | library_1120 1, library_delete 2, library_layout 1 passed; library_resize failed once (relayout timing after the drag), then passed twice |
| XRD visual | xrd 7, xrd_1119 5, xrd_card 5, card_norm 2, consolidation 2, overlay_refs 1, part_d 1, smoothing 4, ux 3 passed; xrd_ux2 9 passed after a locator fix (the chip menu's "Discharged" and the new State field's option share the label; the test now clicks the visible one) |

## Open questions

1. **v19 migration of existing names.** Names that match a member file are now "read from the file" (amber, one click to confirm);
   others are kept as typed. Is that the split you want, or should every existing name start unconfirmed?
2. **Identify peaks: weights and threshold.** Coverage 0.6, coherent shift 0.3, intensity 0.1, threshold 0.5 are my defaults. On your
   series a phase with 2 of 5 lines found scores ~0.5–0.6 and is drawn. Raise the threshold (0.65?), require a minimum coverage, or keep
   it and rely on the ranked list?
3. **Measured references** in Identify use the reference scan's detected peaks (the Peaks-tab defaults). With CIF files of V2S3, Li2S
   and LPSCl the ranking would be much more meaningful: could you add them to a project (several at once now works)?
4. **Zero shift vs lattice change**: the estimate uses the known phases only. Should a scan's zero shift be stored with the scan (so
   every view uses it), rather than typed per figure?
5. **Compare bands** of plan section C (faint vertical bands per phase) were not built: Compare uses the same symbols as Experiment.
   Still wanted?
6. **Cascade under "Potential"** is now sorted by potential (it followed the list order). Keep?
7. **Pristine label** now shows its potential ("P 1.65"), also in phase evolution and peak tracking. Keep everywhere?
8. **Heatmap note** in Reaction path / Acquisition order: the wider left margin for the labelled ticks cuts the normalisation note above
   the plot at 1280 px (`xrd1119_order_heatmap_path.png`: "…divided by its area over 20"). Shorten the note or wrap it?
9. **Two-scale colours**: Viridis below, red above. Another pair (e.g. greys below, Viridis above)?

## Addendum 2026-11-20: reaction path from the top down, Y-axis labels

- **Order**: under "Reaction path" the cascade, the stacked "vs state of charge" and the heatmap rows read from the TOP down: pristine,
  then (discharge first) discharged scans by decreasing potential and charged scans by increasing potential; charge first swaps the two
  branches; scans without a state last, amber (`core.xrd.path.path_order`, unchanged). "Acquisition order" also reads from the top;
  "Potential" keeps the lowest potential at the bottom (an axis).
- **Y-axis labels** (`Potential labels` | `Relative intensity` | `Sample name`, PlotSpec `display.y_labels` for `xrd_cascade`,
  `xrd_soc`, `xrd_heatmap`): Potential labels = one tick per trace at its offset baseline, "Pristine", "D 0.50 V", "C 1.65 V" ("D1 …"
  with several cycles, "?" amber without a state), no numeric scale, the names stay on the right; Relative intensity = as before;
  Sample name = the names as ticks, nothing on the right. Shown for the cascade in every order, and for "vs state of charge" and the
  heatmap when they are stacked (Reaction path / Acquisition order).
- **Defaults**: a new comparison starts with Reaction path + Potential labels. A panel saved before keeps its look (`y_labels`
  missing = Relative intensity; `order` missing = Potential).
- **Screenshot** (`tests/test_visual_xrd_1120_labels.py`, 1280 px, `test-artifacts/xrd1120_*.png`, values in `xrd1120_values.txt`):
  the user's real patterns, but the repository has no discharged / charged scan of the series, so the states and potentials were TYPED
  BY THE TEST: B21 pristine = pristine, V2S3-Li2S mix = D 0.50 V, LPSCl = C 1.65 V, V2S3 reagent = no state.
  Seen in the images: the cascade ticks read Pristine, D 0.50 V, C 1.65 V, ? (amber) from top to bottom, each at its trace's baseline, the
  names on the right; the heatmap rows and the "vs state of charge" stack show the same four ticks in the same order. With the names on
  the right the cascade's plot area is narrow in the Compare card at 1280 px (about 210 px of 520 px, `xrd1120_cascade_potential_labels.png`);
  with "Sample name" it is wider. The left ticks of "Sample name" show "V2S3" as typed, the right labels typeset it "V₂S₃".

## Addendum 2026-11-20 (second round): label text, Export preview

- **Label text** (`State + potential` default | `Potential only` | `Display name` | `Full name` = the file name without its extension),
  PlotSpec `display.label_text` for the cascade, "vs state of charge" and heatmap; `display.side_names` ("Also show names on the right",
  off by default with Potential labels). Labels longer than 16 characters are cut with "…" (about 20 % of a 560-px plot at the 11-px
  tick font); the full text is in the hover of the trace (cascade, stack) or of the row marker (heatmap). Tick labels are typeset
  (V2S3 → V₂S₃), in these figures and by the app's restyle for any plot with tick texts. Commit `4013ca9`.
  Screenshots (`tests/test_visual_xrd_1120_labels.py`, same typed states as above): `xrd1120_heatmap_page_1280.png` shows the rows
  Pristine, D 0.50 V, C 1.65 V, ? (amber) from the top; `xrd1120_heatmap_full_name.png` shows the file names cut, e.g.
  "PSD7010_2026_10…"; `xrd1120_cascade_potential_labels.png` has no names on the right and the plot fills the card;
  `xrd1120_cascade_sample_name.png` shows "V₂S₃-Li₂S mix" and "V₂S₃ reagent" typeset on the axis.
- **Export preview**: the ⤓ dialog shows the export figure itself, drawn at its real size and scaled down into a 400 × 320 box (never
  up), at the preset's aspect; next to it the text sizes in pt (axis titles, tick labels, legend, plot title, annotations), line width
  and marker size in pt, and the dpi; every change redraws it. Every text of an export is now set to its size in pt
  (`plot_export.physical_text_sizes`; before, the builders' screen sizes were only scaled by the template ratio, so a Full-slide export
  kept 8-pt-like text). "Save as template" stores the adjusted look with the chosen size and dpi as a new project template (listed in
  the Style panel). Screenshots (`tests/test_visual_export_preview.py`, values in `export_preview_values.txt`): Single column shown at
  100 % (321 × 241 px), Full slide at 31 % (1280 × 720 px figure in a 400 × 225 box), tick 18 pt / axis titles 20 pt read back as
  24 / 26.667 px in the preview and in the downloaded SVG (font sizes 24.0 and 26.67 px, width 1280 px).
- **Open question**: the sizes are physical points, so changing the size preset does not change them (10.5-pt ticks on a 33.87-cm slide
  look small). Should a preset also bring its own default sizes (e.g. the `Slide 16:9` template's) when chosen, or stay as now?
