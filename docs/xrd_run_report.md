# XRD run report (Phase 11), 2026-10-27

One unattended run. Nothing was pushed; every step is a WIP commit on `main` (full list in section 6). Rules 14 / 15 / 20 apply: numbers
below come from test runs or from `tests/tool_xrd_real_summary.py` (computed from the user's files), visual statements cite a saved image in
`test-artifacts/` (git-ignored) or values read from the DOM / the Plotly figure by a test.

Design and decisions: `docs/phase_11_xrd_design.md` (sections 13 and 14 hold the defaults chosen and what still needs real-file validation).

## 1. Status per step

| Step | Status | What / why |
|---|---|---|
| **0** Phase 10 status table | **done** | `docs/phase_10_dashboard_design.md` section 14 (10.1–10.5b done; 10.6, 10.7, 10.8, 10.9, 10.10 partly, with what is missing). Commit `1ba184b`. |
| **11.1** Formats | **done** | STOE `.raw` (`RAW_1.06Powdat`) reader, **validated point by point against the ASCII export for the three pairs available** (PSD7002, PSD7004, PSD7013: intensities equal, 2θ equal within 5e-7; the tool prints `raw == ASCII export point by point: True` for each). The fourth `.raw` (PSD7010) has no ASCII twin: it reads with the same layout (4000 points, 10.000–69.985°) but is **not validated point by point**. Generic ASCII (2–3 columns, `;` / tab / comma, decimal comma, header lines, wavelength in the header) and PANalytical `.xrdml` (tested with a minimal hand-written file only). Metadata: λ(Kα1/Kα2) + source, step, range, date, name, comment; time per step and transmission / reflection are **not located** in the STOE header (stay unknown, editable). Parser version recorded. |
| **11.2** Storage | **done** | Schema v11 (`xrd_scans`, `xrd_points`, `xrd_references`), migration v10→v11 with the automatic backup, Compact (own ordered copy of the points) and `save_copy_as` tested, links to batch / sample / experiment (deleting an experiment clears the link, the scan stays), `XrdStore` with validation messages, data / meta stamps. |
| **11.3** Processing | **done** | Rachinger Kα2, holder / capillary background with scale, polynomial / SNIP / arPLS baselines with the **comparison view** (raw + baselines overlaid, residuals below), Savitzky–Golay, normalisation none / max / area / chosen peak; parameters stored per scan, results derived on read and cached. |
| **11.4** Peaks | **done** | Detection (prominence, minimum distance, plus a noise floor added after seeing the real files), pseudo-Voigt fit per window or per peak with 1σ uncertainties, peak table, Scherrer marked approximate and only with the user's K and instrumental FWHM (a number or a fitted standard scan). |
| **11.5** Phases | **done** (CIF through an optional extra) | `gemmi` chosen (single wheel, MPL-2.0, installs in 25 ms on Windows / Python 3.12) over `pymatgen` (MIT, 40 packages); added as optional extra `xrd` (also in the dev group), behind an import guard. Stick patterns from CIF (IT92 form factors, occupancy, B) or imported peak lists (CSV d, I); matching score per candidate (fraction of strong reference peaks matched within Δ2θ or Δd), wording "candidate", stick overlay under the pattern. |
| **11.6** UI | **done** | Fourth mode **XRD**; Library lists scans under their batch with the XRD tag (reference scans need no electrochemistry); Scan view with Pattern / Baseline / Peaks / Phases; x axis 2θ / d / Q (d, Q need λ); window navigator (width 10°, ◀ ▶, editable width, free zoom followed by the navigator); ☆ on every tab; import dialog (native chooser or the browser's); project menu entry. |
| **11.7** Compare | **done** | Overlay and cascade (offset, optional normalisation, labels outside the plot area); different or missing wavelengths force the d axis or leave the scan out, with a note. |
| **11.8** XRD vs potential | **done** (synthetic data only) | E from the stored value, or from the cycling data at the scan timestamp (interpolated, flagged, open markers); operando map beside the voltage profile on a shared time axis; tracking of one reflection (position, d, FWHM, area vs E / time / index) with a link gate and missed-scan limit. Real operando timestamps were not available. |
| **11.9** Dashboard | **done** | Five PlotSpec kinds (`xrd_pattern`, `xrd_compare`, `xrd_cascade`, `xrd_operando`, `xrd_peak_track`), panels render through the same functions as the views, provenance badge for the XRD processing version. **Not done:** Edit / Update-panel round trip for XRD panels (the Edit button is disabled for them). |
| **11.10** Exports | **done** | Pattern CSV and peak-table CSV (buttons in the Scan view): `#` header with file name + sha256, λ and its source, every processing parameter (also as JSON), potential and its source, parser and Kabal versions. |

## 2. What the real files showed (computed, `uv run pytest tests/tool_xrd_real_summary.py -s`)

* Every `.raw` carries Cu Kα1 = 1.540598 Å and Kα2 = 1.544390 Å at the same header positions (read from the file; source "file"). **No Mo file was available**, so the Mo case is covered by the radiation table and the same field positions only.
* The `.xy` files have no header, so they carry no wavelength: importing them needs the radiation chosen in the import dialog (never guessed).
* Reflections found (SNIP baseline, 5 % prominence plus the noise floor): PSD7004 11, PSD7010 13, PSD7002 35, PSD7013 33. Before the noise floor was added PSD7002 gave 70 and PSD7013 78 (noise bumps); the two cleaner patterns were unchanged.
* Examples of fitted positions (Cu Kα1, from the output): PSD7004 has reflections at 2θ 15.613, 18.051, 25.644, 30.170, 31.549° (d 5.6711, 4.9103, 3.4711, 2.9598, 2.8335 Å), FWHM about 0.10°; PSD7010 (pristine) at 15.555, 25.543, 30.052, 31.422° (d 5.6922, 3.4845, 2.9712, 2.8447 Å). I did not assign phases.
* The image `test-artifacts/xrd_real_pristine.png` shows the real PSD7010 pattern in the Scan view (header `ex-situ · REAL · Cu Kα1 1.540598 Å (file) · 2026-10-13 14:58:00`, 4000 points drawn, checked by a test).

## 3. Tests

* Full non-visual suite at the end: **876 passed, 10 skipped** in 11 min 15 s (`uv run pytest`, run after the last code change); `uv run ruff check`: all checks passed. Before the XRD work the last full run in `docs/overnight_report_2026-10-25.md` was 765 passed; the golden snapshots for electrochemistry were not touched and still pass.
* New files: `test_xrd_formats.py` (readers, parser vs ASCII point by point, wavelength rule), `test_xrd_processing.py` (conversions Si(111) d = 3.1356 Å at Cu Kα1 and Mo Kα1, baselines recovering areas within 2 %, Kα2 doublet, background, smoothing, normalisation), `test_xrd_peaks.py` (detection, fits with honest uncertainties, Scherrer, noise floor), `test_xrd_phases.py` (Si CIF positions and extinctions, peak lists, matching), `test_xrd_storage.py`, `test_xrd_service.py` (cache, potential from cycling, operando, tracking, exports, decimation vs full data), `test_xrd_plots.py`, `test_xrd_render.py`, `test_xrd_ui.py`, `test_visual_xrd.py`; spec examples for the five kinds in `test_plotspec.py`.
* Visual tests, one pytest process per group of at most 5 (117 tests collected, 24 groups, file order): **all groups passed** (group 0: 1 passed, 4 skipped = the opt-in benchmarks; groups 1–22: 5 passed each; group 23: 2 passed); no failure, so nothing was re-run. The XRD visual tests were run once more alone after the last code change (5 + 2 passed).
* Images read this run: `xrd_pattern_1903.png`, `xrd_baseline_1280.png`, `xrd_peaks_1903.png`, `xrd_phases_1280.png`, `xrd_cascade.png`, `xrd_operando.png`, `xrd_dashboard.png`, `xrd_real_pristine.png` (all in `test-artifacts/`).

### Things the tests and images caught (fixed)
* The first reading of the STOE header had the 2θ range / step stored consecutively; the point-by-point comparison failed and showed they are 8 bytes apart (fixed, the test now passes on three real pairs).
* Modified polynomial baseline drifted below the true background with many iterations (2–3 % area error); it now stops when the fit changes by less than 0.1 %.
* Peak tracking accepted a "peak" fitted on pure noise; a 5σ area requirement was added.
* At 1280 px the toolbars and the Phases controls overflowed and were silently clipped (the workspace hides horizontal overflow): they wrap now, and a test checks `scrollWidth <= clientWidth`.
* The baseline comparison was dominated by the peaks: the top panel is cut just above the baselines (checkbox *Show full peak height*).
* The operando colour bar overlapped the voltage panel: moved to the right edge.
* Tooltips of the ◀ ▶ buttons blocked the neighbouring button in the browser: removed.

## 4. Defaults chosen without the user

All in `docs/phase_11_xrd_design.md` section 13. The ones that most change what you see: the Kα2/Kα1 ratio is the tabulated 0.5 (the float 0.3062 in the STOE header is **not** used, its meaning is unverified); a file without a wavelength stays without one; scan type on import is `ex-situ` for every file; the window navigator starts on the full range (width field 10°); peak detection = 2 % of the range and 5 x the noise; matching tolerance 0.1°; the operando voltage profile assumes the diffractometer and cycler clocks agree.

## 5. Not done / open questions

* **Edit round trip for XRD dashboard panels** (open in the XRD view with the spec, Update panel). Needs a decision: should the panel's processing be applied to the scan permanently, or only in the session?
* **Phase 10 leftovers** (table in the Phase 10 design doc): panel menu (rename, move, duplicate, remove), lazy off-screen rendering, Cascade / Heatmap / Tracking panels for DRT, Edit of EIS / DRT panels.
* **Mo `.raw`**: please import one and check the radiation shown in the import dialog.
* **STOE header**: where do transmission / reflection and the counting time per step live? (not found; the value 480 at offset 2116 is not interpreted).
* The 0.3062 float at offset 330 of every `.raw`: do you know what WinXPOW stores there?
* **Real operando series**: the E-at-timestamp logic is tested on synthetic data; it needs one real series with its cycling experiment.
* **CIF intensities** were checked on Si only; compare with a trusted pattern of your phases before trusting the ranking.
* gemmi is MPL-2.0 (file-level copyleft, fine as a library): confirm you are happy with it as the optional extra.

## 6. Commits (oldest first, after `dcc514d`)

* `1ba184b` docs: Phase 10 status table for steps 10.1-10.10 (WIP)
* `51c81fa` docs: Phase 11 XRD design (file investigation of the STOE .raw layout, CIF library evaluation, schema v11, processing, peaks, phases, UI, tests) (WIP)
* `8ebf663` feat(11.1): XRD readers (STOE .raw validated point by point against the ASCII exports of three scans, generic ASCII, PANalytical .xrdml), radiation table, wavelength rule, 2theta/d/Q conversions (WI
* `e453f16` feat(11.3, 11.4): XRD processing (holder background, Rachinger Ka2, polynomial / SNIP / arPLS baselines with comparison, Savitzky-Golay, normalisation) and peaks (detection, pseudo-Voigt fit with un
* `68267ad` feat(11.5): reference phases - stick patterns from a CIF (optional gemmi extra, import-guarded; Si positions, extinctions and rough intensities tested), peak-list import, candidate matching with the
* `744f7dc` feat(11.2): schema v11 (xrd_scans, xrd_points, xrd_references), migration v10->v11 with backup, XrdStore (scans, points, wavelength, processing, stamps, phase library), Compact / copy / experiment-d
* `a129a28` feat(11.3, 11.8, 11.10): XrdService (cached processed patterns, holder background, potential from the stored value or interpolated from the cycling data, operando grid and reflection tracking with a
* `7526856` feat(11.9): PlotSpec kinds xrd_pattern, xrd_compare, xrd_cascade, xrd_operando, xrd_peak_track (processing group, axis, window, references, tracking), list-of-text field type, XRD processing version
* `b294d09` feat(11.6-11.8): XRD figure builders (pattern with peaks / fits / reference sticks, baseline comparison with residuals, cascade with labels outside the plot area, operando heatmap beside the voltage
* `2fe81b4` feat(11.6-11.9): xrd_render - the figure functions shared by the XRD views and the dashboard panels (pattern, baseline comparison, peak fits, compare, cascade, operando with voltage profile and scan
* `2fc9afd` feat(11.6-11.8): XRD mode - workspace with Scan | Compare | Operando, single-scan view (properties, processing, Pattern / Baseline / Peaks / Phases tabs, window navigator, stars), compare (overlay, 
* `01bb61b` feat(11): XRD visual tests, PRD entries (tables, XRD mode, phase row), design doc defaults and open validation items, opt-in summary tool for the real files, plot reset on double-click (WIP)
* `dab2fce` feat(11.6): XRD views wrap their controls (FlexBox, no clipped content at 1280 px), baseline comparison cut to the baselines (full height optional), default peak prominence 2 % and a low-significanc
* `22cec09` test(11): display decimation vs full-resolution calculations and exports (WIP)
* `fafa1e7` feat(11.4): peak detection with a noise floor (5 x the robust noise from second differences) so low-count patterns are not filled with noise bumps; on the real files 70 -> 35 and 78 -> 33 reflection
* (this report and the final design-doc update are in the commit that follows the list)
