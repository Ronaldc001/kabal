# Phase 10 — XRD follow-up plan

One sub-letter per section (10a = Section A, 10b = Section B, …, 10h = Section H). Sections A–G as agreed (pasted by the user
on 2026-11-13), followed by the decisions taken while building them.

## A. Bug: XRD normalization in Compare has no effect
- Normalization option in XRD Compare does not change the plotted curves. Verify whether it
  works in Experiment.
- Find root cause (e.g. plot reads raw intensity column, or normalization state not propagated
  to Compare).
- Normalization must apply identically in Experiment and all Compare XRD modes (overlay,
  stacked/waterfall), except heatmap uses its own color scaling.
- Add a test: normalized max == 1 (or chosen norm) for each trace in Compare.

### 10a decisions (2026-11-13)

1. Overlay / Cascade: re-test by the user with the fixes (a kept y zoom made on counts survived a change of normalisation:
   the normalisation is now part of the figure's `uirevision`). The vs-state-of-charge view rescaled every pattern to the
   same height (cancelling any normalisation): it now uses one scale for all patterns.
2. None = raw counts, also in the difference view. New normalisation **"Counts per second"**: counts divided by the scan's
   **Counting time** (seconds per point/step), an editable field per scan (scan properties, and "Set counting time…" for
   the selected scans in the Library Actions menu). The option is disabled (tooltip says why) unless every scan shown has a
   counting time. Compared scans with different counting times under None show a visible warning. Never rescale silently.
3. Experiment card: the same "Normalise patterns to" selector as Compare, default Maximum; the ☆ panel stores and respects it.

**UNVERIFIED STOE header field.** The float 480.0 at offset 2116 of the STOE `.raw` files is **not read**: it is identical
in all 4 sample files, and their start / end header times are 480–540 s apart, so it may be the total scan time rather than
a time per step. The user will check it in WinXPOW, or measure a scan with a different counting time, before anyone reads it
automatically. Until then the counting time is entered by hand.

## B. Compare: overlay mode with CIF reference bars
- Add/fix an overlay mode where all patterns share the same y-baseline, and CIF reference sticks
  are shown below the patterns as in the existing stacked view.
- CIF reflection positions must be computed for each experiment's wavelength (Cu or Mo). If
  Compare mixes wavelengths, either offer an x-axis switch to Q (Å⁻¹) or d (Å), or show a clear
  warning and disable CIF bars in 2θ.

### 10b as built (2026-11-13, awaiting review)

- Compare ▸ XRD overlay offers the **Reference phases** section (as the cascade). Every pattern stays on one shared baseline; each
  ticked phase gets its **own lane** in a strip under the patterns, in the phase colour, named at the right edge of its lane (the
  legend lists the patterns only). Measured references drawn "as pattern" get a lane too. The strip grows with the number of
  phases (at most 40 % of the plot height).
- The same lanes replace the single shared strip of the one-scan pattern figure (Experiment workspace), so phases no longer
  overlap there either.
- Wavelength: with one wavelength the reflections are calculated for it (Cu or Mo). With mixed wavelengths the axis is switched
  to d (existing rule; Q can be chosen) and the note says the reflections are placed by d spacing, valid for every wavelength;
  their range covers the d range of **every** scan (a reflection seen only by the Mo scan is no longer cut off by the Cu 2θ
  range). The same range rule applies to the cascade.
- The ☆ overlay panel stores `references` and `measured_mode` (PlotSpec `xrd_compare` display; older panels default to none).

## C. Peak identification against selected CIF phases
- Toggle (checkbox) "Identify phases", OFF by default, in Experiment and in Compare.
- Only uses CIF phases currently checked/selected by the user.
- Peak detection on the (baseline-corrected) pattern; match detected peaks to CIF reflections
  within a user-adjustable 2θ tolerance (default ±0.15°, also allow a global zero-shift).
- Experiment view: a distinct marker symbol per phase (circle, triangle, square, diamond,
  star…, colour consistent with that phase's CIF bars) at the apex of each matched peak; legend
  lists phase → symbol. Unmatched peaks optionally marked with "?".
- Compare view: instead of symbols, faint translucent vertical bands (alpha ~0.15, phase colour)
  behind all traces centred on each reflection of each checked phase. Band width adjustable
  (slider, °2θ, default 0.3°). Overlay and stacked modes; NOT heatmap.
- Table of matched peaks (2θ obs, 2θ ref, Δ, hkl, phase, intensity) exportable to CSV.

## D. Semi-quantitative phase tracking (no Rietveld)
- Optional, toggle-based. User selects one reference peak/phase as internal standard (default
  suggestion: an LPSCl reflection).
- For each checked phase, integrate the area of its strongest matched non-overlapping
  reflection(s) and report A_phase / A_reference.
- In Compare, plot this ratio vs the experiment's associated potential (or sample order if none).
- Label clearly as "semi-quantitative (relative to internal standard)"; never display wt%.
- Rietveld is out of scope; GSAS-II-friendly export of pattern + selected CIFs as a future TODO.

## E. Persist Compare selection
- The Compare experiment selection must survive importing files, switching to
  Experiment/Dashboard and back, and app restart (persist in local settings/DB).
- If a selected experiment is deleted, remove it silently from the selection.

## F. Library: delete individual experiments
- Delete icon per experiment row inside a batch (Library list view), not only per batch.
- Clear trash icon (Lucide/Tabler "trash-2"), neutral grey, red on hover, tooltip "Delete
  experiment".
- Confirmation modal for ANY delete (experiment, batch, multi): show what will be deleted
  (names, count, techniques, number of files), state it cannot be undone, require typing "yes"
  to enable Delete.
- Deletion removes the experiment from the Kabal database; original raw files on disk are NOT
  deleted (state this in the modal).

## G. Library: multi-delete mode
- "Delete mode" toggle in the Library controls, visually distinct from Compare selection (red
  accent vs blue).
- When ON: per-row delete checkboxes appear, Compare checkboxes are hidden/disabled, and a red
  "Delete selected (N)" button appears, with the same typed-"yes" modal.
- Turning Delete mode OFF clears the delete selection and restores Compare checkboxes unchanged.

Tests (all sections): peak matching on synthetic pattern + CIF, band/marker rendering, selection
persistence across view switches and restart, delete confirmation (disabled until "yes"), DB
records removed but source files untouched.

## 10h — Section H: manual XRD baseline in the Experiment view

- New baseline method "Manual (anchor points)" alongside the existing automatic methods.
- Click on the plot to add an anchor point; click on an existing point to remove it. No dragging in v1.
- Editable table of anchor points (2θ, intensity) next to the plot; edits update the baseline live.
- Option "Snap to local minimum" (window ±0.2° 2θ, adjustable).
- Button "Start from auto baseline": seeds anchor points from the current automatic baseline so the user refines instead of
  starting from scratch.
- Interpolation: PCHIP (default) or linear. No cubic spline (overshoot).
- Non-destructive: anchor points stored per scan in the DB; raw data untouched; switching back to an automatic method keeps
  the saved points.
- Show the baseline curve and the corrected pattern; warn if the corrected intensity goes significantly negative.
- The manual baseline propagates to Compare and the saved ☆ panels like any other baseline.
- Tests: interpolation passes through all anchors, PCHIP has no overshoot on a synthetic case, persistence across reload,
  propagation to Compare.

### 10e as built (2026-11-13, awaiting review)

- The Compare selection (experiments and sample-only XRD entries) is no longer cleared when leaving Compare. In Experiment and
  Dashboard mode its ticks are hidden and the Library action bar does not act on them; back in Compare the same entries are
  ticked and shown, in the same order.
- It is stored in the project (`app_meta` key `compare_selection`, JSON `{"experiments": [...], "scans": [...]}`), so it
  survives an app restart and switching to another project and back. A project without that key (opened before 10e) takes the
  selection of the last session (`session_state.json`), in any mode.
- A deleted experiment (or an XRD entry that no longer exists or was linked to an experiment) leaves the selection silently,
  each time the Library list is rebuilt and when a project is opened.
- Imports keep the selection (the list is rebuilt from the kept ids).
- Editing a Compare panel of a Dashboard ticks that panel's experiments for the edit; when the edit ends (Update panel, Cancel,
  or leaving for the Dashboard) the user's own selection comes back.
- Changed on purpose: test `test_checkboxes_visible_only_in_compare_and_cleared_on_leave` (Phase 8g.5 asserted the clearing).
- Unchanged: "Add to comparison" from the Experiment view still replaces the selection by that one experiment (open question).

### 10f as built (2026-11-13, awaiting review)

- Every experiment row of the Library ends with a frameless trash button: the Lucide "trash-2" icon as inline SVG (no network,
  no new dependency), neutral grey, red with a light red background on hover / keyboard focus, tooltip "Delete experiment".
  The batch header's 🗑 emoji is replaced by the same icon (tooltip "Delete batch").
- One confirmation dialog (`ui/delete_dialog.py`) for every Library delete: one experiment (row trash, or the editor's
  "Delete Experiment"), a batch, the experiments of Delete mode (10g), and one dataset. It lists the count and names (first 12,
  then "… and N more"), the techniques (Library tag spelling) and the number of imported files; for experiments with linked
  XRD scans it says they stay in the project, unlinked. A red box says it cannot be undone and that the records are removed
  from the Kabal database only: the original raw files on disk are NOT deleted and can be imported again. Delete stays disabled
  until the box holds "yes" (any case, surrounding spaces ignored), checked on every keystroke; a click that slips through is
  ignored as well. Errors are shown and logged.
- After a delete the experiment leaves the Library, the open Experiment view (if it was open there) and the Compare selection.
- Storage fix found on the way: deleting a batch left its XRD scans linked to the deleted experiments, and their DRT track
  names; it now unlinks them as deleting one experiment always did.
- Not changed: deleting an XRD scan / version or reference phases (XRD view) and deleting a dashboard keep their own dialogs.

### 10g as built (2026-11-13, awaiting review)

- A "Delete mode" toggle next to the Library's collapse button: red outline and red text, filled red while on (the Compare
  ticks and the active row are blue). It works in every mode where the Library is open.
- On: each experiment row shows a red delete tick instead of the Compare tick (Compare ticks hidden, row trash buttons hidden,
  Library action bar hidden), and a red-edged box appears under the controls: the note "Delete mode: tick the experiments to
  delete." above a full-width red "Delete selected (N)" button (disabled at 0; stacked because side by side it ran past the
  Library at 1280 px). The button opens the same typed-"yes" dialog (10f). The toggle has no tooltip (Panel's Toggle has none).
- Off: the delete ticks are cleared; the Compare ticks come back exactly as they were (they are separate state and never
  touched). Deleted experiments leave both selections silently. Collapsing / expanding the Library keeps the mode and its ticks.
- Sample-only XRD entries get no delete tick (only their Compare tick is hidden); they are deleted with "Delete scan…" in their XRD properties, as before.
- Visual test `test_visual_library_delete.py` (1280 x 720): trash grey (rgb 138,141,147) at rest and red (rgb 220,38,38)
  on hover with the "Delete experiment" tooltip; the dialog's Delete disabled after "ye", enabled after "yes", the row gone
  after Delete; Delete mode: 3 red ticks, no Compare tick or trash shown, toggle filled red, "Delete selected (2)" inside the
  Library box, its dialog lists 2 experiments, Cancel deletes nothing, turning it off shows the trash buttons again.
  Screenshots `test-artifacts/10f_trash_hover.png`, `10f_delete_modal.png`, `10g_delete_mode.png`,
  `10g_delete_selected_modal.png`.

### Review of 2026-11-14: Library header and selection mode (replaces the 10g "Delete mode" toggle)

- Header `LIBRARY … [Select] [◀]`: two 32 px icon buttons with tooltips; the red "Delete mode" toggle is gone.
- The row trash shows only on row hover / keyboard focus.
- Select enters selection mode: selection ticks (accent, not red) replace the Compare ticks; a floating bar at the bottom of
  the Library "N selected · Delete · Cancel" (red only on Delete) opens the same typed-"yes" dialog. Esc or Cancel leaves it, and
  so does a completed delete; the Compare ticks come back unchanged. Code: `CatalogSidebar.select_mode` (was `delete_mode`).
- Header fields aligned: search / Group by / Technique all 32 px, the same border and radius; Group by and Technique share the
  Library width (Technique used to run 6 px past it at 1280 px). The dialog is a 520 px centered card.
- Tests: `test_library_delete_mode.py` (rewritten), `test_visual_library_delete.py` (rewritten; screenshots
  `10g_library_header.png`, `10f_trash_hover.png`, `10f_delete_modal.png`, `10g_selection_bar.png`, `10g_delete_selected_modal.png`).

### Review of 2026-11-14: Compare series editor

- A **series** is one experiment × current of a Compare cycling plot; an experiment that ran one current (or none detected) is ONE
  series whatever its number of cycles. `compare_colors.recolour` now also runs in Colour by Experiment (colours, dashes and legend
  stay the builder's) so every curve carries its series key (`meta.kabal_key`).
- The cycles of a profile / dQ/dV series are a light -> dark gradient of the series colour (`compare_colors.shade_cycles`, meta
  `kabal_cycle` / `kabal_series`); a colour picked for the series re-shades its cycles in the restyle (`app_style._style_traces`).
  This changes the default Compare look on purpose (a series of one cycle keeps its colour).
- "Series…" in Plot Options (Colour by box) and a click on a legend entry (`series_editor.LegendClickBridge`; the click no longer
  hides the curves, a double click still isolates) open a non-modal drawer: rows grouped by experiment (display names), each with base
  colour, line (As built / Solid / Dash / Dot / Dash-dot, both halves) and marker (As built / None / symbols), ↺ per row and Reset all.
  Stored in the plot's look (`curve_colors`, `curve_styles`) and so in the PlotSpec when starred. Profile, dQ/dV, Capacity & CE, Retention.
- Tests: `test_series_editor.py`, `test_visual_series_editor.py` (screenshots `review1114_series_editor.png`,
  `review1114_series_button.png`); updated on purpose: `test_compare_colors.py` (experiment mode is no longer left alone),
  `test_style_panel.py` (a hand-picked series colour shows as shades of it).
- Answers of 2026-11-14 (second round): the legend keeps Plotly's standard behaviour again (click toggles a series, double click
  isolates); the editor opens from "Series…" and from a ✎ icon next to the legend title (`series_editor.LegendEditIcon`, an HTML
  button placed over the plot, just outside the legend's top-left corner when it has no title), not from a legend click. "Shade cycles"
  (checkbox in the editor, on by default, shown only when a series has more than one cycle) is stored for the whole plot as
  `curve_styles["*"]["shade_cycles"] = False` when off (`core.plot_look.SHADE_CYCLES`); off draws every cycle in its series' base
  colour (`app_style.unshade_cycles`, before the restyle, so a picked base colour is used as is).

### Review of 2026-11-14: blocking overlay until the view has drawn

- Render guard in `kabal.html` (`body.kabal-rendering`, the same `#kabal-busy` overlay; it blocks every click). Raised at once by
  a click on a mode-switch segment that is not active (before the request reaches the server; label "Switching to Compare…"), and
  kept after every busy task that showed the overlay (heavy re-renders), with the label "Drawing plots…" once the server is done.
- It drops when: the server signalled the end of the mode switch (`BusyBridge.render_done`, bumped at the end of
  `_on_mode_switched`), nothing is busy or deferred, no Plotly draw is in flight or happened in the last 250 ms, and every
  visible plot has its SVG, on two polls in a row. Never longer than 20 s (then it drops and warns in the console).
- `tests/visual_wait.py` treats `kabal-rendering` as busy.
- Visual test `test_visual_render_guard.py`: a click on Dashboard during the Experiment -> Compare switch lands on the overlay
  and does nothing; at the moment the overlay drops there is a visible plot and none undrawn (recorded in the page). Passed 4 runs
  of 4. Screenshot `review1114_switch_overlay.png`.

### Review of 2026-11-15: one series table

- One component, `ui/series_table.SeriesTable`, for the Style panel's curve list and the "Series…" editor (layout in
  `docs/ui_style.md`, "Series table"): one help line; per experiment a header (caret, 20 px base swatch, display name with ellipsis
  and the full name in the tooltip, collapsible); one row per series (label, 20 px swatch, Line, Marker in fixed columns); "Shade
  cycles" (one setting for the whole plot) and "Reset this plot" (colours, lines, markers, gradient) at the bottom. The ↺ per row
  and the experiment-level colour bars above the groups are gone.
- Bug: in "Exp. × current" the swatches showed each series' first-cycle shade (nearly white), so the currents of one experiment
  looked alike. They now show the series' base colour (`app_style.series_base_colors`: the plot restyled with shading off), light -> dark.
- Bug: a legend name wrapped by `format_plot_legend_name` showed `<br>` in the list. `app_style.plain_text` strips markup in every
  `CurveEntry` (so the table, the Lines & markers targets and the editor), and a wrapped or cut legend name is listed in full from the
  hover data.
- Tests: `test_series_editor.py` (new: light -> dark currents, a picked experiment colour re-shades, no markup, no duplicate bar,
  one table in both places), `test_style_panel.py`, `test_visual_series_table.py` (new; real rate cell, 1280 x 800; screenshots
  `review1115_style_table.png`, `review1115_series_editor_table.png`, values `review1115_values.txt`), selectors scoped in
  `test_visual_series_editor.py`, `test_visual_style_f2.py`, `test_visual_review_1110.py`.

## 10D as built (2026-11-17, second unattended run): reference peak, heatmap options, peak windows

* **Area tooltip.** The "Normalise patterns to" selector (Compare, Experiment card) and the Processing tab's "Normalise to" say: the
  normalisation is the END of each scan's processing; Area = trapezoid ∫I d2θ over the **whole measured 2θ range of that scan**, not
  the window shown (`ui/xrd_reference_peak.NORM_TIP`, `xrd_widgets.PROC_NORM_TIP`).
* **Reference peak (area)** (`core/xrd/windows.py`): the pattern is divided by the baseline-corrected area of a 2θ window around an
  internal standard (local straight baseline through the mean of 3 points at each end; σ from the counts when known). The window is a
  **project setting** (`XrdStore.reference_window`, `app_meta`): typed in Compare ▸ "Reference peak" (shown when the choice needs it) or
  next to the Experiment card's selector; it is shaded on the pattern plots and stored in the PlotSpec (`display.norm_window`,
  `heatmap.ref_window`, `analysis.ref_window`). `ProcessingParams.norm_window`, `normalise = ref_area`. **Warnings** on every figure that
  uses it (`reference_warnings`): peak missing (area ≤ 0 or below 3σ), **shifted** (centre farther than a quarter of the window from the
  median) or **broadened** (FWHM above 1.5 × the median); a pattern without the peak is not judged for shift / width.
* **Heatmap**: the colour limits are the (100 − p)- and p-th percentiles of the values in the 2θ window shown (p = 99 by default,
  editable); **Difference to a reference scan** (diverging blue–white–red, centred at 0, linear, symmetric); colour scale Linear / √ /
  Log where √ and Log have a **noise gate**: values below k × noise (k = 3 by default; noise = robust scatter of the second differences)
  are gaps drawn **black**; **Normalise each 2θ column** divides each column by its own maximum over the scans (0–1, linear), columns
  whose maximum is below the gate are black; not combined with Difference. PlotSpec `heatmap.{clip_pct, mode, ref_scan_id, column_norm,
  noise_k}`. The colour scale follows the 2θ window of the navigator (a Plotly drag-zoom does not re-fit it).
* **Peak windows** (view "Peak windows", kind `xrd_window_track`, ☆-able): named windows `name: from–to` (one per line, project setting)
  → baseline-corrected area (÷ the reference peak's area when set), centre and FWHM (pseudo-Voigt fit) with ±1σ against potential, path,
  time or scan index; measured on each scan's processed pattern before any normalisation.
* **Not done:** dragging the reference window on the pattern plot (typed only); an asymmetric reference-peak check; the column mode with
  the √ / log scales (it is linear 0–1).

## Round of 2026-11-19 / 20 (built, awaiting review; run report `docs/run_report_1119_xrd.md`)

### Heatmap colour control (Part 1)

* **Saturate above (% of max)** (slider 5–100 %, 100 = off; Compare ▸ Heatmap): the top of the colour scale is that share of the maximum
  relative intensity shown, converted through the √ / log scale (`core/xrd/heatmap.scaled_level`, `colour_range`). While it is below 100 %
  it replaces the clip percentile, which is greyed out; the note under the slider says which top is in effect. The colour bar is marked
  "≥ x %" at its top.
* **Two scales** (One scale | Two scales, "Split at (% of max)", default 20 %): one Plotly colour scale made of two maps
  (`two_scale_colorscale`): Viridis below the split, a light-pink → dark-red ramp above, each with its own gradient. The split is a tick
  with its percentage on the bar; with two scales the bar moves right (x 1.12) so that label sits between the plot and the bar.
* Neither applies to the difference map. PlotSpec `heatmap.{saturate_pct, colour_mode, split_pct}`.

### Several reference files at once (Part 2)

* Compare ▸ Reference phases and the workspace's Phases tab take several CIF / peak-list files in one pick. Each is added on its own
  (`XrdService.add_reference_files`); a bad file is reported with its reason and never stops the others. A typed name applies to a single
  file only; with several, each is named after its file.

### Scan order (Part 3)

* "Order scans by" (Compare ▸ View, a dropdown): **Potential** (default) | **Reaction path** | **Acquisition order**, for the cascade,
  "vs state of charge" and the heatmap; PlotSpec `display.order`. `core/xrd/path.scan_order`.
* Reaction path = pristine → discharge (potential falling) → charge (rising), per cycle (11g.2), labelled `P 1.65`, `D 0.50`, `D −0.40`,
  `C 0.50`, `C 2.10` (pristine now shows its potential when it has one). A scan without a state is labelled amber and placed last.
* Cascade: the traces in that order, the label in front of each scan name. Heatmap: one row per scan (also scans without a potential),
  the labels as y ticks. "vs state of charge": Potential keeps the shared voltage axis; Reaction path / Acquisition order stack the
  patterns in that order with the labels as ticks, and the voltage profile keeps its own voltage axis with markers named by the labels
  (one potential can occur on both branches).
* Changed on purpose: the cascade under "Potential" is sorted by potential (it followed the list order before).

### Section C extended: Identify peaks (Part 4)

* "Identify peaks" (off by default) in Compare ▸ Reference phases (cascade and "vs state of charge") and in the workspace's Phases tab,
  against every checked reference: CIF phases and measured reference spectra (a scan is never its own reference). Pure core:
  `core/xrd/identify.py`; widgets `ui/xrd_identify.IdentifyControls`; drawing `xrd_plots.draw_peak_marks`.
* Peaks: the processed pattern drawn, the Peaks-tab defaults (prominence 2 %, 0.2°, counting test k = 3). Matching in **Q**: the tolerance
  is typed in degrees 2θ for Cu Kα1 (default ±0.15°) and converted to a Q window at each reflection, so Cu and Mo agree. Optional zero
  shift (degrees 2θ, subtracted from the observed positions) with "Estimate from known phases" (median offset of the known phases' lines
  within ±0.3°).
* Score = (0.6 · coverage + 0.3 · coherent shift + 0.1 · intensity) / (0.9 + 0.1 when the intensity term is on and testable):
  coverage of the k strongest expected lines inside the range (k = 5; up to 2 misses cost half); coherent shift = spread of Δd/d against
  the tolerance (one line: neutral 0.5; full weight from 4 lines, a third with 2), the mean Δd/d reported as the implied lattice change;
  known phases take their peaks first and the others are matched on the rest; a peak claimed by several phases counts 1/n for each and is
  ambiguous; intensity agreement switchable. Phases at or above the threshold (0.5), the known ones and those chosen in "Always show"
  are drawn.
* Display: one symbol per phase in the colour of its reference bars (symbol by position in the checked list); several phases on one peak
  are stacked; ambiguous = hollow, all candidates in the hover; unexplained peaks "?". The ranked list (known first, bold = drawn, with what
  each score is made of) and the table (2θ obs, 2θ ref, Δ, hkl, phase, score) are under the controls; CSV export of every identified
  scan with the settings and the caveat "A positional match is a hint, not proof". PlotSpec `analysis.identify` on `xrd_pattern`,
  `xrd_cascade`, `xrd_soc`.
* Not done: the faint vertical bands per phase in Compare (plan section C) — Compare uses the same symbols as the Experiment view.
