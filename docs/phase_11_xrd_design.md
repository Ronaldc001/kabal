# Phase 11 — XRD (STOE WinXPOW data): design

Status: written at the start of an unattended run (2026-10-27) and updated as steps were implemented.
Rules 14 / 15 / 20 apply: statements about the data below were read from the user's files in this session (`tests/data/local_xrd`,
git-ignored); statements about code were read in this session; anything else is marked **to verify**.

Contents: 1 Decisions · 2 What the user's files contain · 3 Formats (11.1) · 4 Wavelength rule · 5 Storage (11.2) ·
6 Processing (11.3) · 7 Peaks (11.4) · 8 Phases (11.5) · 9 UI (11.6–11.8) · 10 Dashboard (11.9) · 11 Exports (11.10) ·
12 Tests · 13 Defaults chosen without the user · 14 Still needs real-file validation.

---

## 1. Decisions given by the user (final)

* XRD scans belong to a **batch / sample** and need **not** have electrochemistry (references: precursor, pristine).
  Scan type: `reference | pristine | post-mortem | ex-situ | operando`. Optional link to an experiment, a potential E (V, with
  the reference electrode as stored) and/or a timestamp.
* Radiation: Cu and Mo both occur. λ(Kα1), λ(Kα2) are read from the file when present, otherwise the user sets them (per scan
  or per import batch). **Without a wavelength: 2θ display only, with a visible warning; d / Q axes, conversions, Scherrer,
  CIF matching and mixed-radiation overlays are disabled.** λ(Kα1), λ(Kα2), the Kα2/Kα1 ratio and the *source* of λ
  (`file` / `user`) are stored.
* A `.raw` reader only if it can be validated point by point against an ASCII export of the same scan (done, section 2).
* Everything is non-destructive: processing parameters are stored, results are derived on read and cached. Display may
  downsample; computations and exports always use the full data.

## 2. What the user's files contain (read in this session)

`tests/data/local_xrd/` (git-ignored: `tests/data/local_xrd/` is in `.gitignore`):

| file | size | note |
|---|---|---|
| `PSD7002_V2S3-Mix.raw` + `.xy` | 35 840 B + 80 000 B | pair |
| `PSD7004_2026_10_06_LPSCL_RC.raw` + `PSD7004.xy` | pair (same scan number) |
| `PSD7013_V2S3_reactivo.raw` + `.xy` | pair |
| `PSD7007.xy` | ASCII only |
| `PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw` | binary only |

**ASCII `.xy`:** CRLF text, two whitespace-separated columns (`   10.000      201`), 4000 lines, no header, 2θ from 10.000 to
69.985 in steps of 0.015, integer counts, no esd.

**Binary `.raw` (STOE WinXPOW, magic `RAW_1.06Powdat`):** 35 840 bytes in all four files. Layout read (little endian):

| offset | content | evidence |
|---|---|---|
| 0 | ASCII `RAW_1.06Powdat`, NUL-terminated | all four files |
| 16 | date/time text `05-Oct-26 15:49` (dd-Mon-yy HH:MM) | all four |
| 32 | scan/sample name text (e.g. `2026_10_05_V2S3-Li2S_1-1M_MIX_RC`), followed by a comment text (`heat`, `first heat`, `r 2days first heat`, or none) | all four |
| 322 | float32 λ1 = 1.540598 (Cu Kα1), float32 λ2 = 1.544390 (Cu Kα2) | identical in the four files; equal to the tabulated Cu values |
| 330 | float32 0.30616 | meaning **not verified** (looks like a Kα2/Kα1 ratio; the tabulated Cu ratio is about 0.5): stored in the metadata as an unverified raw value, **not used** |
| 2092 / 2100 / 2108 | float32 2θ start 10.0 / end 69.985 / step 0.015 | identical in the four files; 4000 points = (end − start) / step + 1 |
| 2116 | float32 480 | meaning **not verified** (not used) |
| 2560 | 4000 × int32 intensities | **equal to the `.xy` column 2, point by point, for the three pairs** (3102, 3104, 3113) |
| 18560 … | further bytes (not decoded) | not needed |

Every file read here has the Cu Kα1/Kα2 values; no Mo file was available, so the Mo case is covered by the same field
positions **assumed** for other anodes (to verify with a real Mo file, section 14). The transmission / reflection mode and the
counting time per step are not located in the header (unverified values above are not interpreted); they stay editable
metadata (mode `unknown`).

## 3. Formats (11.1)

`core/xrd/formats.py` (no Panel, no DuckDB): `parse_xrd_file(path) -> ParsedScan`, with `XRD_PARSER_VERSION` recorded.

* **STOE `.raw`** (`RAW_1.06Powdat` only; any other magic or an inconsistent layout is an error that asks for an ASCII export).
  Validation inside the reader: file long enough, point count from start/end/step is an integer, intensities non-negative.
* **Generic ASCII** (`.xy .dat .xye .txt .csv`): 2 or 3 columns (2θ, I[, esd]), whitespace / comma / semicolon, `#` or `;`
  comment lines kept as header text, decimal comma tolerated only when unambiguous. A non-monotonic 2θ column is an error.
  λ is read from header lines of the form `wavelength = 1.5406` / `lambda: 0.7093` / `Cu Ka` when present.
* **PANalytical `.xrdml`** (XML): `positions 2Theta` start/end (or `listPositions`), `counts` / `intensities`,
  `usedWavelength` (Kα1, Kα2, ratio), `commonCountingTime`, sample id, start timestamp, scan `mode`.
* Metadata extracted when present: λ(Kα1/Kα2) + source, step, range, time/step, mode, sample name, date.
* The file's sha256 and name are stored with the scan (`file_hash`, `source_filename`).

## 4. Wavelength rule

`Radiation` table (tabulated Kα1 / Kα2 / ratio, user-selectable presets): Cu 1.540598 / 1.544390, Mo 0.709300 / 0.713590,
Co 1.788965 / 1.792850, Cr 2.289700 / 2.293606, Fe 1.936042 / 1.939980, Ag 0.559421 / 0.563813; ratio default 0.5 (tabulated for
Rachinger; **user adjustable**). `wavelength_source` ∈ `file | user | none`.
`require_wavelength(scan)` raises `WavelengthRequired` (message for the user). Functions that need λ call it; the UI disables the
controls and says why. Scans with different λ in one comparison force the d or Q axis (11.7); a scan without λ cannot be on
such an axis (it is listed with a note and left out).

## 5. Storage — schema v11 (8d moves to v14: v12 is the reference-electrode migration, v13 the composition)

Canonical DDL in `storage/schema.py` (`XRD_SCANS_DDL`, `XRD_POINTS_DDL`, `XRD_REFERENCES_DDL`), migration `v10 → v11`, added to
`SCHEMA_TABLE_STATEMENTS` (so Compact copies them) and `CANONICAL_PRIMARY_KEYS`; the automatic backup before migrating already
exists in `ProjectDatabase.open`.

* `xrd_scans`: id, name, batch, sample name, scan type, optional `experiment_id`, potential (V) + its source
  (`user | cycling`) + reference electrode text as stored, acquisition timestamp, file name / sha256 / format / parser version,
  radiation + λ1 + λ2 + ratio + source, step, range, time/step, mode, point count, notes, `meta_json`, `processing_json`
  (the stored processing parameters), timestamps.
* `xrd_points`: (scan_id, point_index) → 2θ, intensity, optional esd.
* `xrd_references`: the project's phase library (name, source `cif | peaklist`, file name / sha256, the CIF text or the peak list
  as JSON).
* Ids: `XRD-0001…` from a counter in `app_meta` (like experiments) — human readable.
* `delete_scan` removes the points in one transaction (no foreign keys, like the rest of the schema).

## 6. Processing (11.3)

All pure functions in `core/xrd/processing.py`; a frozen `ProcessingParams` dataclass (JSON round trip) holds the parameters;
`process(scan, params, background_scan=None) -> ProcessedPattern` returns raw, background-corrected, baseline, smoothed and
normalised arrays plus the parameter echo. Order: **empty-holder subtraction → Kα2 stripping → baseline → smoothing →
normalisation**. Each stage is optional.

* Kα2 stripping: Rachinger on a uniform grid (shift of the Kα2 pattern in 2θ per point from the Bragg angle of the λ ratio).
  Needs λ1, λ2 and the ratio.
* Holder / capillary background: `I − s · I_bg` with a scale factor, background interpolated onto the scan's 2θ grid
  (only over the common range; outside it the subtraction is not applied and the result is flagged).
* Baselines: polynomial (order, iterative clipping), SNIP (iterations, with LLS transform), arPLS (λ, ratio). The Baseline tab
  shows a **comparison view**: raw + several baselines overlaid, residual (raw − baseline) below.
* Smoothing: Savitzky–Golay (window in points, order).
* Normalisation: none / max / area / chosen peak (2θ position).
* Cache: derived results keyed by (scan data stamp, parameter hash) in an LRU in `storage`.

## 7. Peaks (11.4)

`core/xrd/peaks.py`: detection (`scipy.signal.find_peaks` on the corrected pattern, prominence relative to the signal span,
minimum distance in degrees); pseudo-Voigt fit per peak or per window (`scipy.optimize.least_squares`, linear background in
the window, weights from esd or Poisson `sqrt(I)`): position, FWHM, η, area, 1σ uncertainties from the Jacobian; peak table.
Scherrer: `τ = K·λ / (β·cosθ)` with β = sqrt(FWHM² − FWHM_inst²) in radians, **only** if the user provides K and the
instrumental FWHM (a number or an instrument-standard scan fitted at the same position); always labelled "approximate".

## 8. Phase identification (11.5)

CIF library evaluation (done in this session with throwaway environments, nothing added to the project then):

| option | licence | install on Windows / Python 3.12.14 | size / deps | verdict |
|---|---|---|---|---|
| **gemmi 0.7.5** | MPL-2.0 | wheel installed in 1 package, 25 ms | single compiled wheel, no dependencies; provides CIF reading, space-group symmetry operations, IT92 form factors | **chosen** |
| pymatgen 2026.10.24 | MIT | installed, 9 s | 40 packages (scipy, sympy, matplotlib, pandas, spglib, …) | too heavy for an optional feature |

Gemmi is added as an **optional extra** (`kabal[xrd]`) behind an import guard (`core/xrd/phases.py::cif_available()`); without it
the CIF import says so and peak-list import still works. Stick pattern: for every unique hkl up to the 2θ range, d from the cell,
F from the symmetry-expanded sites with IT92 form factors, occupancy and isotropic B, intensity `|F|² · m · LP` (Lorentz-polarisation
`(1+cos²2θ)/(sin²θ cosθ)`; the monochromator term is not modelled: unpolarised-beam approximation, **stated in the UI tooltip**).
Peak-list import: CSV with columns d (Å) [, I].
Matching: each candidate phase gets a score = fraction of its strong reference peaks (relative intensity ≥ a threshold) that have
an observed peak within Δ2θ (or Δd); shown as **"candidate"**, never as an identification; a stick overlay on the pattern.

## 9. UI (11.6–11.8)

* The Library lists XRD scans under their batch (own icon, scan-type tag); reference scans appear without electrochemistry.
  Opening a scan shows the XRD view (a fourth mode **XRD** in the mode switch).
* Single-scan view with workspace tabs like EIS: **Pattern | Baseline | Peaks | Phases**; x axis 2θ / d / Q (d, Q need λ);
  window navigator: width default 10° with ◀ ▶ stepping, editable width, free zoom; ☆ Add to dashboard on every plot.
* Compare: several scans overlaid or in cascade (offset, normalisation, labels outside the plot area as in the DRT cascade).
* XRD vs potential (11.8): E from the stored value, or from the cycling data at the scan timestamp (interpolated, flagged as such);
  operando figure = heatmap (2θ × scan index / time) beside the voltage profile on a shared time axis; peak tracking of a chosen
  reflection (position, d, FWHM, area vs E or time) reusing the DRT tracking ideas.

## 10. Dashboard (11.9)

New PlotSpec kinds: `xrd_pattern`, `xrd_compare`, `xrd_cascade`, `xrd_operando`, `xrd_peak_track` (see `core/plotspec.py`;
`spec_version` stays 1: new kinds, no field changes). Scans are referenced by id with a name snapshot; stamps cover the stored
points hash and the processing parameters.

## 11. Exports (11.10)

Processed pattern CSV: `#`-prefixed header with scan name, id, file name + sha256, λ and its source, all processing parameters,
Kabal version, then columns 2θ, d, Q (when λ), raw, background, baseline, corrected, smoothed, normalised. Peak table CSV with the same
header and the fit parameters.

## 12. Tests

Parser vs ASCII export point by point (local, skipped when the data are absent) + synthetic byte-level `.raw` builder in the
committed tests; λ rule; Si(111) d = 3.1356 Å conversions at Cu Kα1 and Mo Kα1; baselines on synthetic patterns (areas recovered
within 2 %); pseudo-Voigt fit; Kα2 stripping on a synthetic doublet; stick pattern of Si vs tabulated positions (CIF written in
the test, gemmi-guarded); matching score on synthetic data; storage / migration / Compact; visual tests per view with PNGs.

## 13. Defaults chosen without the user

Each one is adjustable in the UI (or in the scan's properties) unless stated.

| Topic | Default | Why |
|---|---|---|
| Kα2/Kα1 ratio | 0.5 (tabulated, per scan editable); the third float of the STOE header (0.3062) is **not** used | its meaning is not verified (section 2) |
| Time per step, transmission / reflection | not read from `.raw` (geometry `unknown`, editable) | the header position was not found |
| Scan type on import | `ex-situ` for every file (one selector for all, one per file) | filenames are never interpreted (rule 18) |
| Radiation of a file without one | stays unknown unless the user picks one in the import dialog | a wavelength is never guessed |
| Files already in the project (same sha256) | skipped, with a check box to import anyway | avoids silent duplicates |
| Window navigator | width 10° 2θ, **initial state = full range**; ◀ ▶ start at the ends of the data | users first see the whole pattern |
| Peak detection | prominence 2 % of the intensity range **and** at least 5 x the robust noise level (second differences), minimum distance 0.2° | on the two low-count real patterns the 2 % rule alone gave 70 and 78 "reflections" (noise bumps); with the noise floor 35 and 33, the other real patterns unchanged (computed, `tests/tool_xrd_real_summary.py`) |
| Fit significance | a fit whose area is below 3 x its own 1σ is flagged `low_significance` (grey in the table); a tracked reflection needs 5σ | |
| Peak fit | joint fit of peaks whose windows overlap, window 1.0°, linear background, weights = counting statistics of the raw counts | shared background for overlapping lines |
| Baselines | polynomial order 3 (stops at 0.1 % change), SNIP 60 iterations, arPLS λ = 1e5 and ratio 1e-3 | synthetic tests recover areas within 2 %; real patterns need the comparison view |
| Smoothing | Savitzky–Golay, window 11 points, order 3 (off by default) | |
| Normalisation | none | |
| Order of processing | holder background → Kα2 → baseline → smoothing → normalisation | background belongs to the measurement, normalisation is last |
| Fits use | the baseline-corrected, **unsmoothed** pattern | smoothing broadens peaks |
| Phase matching | strong reference peak ≥ 10 % of the strongest, tolerance 0.1° 2θ (or in d), each observed peak matches one reference line | |
| Stick intensities from a CIF | `|F|² · m · LP`, IT92 form factors, occupancy, isotropic B; no anomalous dispersion, no preferred orientation, no monochromator term | enough to rank candidates |
| Operando time axis | hours since the first scan with a timestamp; the voltage profile needs a linked experiment whose cycling start time is known; the clocks of the diffractometer and the cycler are assumed equal | flagged in the plot notes |
| Potential of a scan | the stored value if the user entered one; otherwise interpolated from the cycling data at the scan time and flagged (open marker) | the spec says "flagged as such" |
| Reflection tracking | fit window 1.0°, link gate 0.3°, at most 2 missed scans, a fit must exceed 5σ in area to count | reuses the DRT link-gate and max-gap ideas |
| Display | at most 6000 points per trace (min/max per bin keeps the peaks); calculations and exports use all points | spec |
| Holder background | only in the Scan view (Compare / Operando apply the same processing to every scan without a holder) | one holder scan per sample |
| Dashboard Edit for XRD panels | not offered yet (the star, panels, expand and present work) | the cycling round trip is specific to its views |
| CIF library | `gemmi` as the optional extra `xrd` (also in the dev group so the tests run) | section 8 |
| Mode name | a fourth top-level mode called `XRD`; the Project menu has `Import XRD Scans` | |

## 14. Still needs real-file validation

* **Mo `.raw` files**: none was available. The wavelength fields are read from the same header positions as for Cu; a Mo file must be
  checked once (the import dialog shows the radiation it found).
* **Transmission / reflection mode and counting time per step** in the STOE header (not located; the value 480 at offset 2116 was
  not interpreted).
* **The float at offset 330** (0.3062 in all four files): unknown meaning.
* **The bytes after the intensities** (offset 18560 onwards) were not decoded; they may hold a second block (not needed here).
* **Operando series with real timestamps** from the diffractometer against the cycler clock (the matching logic is tested on synthetic data).
* **CIF intensities** were checked against Si only (positions exact, rough relative intensities); compare with the user's phases
  (V2S3, Li2S, the argyrodite) against a trusted pattern before relying on the ranking.
* **PANalytical `.xrdml`** was tested with a hand-written minimal file, not with an instrument file.
* **Large patterns** (tens of thousands of points) are decimated for display; their timing in the browser was not measured.

---

# Phase 11b — XRD integration (user redesign, final; the tab names, Compare controls and Technique filter below are superseded by Phase 11c at the end of this file)

Written at the start of the second unattended run (2026-10-27). It **replaces** the "fourth top-level mode" of sections 9 / 13 above:
XRD is **one more technique of an experiment / sample**, living in Experiment, Compare and Dashboard exactly like cycling and EIS.
All core / storage code of Phase 11 stays; the schema stays at **v11** (no change was needed: a sample-only entry is a scan with no
`experiment_id`, a filename-derived potential is `potential_source = 'filename'`), so Phase 8d was to keep v12 (now v14, see 11e.5 and 11g).

## 11b.1 Decisions

1. **No XRD mode.** The mode switch is Experiment | Compare | Dashboard. The Project menu entry `Import XRD Scans` and the separate
   `XrdImportDialog` are removed; the one `Import data` dialog accepts XRD files. Old sessions saved with mode `xrd` open Experiment.
2. **Existing data are untouched.** XRD scans stored by the first run (schema v11) stay valid: a scan with `experiment_id` appears on
   that experiment's XRD card; a scan without one is a *sample-only entry* in the Library (precursor, pristine, reference).
3. **Unified import.** XRD files are recognised by **content** (`core/xrd/detect.py::detect_xrd_format`): STOE magic `RAW_1.06Powdat`,
   an `<xrdMeasurements` XML root, or a numeric 2/3-column ASCII pattern (monotonic 2θ, no electrochemistry header). The extension
   is never used (`.raw` is ambiguous). Filename tokens (`core/xrd/filename.py`): batch (`B\d+`), cell (`[A-Z]{1,4}\d+`), date, and a
   potential with the user's **"p" decimal convention** (`2p4V` → 2.4 V, `LI-3p05V` → 3.05 V). Rule 18 is respected: nothing else of the
   filename is parsed (the free-form part stays text). Parsed values are shown **amber until confirmed**; unconfirmed values are not
   stored as facts (a filename potential is stored with source `filename`, amber in the scan's properties until the user confirms).
4. **Attach.** For each scan: an existing experiment (batch + cell match, proposed; the user can change it), or a sample-only entry.
5. **Library.** Technique tags on every entry (GCPL, EIS, CV, OCV, XRD, derived from its data) and a second dropdown **Technique**
   (multi-select: All / Cycling / EIS / CV / XRD) beside "Group by". The old single-select technique filter under "Filters" is replaced.
6. **Experiment view.** An *XRD card* appears only when the experiment has XRD. It shows a compact pattern (like the EIS card);
   `⤢ Expand` opens a workspace built from the shared expanded-panel component (`ExpandedChrome`) with the tabs
   **Pattern | Baseline | Peaks | Phases**, a window navigator (10° default, ◀ ▶) and the axis 2θ / d / Q (d, Q need λ).
   A sample-only entry opens the same card + workspace in the Experiment area (no cycling plots).
7. **Compare.** XRD plot types in the Plot dropdown (shown only when a compared experiment has XRD): *XRD overlay*, *XRD cascade*,
   *XRD vs state of charge* (cascade beside a voltage profile panel; user picks experiment, cycle, charge / discharge; a marker per
   scan's potential aligned with its pattern) and *XRD heatmap vs potential* (normalisation **required**, with a visible note that
   intensities are relative). When an XRD type is chosen the experiment picker offers only experiments with XRD and the side panel
   shows the XRD controls. The state-of-charge figure is called **"ex-situ XRD at selected states of charge"**; true operando
   (timestamps during cycling) is still supported through the time axis of the heatmap.
8. **Defaults** (section 11b.5) make a good figure need few clicks; advanced settings are under **⚙ Options**.
9. **Dashboard.** PlotSpec kinds for every XRD plot (existing five + `xrd_soc`, `xrd_heatmap`), ☆ on each, and **Edit** opening the
   expanded view of origin; the panel's processing lives in the spec; the workspace has **Set as scan default** which stores the
   spec's processing in the scan (otherwise processing in a panel never touches the scan).
10. **Peak detection** gets a Poisson test: a detected peak is kept only when `height above baseline > k * sqrt(raw counts)`, k = 3 by
    default (editable). The number of peaks before / after the test is reported to the user.
11. **Metadata.** STOE geometry mode and counting time per step are editable metadata, never parsed. The float 0.3062 at offset 330
    stays unused. `gemmi` (MPL-2.0, file-level copyleft, used unmodified as a library) is accepted as the optional CIF extra; the
    licence is noted in the PRD and README.

## 11b.2 Data flow

`ImportDialog` (one dialog) → classify each file by content → electrochemistry files go the old way (linking, groups, mass), XRD files
become `XrdCandidate`s (parsed with `parse_xrd_file`, tokens from `parse_xrd_filename`, target proposed by `match_experiment`) →
confirmation stores scans with `XrdStore.add_scan`. Library tags come from `CatalogManager.experiment_technique_tags` (data
techniques of the members + `XRD` when scans are linked) and from the scan itself for sample-only entries.

## 11b.3 Components

* `ui/xrd_experiment.py::XrdSection` — card + workspace for one experiment (or one sample); `ExperimentView` adds the card to its
  grid and opens the workspace in its overlay.
* `ui/xrd_compare.py` — XRD controls and figures for the Compare view (plot types above).
* `ui/xrd_view.py` — the scan widgets (processing, properties, tabs) are reused by the workspace; no separate view remains in the app.
* `ui/xrd_render.py` — figure functions shared by cards, workspace, Compare and dashboard panels.

## 11b.5 Defaults chosen without the user

See the table at the end of this section (filled in as the steps were implemented).

| Topic | Default | Why / how to change |
|---|---|---|
| Library technique filter | multi-select, OR semantics (an entry with any selected technique stays); nothing selected = All; options Cycling / EIS / CV / XRD | the OCV tag is shown on entries but is not a filter option (the brief lists four) |
| Technique tags | GCPL (cycling, MB, GCPL), EIS (PEIS, GEIS), CV, OCV, XRD, derived from the non-duplicate member datasets and the linked scans | `core/techniques.py` |
| Sample-only entries | an XRD scan with no experiment; the Library lists it in the batch group (or "Samples (XRD only)" when grouped by cell / date); scans linked to an experiment are not rows of their own | they live on the experiment's XRD card |
| Content detection of ASCII | a pattern needs at least 20 numeric rows of 2 or 3 columns, strictly increasing 2θ within 0–180°, a median step below 1° that is regular within 5 %, no negative counts, and no electrochemistry header words | otherwise the file goes to the electrochemistry parsers; a text file that fails only these checks still gets the exact ASCII error when read directly |
| Filename cell token | the last token `[A-Z]{1,4}\d+` that is not the batch and not the first token (the first token of an instrument file is its scan counter, e.g. PSD7010) | always amber until confirmed; editable in the dialog |
| Potential token | `NpM V` / `N.MV` / `NV` (capital V, preceded by a separator, not part of a longer word), no negative potentials | `2p4V` = 2.4 V, `LI-3p05V` = 3.05 V |
| Filename date | stored in the scan's metadata only, never as the acquisition time | an acquisition time must come from the instrument file |
| Unconfirmed values | stored with the scan, flagged in `meta.filename_tokens`; a filename potential has `potential_source = filename` (amber in the header and properties) until Confirm | same rule as the active mass |
| Attach target | "Auto": the experiment with the same batch AND cell at import time (also experiments created in the same import); several matches or none = sample-only entry, with a message | batch alone never identifies an experiment |
| Scan type on import | `ex-situ` (one selector for all files, one per file) | unchanged |
| Peak counting-statistics test | k = 3 (`height above baseline > k * sqrt(raw counts)`), applied to peak markers, the peak table and the exports; k = 0 turns it off; the numbers before / after are shown in the notes | field "Peak test … k" under ⚙ Options; stored in `xrd_pattern` panels as `peak_poisson_k`. Reflection tracking keeps its own 5-sigma area rule |
| Experiment card | one scan: its stored processing; several: a cascade of all scans normalised to the maximum; selector "All scans / one scan" | |
| Suggested baseline | never applied by itself: patterns without a baseline show "Apply suggested baseline (SNIP)" and a note | to turn off set Baseline to None |
| Compare XRD defaults | normalise to the maximum, automatic SNIP baseline ON (check box), 10° window width, cascade offset automatic, all scans of the compared experiments selected | advanced settings (Kα2, smoothing, polynomial / arPLS parameters) under ⚙ Options |
| Compare picker | while an XRD type is chosen the Library check boxes of experiments without XRD are hidden and the rows dimmed; sample-only scans are offered in the scan list but not selected | |
| Ex-situ XRD at selected states of charge | one shared voltage axis: each pattern's baseline sits at its scan's potential, the profile has a marker at the same potential; pattern height = 85 % of the smallest gap between potentials (4–35 % of the span); scans without a potential are left out with a note; profile in mAh (nominal); a potential outside the half-cycle's voltage range is marked x | overlapping potentials (< 2 % of the span apart) give a note advising the cascade |
| Heatmap vs potential | normalisation REQUIRED, default area over the full common 2θ range; alternatives maximum and an internal reference reflection (maximum within ±0.3°); colour scale square root; rows sorted by potential; the note "Intensities are relative…" is drawn in the figure and shown in the side panel | processing normalisation is forced to none in the heatmap (it normalises itself) |
| Stick bands | each reference phase gets its own band below the patterns (0.5 of the cascade spacing), in the phase colour, label outside the plot area; intensities scaled to the strongest line | |
| Dashboard Edit of XRD panels | `xrd_pattern` opens the workspace of its experiment / sample with the panel's settings; the other kinds open Compare. Processing edited this way belongs to the panel; "Set as scan default" stores it in the scan | Update panel writes the current plot back |
| Obsolete files | `ui/xrd_workspace.py`, `ui/xrd_import.py`, `ui/xrd_series_views.py` are no longer used by the app | not deleted (rule 11); delete them after review |


---

# Phase 11c — XRD feedback round (from screenshots of Phase 11b)

Fixes and the processing flow the user asked for after trying 11b. Same principles: XRD is a technique, processing is stored with the
scan and derived on read, every default is conservative and user-adjustable.

## 11c.1 Bugs

| # | Problem | Decision |
|---|---|---|
| A1 | `…_Dischargeat_-0p13V` read as +0.13 V | A potential token keeps its sign: `-0p13V` and `m0p13V` are −0.13 V. A "-" counts as a sign only when it starts a token; glued to letters (`LI-3p05V`) it is a separator, so that stays +3.05 V. `+` is accepted too. |
| A2 | Scherrer sizes shown with K = 1.98 and instrumental FWHM 0 | K defaults to **0.9** (editable). No size is computed or shown unless the instrumental FWHM is **> 0** (typed, or fitted from a standard scan). 0 means "not known". |
| A3 | XRD scans under "No batch" although the file name has B21 | A scan is listed under the stored batch, else the batch read from its file-name tokens (pending, amber), else the batch parsed from the source file name, else "No batch". Group names are compared case-insensitively ("b21" joins "B21"). A scan attaches to an experiment only by batch + cell; otherwise it is a sample entry inside the batch group. |
| A4 | Window width in °2θ whatever the axis | The navigator shows and edits the width in the unit of the x axis (°2θ, Å, Å⁻¹). The window itself stays in degrees 2θ (spec, figures). ◀ ▶ move by one width measured on that axis; ▶ always moves right on the plot. |
| A5 | No check box on XRD library entries | Sample-only entries have a check box (Compare mode). With nothing else ticked they are shown as the XRD cascade. Experiments with XRD are compared through their experiment. |
| A6 | Experiment view of an XRD-only entry showed cycling cards | A plot card is shown only when there is data for it: no cycling data → no Profile / dQ/dV / Capacity / Retention cards; no EIS → no EIS card; nothing at all → one line "This experiment has no data to plot yet". Compare plots the experiments that have data for the chosen plot and names the others in the note above the plot. |

## 11c.2 Workspace flow (Experiment → XRD card → Expand)

* **Scan selector** at the top of the workspace (only when the experiment has several scans); every tab works on the selected scan.
* **Tabs: Pattern | Processing | Peaks | Phases.**
  * *Pattern*: a **Raw | Processed | Both** toggle (default Processed), peak markers.
  * *Processing*: the scan's ACTIVE processing, in titled sections: Instrument & background (holder / capillary background, Kα2),
    Baseline (with the comparison plot of polynomial / SNIP / arPLS and "Use …" buttons), Smoothing, Normalisation. It is stored with the
    scan as soon as it changes (the stored points never change).
  * *Peaks* and *Phases*: a **Data: Processed | Raw** selector (default Processed). Peaks: detection (prominence, distance, counting
    test k), fitting, Scherrer. Phases: the reference-phase list and the matching.
* **Active line** above the tabs, always visible: `Active: SNIP 60 it. · Kα2 off` (baseline and Kα2 always; background, smoothing and
  normalisation only when on). While a dashboard panel is edited it reads `Panel processing: …`.
* **☆** captures what the visible tab shows with everything needed to draw it again: scan, data (raw / processed), the full processing,
  window, axis and the peak settings (`analysis.data`; `display.show_raw` for Both; the Peaks tab adds `show_fits`, `fit_window`,
  `fit_mode`). A test compares the dashboard figure with the live one trace by trace.

## 11c.3 Compare (XRD plot types)

* **No baseline tools in Compare.** Every scan is drawn with its own *active* (stored) processing. The only per-scan choice is
  **Processed | Raw**, in a list under the scan selector. "Normalise patterns to" (maximum by default / area / none / as processed in each
  scan) is a *display* choice that puts the patterns on one scale; the window applies to all patterns at once.
* Plot types, in dropdown order: **XRD cascade** (optional reference sticks below), **XRD overlay**, **XRD vs state of charge**
  ("Ex-situ XRD at selected states of charge"), **XRD heatmap vs potential** (ordered by E, scans without E left out with a note,
  normalisation required), **XRD difference** (every other scan minus a chosen reference, e.g. the pristine one, on one scale, each with a
  zero line), **XRD reflection tracking** (position and d, FWHM and area against the potential, joined in the order of the potential)
  and **XRD operando** only when a compared experiment has an XRD scan whose time lies inside its cycling data.
* A comparison panel carries the processing of each scan at the time it was made (`analysis.scan_processing`, `analysis.raw_scans`;
  `display.normalise`), so the panel keeps looking the same when a scan's processing changes later. Panels made before 11c (one
  `processing` for all scans, no `display.normalise`) draw as before. Editing such a panel in Compare shows each scan's current active
  processing and says so when it differs from the panel's.

## 11c.4 Controls

* **Titled sections** (small caps title, hairline, subtle background, spacing) in the workspace tabs and in Compare.
* **Debounce:** numeric inputs recompute ~400 ms after the last change (`ui/debounce.py`); meanwhile a small "updating…" badge shows next
  to the plot (the Compare view puts it above the figure). The full-screen busy overlay is not used for these changes. Selects and check
  boxes act at once. In tests the delay is 0 (synchronous).
* **Reference phases (N)** section in the Phases tab: search box, a scrollable list (~10 rows visible, then it scrolls), "Add to library"
  and "Remove ticked". Phases that match the scan are marked ● in the list and shaded in the candidate table; ticked phases always stay
  listed while searching.

## 11c.5 Pending decisions of the previous round

* E1 approved: `ui/xrd_workspace.py`, `ui/xrd_import.py`, `ui/xrd_series_views.py` deleted.
* E2: "XRD operando" appears in Compare only when the compared experiments have XRD scans with timestamps inside the cycling time range
  (`XrdService.time_in_cycling`). Reflection tracking covers peak tracking.
* E3: the Library's Technique options are derived from the techniques present in the project (`CatalogManager.technique_inventory`):
  GCPL/MB, PEIS (or GEIS / EIS), CV, OCV, XRD, only those that exist. A technique that disappears is dropped from the filter.

## 11c.6 Defaults chosen without the user

| Topic | Default | How to change |
|---|---|---|
| Pattern data | Processed | Raw / Both toggle |
| Peaks / Phases data | Processed | Data selector of each tab |
| Raw data in Peaks | no baseline, so the counting test (height above baseline > k·√counts) sees the background as height; peaks are found on the raw counts | switch to Processed |
| Peak settings of the Pattern tab and of the Peaks tab | separate fields (the Pattern tab marks peaks for display, the Peaks tab detects and fits); the ☆ takes the ones of the visible tab | |
| Compare normalisation | Maximum (new panels store it in `display.normalise`); old panels: as processed | "Normalise patterns to" |
| Compare raw scans | none; the toggle is per scan and not stored in the project (a panel stores it) | per-scan toggle |
| Difference reference | the first chosen scan | "Reference scan" selector |
| Difference scale | maximum-normalised unless changed; the reference is interpolated onto each scan's 2θ points; scans with different wavelengths are refused | |
| Reflection tracking start | the strongest point of the first scan; window 1°, max. shift 0.3°, may be missing in 2 scans; x = potential | fields in the section |
| Reflection tracking order | the points are joined in the order of the potential (the tracking itself runs in the chosen scan order) | |
| Heatmap order | rows sorted by potential | |
| Operando in Compare | y = time, voltage profile shown | fields in the section |
| Debounce | 400 ms (`ui/debounce.DELAY_S`) | |
| Phases list height | 290 px (about ten rows) | |
| Matched phase mark | a phase that matches at least 50 % of its strong peaks gets ● | |
| Scan row label in Compare | scan name + potential (the experiment is in the tooltip) | |
| Technique labels | GCPL/MB, PEIS (only PEIS measured), GEIS, EIS (both), CV, OCV, XRD | `core/techniques.filter_options` |
| Sample scans in Compare | ticking one with nothing else ticked switches Compare to the XRD cascade; the ticked entries are not saved in the session | |
| Edit of a Compare panel | a panel made with other processing than the scans have now is reported in the edit box; the panel keeps its own until updated | |


---

# Phase 11d — XRD UX round (from screenshots of Phase 11c)

Written during the unattended run of 2026-10-27. Statements about code were read in this session; screenshots are cited by saved path
(`test-artifacts/`, git-ignored). Schema stays at **v11** (nothing new is stored in a table: see C2), so Phase 8d was to keep v12 (now v14, see 11e.5 and 11g).

## 11d.1 Bugs

| # | Problem | Cause found / decision |
|---|---|---|
| A1 | Experiment view showed Profile / dQ/dV / … for an XRD-only experiment and an empty EIS card after an experiment with EIS | **Cause:** the row / card stylesheets (`EXP_GRID_ROW_CSS`, `EXP_PLOT_CARD_CSS`) forced `display: flex !important` and the layouts also had an inline `display: flex`; both beat Panel's `visible=False`, so the model said "hidden" while the browser drew the card. The model-level tests of 11c could not see it. **Fix:** the display rule is applied only to `:host(:not(.kabal-hidden))`, the inline `display` is gone, and `ui/visibility.py::hide_with_visible` mirrors `visible` into a `kabal-hidden` class that the object's own stylesheet turns into `display: none !important`. Applied to the four grid rows, the EIS card and the XRD card. A visual test reproduces the user's sequence (GCPL+EIS → XRD-only → GCPL-only → back) and reads which card titles are visible. |
| A2 | Scans imported before the parser fix kept `+0.130 V` for `-0p13V` | "Re-read filename metadata" in Scan properties (this scan / all scans). `XrdStore.filename_changes` re-parses the stored source file name and lists the changes; a change is **locked** (unticked, labelled "confirmed value") when the stored value was typed or confirmed by the user; `apply_filename_changes` writes the ticked ones as **unconfirmed** (amber, `potential_source = filename`) so the user still confirms them. Nothing is written by listing. |
| A3 | `2026_10_13_RC-B21_…` gave no batch | "-" is a token separator for batch / cell detection (the potential regex still reads the whole stem, so `LI-3p05V` stays +3.05 V and `-0p13V` stays −0.13 V). |
| A4 | Heatmap y axis drew the cycling window (−0.6…2.4 V) for scans at −0.4…1.6 V | `xrd_plots.data_y_range`: min..max of the scans' potential plus 6 % pad (at least 0.05 V). Applied to the potential heatmap and to the operando figure (scan times). Other XRD axes were already data-driven (read in `xrd_plots`). |

## 11d.2 Compare

* **B1 plot buttons** `Profile · dQ/dV · Capacity & CE · Retention · Nyquist · Bode · DRT · XRD` (`kabal-compare-plot-buttons`, wrapping onto a second line); the
  dropdown stays as the hidden state holder (`_one_plot_selector`). A button is shown only when at least one selected experiment has that data
  (`catalog.experiment_technique_keys`); with nothing selected: the cycling plots, plus XRD when the project has scans. When the active plot has no data in the new
  selection the first plot that has data is chosen. Plots show only the experiments that have data; the note lists the others (unchanged).
* **B2 view selector** inside the XRD controls: Cascade · Overlay · vs state of charge · Heatmap vs potential · Difference · Phase evolution (· Operando when the
  scans lie in the cycling). The XRD button reopens the view used last.
* **B3 pattern rows.** The separate "Scans" picker is gone: the scans are those of the experiments selected in the Library (+ ticked sample entries). One row per
  experiment (or sample scan): label + a dropdown **Active processing · Raw (as measured) · a saved processed pattern**. A saved pattern is chosen **by name**; a scan
  without that name uses its active processing and the note says so. A panel made with different per-scan choices shows "Mixed (as in the panel)".
* **B4 reference phases (CIF)**: search + scrolling check list (`RefPicker`), one colour and the name per ticked phase in a legend under the list, stick bands
  below the patterns (cascade and state of charge) and the lines of the phase evolution.
* **B5 phase evolution** (the integration method described here is **superseded by Phase 11e below**: areas now come from fitted peaks) replaces "reflection tracking" in the selector (`xrd_peak_track` panels still draw and open; the type is just not offered).
  For each ticked phase the strongest calculated reflection (stick intensity, inside the scanned range) gives a 2θ; in every chosen pattern the area over that
  position ± window/2 above the straight line through the window ends is integrated (`core/xrd/evolution.py`, tested on synthetic Gaussians within 2 %). x =
  potential (or time / scan index); one line per phase; normalisation: relative to the largest area of the phase (default), relative to the first scan, or the
  integrated area. The per-scan normalisation stage is off here (areas are compared across scans). One-line caption in the notes.

## 11d.3 Experiment XRD workspace

* **C1** one *Baseline* section (method + only its parameters) with a live preview plot on the right; "Compare methods" overlays the other two (with the
  parameters now in the controls); "Show full peak height" stays. The duplicated right-hand "Use …" block is removed. Sections: Instrument & background · Baseline ·
  Smoothing · Normalisation · Save processed pattern.
* **C2 saved processed patterns.** "Save processed pattern…" stores a named **recipe** (the `ProcessingParams` + name + date + parser / engine / Kabal versions +
  background name) in `xrd_scans.meta_json["pattern_versions"]`. The arrays are derived from the raw points and the recipe on read and cached by the service's LRU
  (the "cached result"). **Default chosen:** no new table, so no schema bump. Optional check box "Also save for the other scans of this experiment" (default on) so a
  series can be compared with one name. Rename / delete in the same section. The workspace has a **Processed pattern** selector (Active processing or a saved
  pattern) that defines what "Processed" means in Pattern / Peaks / Phases and in the ☆; Compare and the Dashboard take the pattern by choice (above) and the panel stores
  the full recipe, so it never changes later.
* **C3 holder background**: scan type **"Background (holder/capillary)"** (`scan_type = background`, set at import or in Scan properties). Only tagged scans are
  offered; default None; a file dropped into the field is stored with the tag and chosen. A project made before the tag keeps its chosen scan selectable, flagged with a
  warning.
* **C4** a ☆ on the head of the Pattern, Peaks and Phases plots (besides the panel's); each captures what the visible tab shows.

## 11d.4 Dashboard

* **D1** every XRD plot has a spec kind and a ☆ (new kind `xrd_phase_evol`; `analysis.version` for a single pattern made from a saved version; `analysis.patterns` for
  comparisons); a panel draws from its own stored recipe (window, axis, data, display options), not from the scans' current state.
* **D2 ⓘ** on every XRD panel: methods and values per scan, pattern version (name, id, date), display and analysis settings, Kabal / XRD engine / parser / figure
  builder versions (`xrd_render.recipe_html`, shown in `RenderResult.recipe`).

## 11d.5 Defaults chosen without the user

| Topic | Default | How to change |
|---|---|---|
| Saved patterns store | recipe in `meta_json`, arrays derived and cached | — |
| "Also save for the other scans of this experiment" | on | untick |
| Saved pattern in Compare | chosen by **name**; a scan lacking it uses its active processing (noted) | save it for every scan |
| Raw-per-scan in Compare | per experiment (a partial choice from an old panel shows "Mixed") | the row's dropdown |
| Phase evolution window / normalisation / x | 1.0° / largest area of each phase / potential | fields of the section |
| Phase evolution baseline | straight line through the window ends | — |
| Heatmap y pad | 6 % of the potential span, at least 0.05 V | — |
| Locked values when re-reading file names | user-set or confirmed values start unticked | tick to apply |
| Scan type name | `background`, shown as "Background (holder/capillary)" | — |
| Plot buttons with nothing selected | cycling plots + XRD if the project has scans | — |

---

# Phase 11e — Consolidation round (phase evolution from fitted peaks, stacked difference, measured references)

Current behaviour; supersedes the integration method of B5 and the single-axis Difference of 11c.3. See also `docs/run_report_consolidation.md`.

## 11e.1 Phase evolution (`core/xrd/evolution.py`, `ui/xrd_plots.py`, `ui/xrd_render.py`)

* **Data.** Per scan, peaks are detected on the chosen data version, filtered by the counting-statistics test (height above baseline > k·√raw counts, k = 3) and
  fitted with a pseudo-Voigt. A phase is followed through up to 3 of its strongest reflections (≥ 20 % of the strongest); **the reflection is chosen once for all
  scans** (identity = its d-spacing) as the one detected in most scans, ties to the stronger. Reflections are shown as `{hkl}`.
* **Point status per phase and scan** (every phase has a point for every scan):
  *detected* (fitted area ± 1σ), *not detected* (no passing peak within ±window/2: area 0, never negative or noise-derived), *overlapped* (a reflection of another
  phase, ≥ 10 % of its strongest, lies within the fitted FWHM: no area assigned, the other phase is named), *out of range* (the reflection lies outside that scan's
  2θ range) and *no data* (the scan has no wavelength). A *weak fit* is a detection whose uncertainty ≥ its area.
* **Drawing.** Normalised per phase to its largest POSITIVE area (or first detection, or counts · °). Filled marker = detection with error bars that never go below 0;
  weak fit = semi-transparent marker, bar clipped at 0, tooltip "uncertainty ≥ value"; not detected = hollow marker at 0; overlapped = ✖ and out of range / no data =
  grey dash, both in a shaded strip below 0 (no tick labels there) so they are not read as an area of 0. The tooltip gives the relative value, the absolute fitted
  area ± uncertainty (counts · °) or the reason there is no area. The legend explains every marker.
* **Order and lines.** Points are in measurement order (acquisition time when every scan has one), x = potential / time / scan index. A line joins two consecutive
  scans only when both are detections on the same charge or discharge branch; any other neighbour breaks it (`None` gap), so a line never runs through a 0, a strip
  marker or another branch. A scan with unknown state is a marker only.
* **Charge / discharge.** ▲/▼ are used only when the scans were measured during cycling (their potentials come from the cycling data; direction from the potentials)
  or when the scan's metadata `leg` is `charge` / `discharge` (no screen sets it yet). Otherwise (an ex-situ series with stored potentials) the state is unknown
  (● filled circle): it is never defaulted to charge.
* **Why a reflection could be missing in the earlier version** (found on a real ex-situ series, not re-run on those data here): candidate reflections were ranked
  per scan inside that scan's 2θ range, so "rank k" was a different reflection in scans with different ranges and a scan lacking the reflection got no point at all
  (no-data points were not drawn). Fixed by choosing the reflection once and marking the scans outside its range.

## 11e.2 Difference (`core/xrd/difference.py`)

* One stacked pair per scan: scan and reference overlaid on top (same normalisation, shared y range), difference below with a zero line (shared symmetric y range).
  Optional 2θ alignment by cross-correlation (search ±1°, parabolic refinement; the shift is in the label) and an optional Savitzky–Golay noise filter on the
  difference. A reference from another sample than the scan gives a warning. The labels beside each pair (scan, `− reference`, `aligned, Δ2θ = …°`) use the normal
  annotation size (12 px), not a subscript.

## 11e.3 Measured references and library

* A measured reference (`scan:<id>`) uses the chosen data version of that scan; its peaks use the Peaks-tab starting values (prominence 2 %, minimum distance 0.2°,
  k = 3), because per-scan Peaks settings are not stored (**DESIGN_BACKLOG §13**: persist them so measured references and phase evolution reuse the user's fit).
  "vs state of charge" honours the sticks / pattern toggle.
* The Library panel can be resized by dragging its right border (220 px to half the window, remembered in the browser); plots re-lay out after the drag.

## 11e.5 Reference electrode, potential scale and scan state

* **Reference electrode.** Every experiment has a free-text *reference electrode*; a **batch default** (`batches.reference_electrode`, set with "Use for the whole
  batch" in the metadata editor) is inherited by the experiments and scans of the batch that state none (`effective_reference_electrode`). A scan's potential
  carries the reference it is against (`PotentialInfo.reference`). Known offsets (`core/reference_electrode.py`): `E(vs Li+/Li) = E(vs ref) + offset`, Li-In = **+0.62 V**,
  Li+/Li = 0; other references have no offset (their potentials are never converted, with a note).
* **Potential scale** (`ui/potential_scale.py`, two levels). The **project default** ("Potential scale: vs reference / vs Li+/Li" in the Project ▾ menu, stored in the
  project as `app_meta['potential_scale']`) applies to every plot that does not say otherwise. Each plot with a potential axis has a small **chip** ("V vs Li-In ⇄",
  Compare One plot and the Experiment Voltage-profile / dQ/dV cards) that overrides the default **for that plot only**; the override is a `ContextVar`, so a draw on a
  worker thread started inside it keeps it. The scale is stored in the **PlotSpec** (`potential_scale`, spec v2; a v1 spec reads as `reference`), so a ☆ dashboard
  panel is drawn exactly as saved whatever the project default is; the ⓘ recipe shows it ("Potential scale: vs Li+/Li") and the recipe key differs only for kinds
  with a potential axis (`POTENTIAL_KINDS`). Every potential axis follows it — cycling voltage profile and dQ/dV, and in XRD the phase-evolution and peak-track x axis,
  the heatmap, the state-of-charge figure and the operando voltage. The axis title always names the scale ("Potential (V vs Li-In)", "Voltage (V vs Li+/Li)").
  **Mixed references** (cycling): against Li+/Li every experiment is converted with its **own** offset; if the offset of any reference is unknown nothing is converted,
  the axis stays "vs mixed references" and a note above the plot says which reference is unknown. Against the reference, different references show "mixed references".
* **Schema v12** (`batches.reference_electrode`, `reference_offsets`): a real migration with the automatic backup replaces the earlier add-column-on-first-use. A
  reference chosen with "Other…" (name + offset in V vs Li+/Li) is stored in `reference_offsets` and offered in every reference dropdown from then on.
* **Library action bar and metadata.** With one or more items checked the Library shows a compact bar — Assign batch… / Set reference electrode… / Set state… — whose
  editors open under the bar (autocomplete, the reference dropdown, the state segmented control). The metadata editor's reference electrode is the same dropdown with a
  one-line status ("Override: …" / "Inherited from batch …" / "Not stated"); its batch field autocompletes the batches of the project.
* **Scan state.** Set in the Experiment view (not in Compare): a one-click segmented control ▲ Charged | ▼ Discharged | ■ Pristine | ? Unknown per scan, in the XRD card's scan list (name · E, control) and in the scan properties under the potential; the Library action bar sets it for many scans at once. Stored in each scan's
  `meta["state"]`, `XrdStore.set_scan_state`). Charged ▲ and discharged ▼ join lines along their branch; pristine ■ and unknown ● are markers only. The older `leg` key still counts.

## 11e.4 Still unverified

Mo `.raw` files, STOE header fields, the 0.3062 float, real operando series and CIF intensities beyond Si; the phase evolution has only been run on synthetic scans and
the ex-situ fixtures of the test project, not on the V2S3 / Li2S series that exposed the problems above.
| ⓘ | only on XRD panels (the ones computed from a recipe stored in the spec) | — |

## 11f Batch of an XRD scan (superseded by 11g.1)

The "material text becomes a suggested batch" rule of this section was removed in Phase 11g: a batch now comes **only** from manual input
(typed, assigned, confirmed: always wins) or a `B<number>` token in the file name (amber until confirmed). Matching of batch spellings
(`batch_key`: case, `-`, `_` and spaces ignored) is kept for grouping.

---

# Phase 11g — Composition, state / cycle from file names, Library layout, UI style (2026-10-31)

Written during the run of 2026-10-31 from the user's brief. Statements about the user's naming come from that brief (names are quoted in
`tests/test_filename_tokens.py`); no new data file was read. Schema **v13**; Phase 8d moves to **v14**.

## 11g.1 Composition (step 1)

* **Names.** XRD: `2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V` = date · initials · batch · composition · state · potential. Cycling:
  `1-3M_V2S3-Li2S_0p05C`, `V2S3-LI2S-1-8M_Cyc_0p05C` = composition (+ C-rate).
* **Rule 18 changed on the user's request.** The varying part of a name used to be "never interpreted". It is now read as ONE free-text
  `composition` (never split into fields), plus a state word, a cycle token and a C-rate token. Every value is an amber suggestion until the
  user confirms it. GEMINI.md rule 18 and PRD 6.x / 7.4 were updated accordingly.
* **Parser** (`core/filename_tokens.py`, pure). Composition = text from the first token after the date that is not initials (2-3 capitals), a
  batch token (`B21`) or a cell token (`ZQ6`), up to the token before the first stop token (state word, potential, C-rate, cycle token,
  `Cyc`, `MIX`, `RC`). With no date the whole name is searched. EC-Lab suffix (`__02_GCPL_C04`) and known extensions are removed first.
  `composition_key` (case, `-`, `_`, spaces ignored) gives `V2S3Li2S_1-1M` = `V2S3-LI2S_1-1M`; a new value reuses the existing spelling.
* **C-rate token** `0p05C` -> 0.05 (digits, optional `p` decimal, capital C). Experiments have no stored "rate" field (the C-rate is derived per
  half-cycle, PRD 6.2), so it is stored as **metadata** `experiments.filename_c_rate`, shown as information next to the composition and
  **never used in a calculation**.
* **Storage (schema v13).** `experiments.composition / composition_source / composition_confirmed / filename_c_rate`, `xrd_scans.composition`
  (confirmation of a scan's composition lives in `meta.filename_tokens`, like the batch). The v12 -> v13 migration is a real migration with
  the automatic backup. The material-based batch suggestion was removed (batch only from manual input or `B<number>`).
* **Library.** Group by gains **Composition** (one group per spelling-insensitive key, labelled with the first spelling in string order;
  experiments and scans together; "No composition" last). Filters gains a **Composition** multi-select. The metadata editor has a Composition
  field with autocomplete and a Confirm button when amber. The Actions menu gains **Assign composition…** and **Re-read file names**
  (experiments: composition and C-rate from the member file names; scans: the unlocked changes of `filename_changes`). Typed or confirmed values are
  never replaced. "Re-read filename metadata" in the scan properties also proposes composition, state and cycle.
* **Import dialog.** Each XRD file has Composition (autocomplete), State and Cycle fields beside Batch / Cell / Potential, amber until the row is confirmed.

### Defaults chosen without the user (11g)

| Topic | Default | Why / how to change |
|---|---|---|
| Whole name as composition | a name with no structure (`plain.xy`) gives composition `plain` | amber; edit or clear it |
| OCV word | read as state `pristine` | rest state before cycling; change it in the state control |
| Initials | any 2-3 capital letters right before the composition are skipped | the user's `RC`; edit the composition if it eats something |
| Group label | the first spelling in plain string order, e.g. `V2S3-LI2S_1-1M` before `V2S3Li2S_1-1M` | deterministic; a typed spelling can be assigned with Assign composition… |
| Experiment composition source | `filename` + unconfirmed on import and Re-read; `user` + confirmed when typed | same rule as batch and cell |

## 11g.2 State, cycle and the reaction path (step 2)

* **Parsing** (`core/filename_tokens.py`, used by the import dialog and Re-read): a Charge / Discharge / Pristine / OCV word, case-insensitive,
  tolerating `Dischargeat`, `Chargeat`, `charged`, `pristine`, gives the scan state; a cycle token `C1` / `C2` / `cycle2` gives the cycle
  (default 1, never confused with a C-rate such as `0p05C`; a cycle token is also never taken as a cell id). Both are amber until confirmed
  (`meta.filename_tokens.state / cycle`); picking a value in the control confirms it. Without a branch word the state stays `unknown` and is
  amber-flagged in the scan list and the scan properties.
* **Control.** The segmented ▲▼■? control of the XRD card and of the scan properties is replaced by a small dropdown (Unknown / Pristine /
  Discharged / Charged) plus a small cycle field on the scan's own line (`xrd_widgets.state_dropdown`, `cycle_input`). The Library action bar's
  "Set state…" for many scans is unchanged.
* **Reaction path** (`core/xrd/path.py`, pure): pristine first; then per cycle the discharge branch by DEcreasing potential and the charge branch
  by INcreasing potential; scans of unknown state last (not part of the path, not joined); a scan without a potential after those that have one on
  its branch. Labels: `P`, `D −0.13`, `D −0.40`, `C 1.60`, `C 2.00` (a real minus sign); with more than one cycle the cycle follows the letter
  (`D1 −0.13`, `C2 1.60`).
* **Axis option "Reaction path"** for Phase evolution and Reflection tracking (`TRACK_X`, `XRD_TRACK_X` in plotspec; old panels stay valid): the
  scans are ordered by the path (not by time), drawn at 0, 1, 2 … with the labels as ticks, and consecutive steps are joined ACROSS branches (pristine
  → discharge → charge); unknown-state scans are markers only. "Potential" stays the other option with ▲/▼ branch lines (a line never runs from a
  discharge point to a charge point).

| Topic | Default | How to change |
|---|---|---|
| Axis of a new Phase evolution | still Potential (not Reaction path) | "Horizontal axis" |
| Dropdown order | Unknown, Pristine, Discharged, Charged | — |
| Potential used for ordering | the scan's potential as `XrdService.potential` gives it (stored, else interpolated from cycling) | the scan properties |

## 11g.3 Library layout (step 3)

* **Bug.** With many experiments the Filters panel overlapped the list and hid items. **Cause found** (bounding boxes read in the running app): the
  group sections of the list were flex items of a column with a limited height, so they were shrunk, and Panel's default `max-height: 100%` on a
  Column with no height made every group's rows box exactly as high as the visible list; the rows overflowed their box and were drawn over each
  other.
* **Fix.** The expanded Library is a flex column of the window's height (`calc(100vh - 67px)`; the header bar is 66.1 px, measured). On top, fixed
  (`kabal-library-controls`): search, Group by, Technique, the collapsible Filters card (opening it pushes the list down) and the action bar.
  Below, the list (`kabal-library-list`, `flex: 1 1 0; min-height: 0; overflow-y: auto`) fills what is left and scrolls on its own. Groups, group
  rows and rows do not shrink (`flex-shrink: 0`, `max-height: none`).
* **Test.** `tests/test_visual_library_layout.py`: 34 experiments, Group by None and Batch, Filters closed, open and closed again: the panel fits the
  window, the controls and Filters end above the list, no two rows overlap, no row is squeezed, the list scrolls and its last row ends inside the
  list's box.

## 11g.4 UI style guide, the XRD Experiment card and the dashboard button (steps 4 and 5)

* **Style guide:** `docs/ui_style.md` (tokens in `ui/style.py`): one segmented control with a filled active segment (the global `.bk-btn-group` rule now fills the
  active segment with the accent colour instead of a white chip), a button size scale S 28 / M 32 / L 40 px, a tab bar (bold labels, 3 px accent underline, hairline
  under the bar), an 8 px spacing grid, group labels to the left of a group of controls, icons of at least 16 px, **gold only for "in dashboard"**.
* **XRD workspace layout** (`XrdScanView`): title (scan name, small id) with the dashboard star at the top right; a chips line (type · batch · composition · radiation ·
  date · potential · state; amber while read from the file name and unconfirmed, and for an unknown state); the tab bar (`xrd_widgets.TabBar`, same `active` index as
  `pn.Tabs`); ONE toolbar for every tab in groups with dividers: **View** (axis, log y, grid) | **Window** (◀ width ▶ Full) | **Data** (Raw | Processed | Both, Mark peaks;
  Pattern tab only) | **Processed** (version) ... **Export CSV**; the muted "Active: ..." line; then the plot. The duplicate "PATTERN" card heading, the separate "Pattern" /
  "Peaks" / "Phases" plot titles and the per-plot stars are removed (the one star next to the title captures the visible tab). The full data range is in the tooltip of the
  "Window" label. The side panel no longer holds the star.
* **Dashboard button** (`StarButton`, used by every view): "☆ Add to dashboard" (M size, text + icon); once a panel with the same recipe is in a dashboard, "★ In dashboard"
  with a gold icon and border on a pale gold fill. Contrast, computed: gold `#a67c00` on white 3.82 : 1, on the fill `#fff8e1` 3.59 : 1 (graphics need 3 : 1); text accent
  on the fill 10.81 : 1; the normal button border `#8a8f98` 3.25 : 1.

### Defaults and deviations (11g.4)

| Topic | Choice | Why |
|---|---|---|
| "Export ▾" | a plain **Export CSV** button (the pattern shown); the peak table is exported from the Peaks tab | a Panel download button cannot sit inside a menu; a real menu needs custom JavaScript |
| Toolbar width | one row in a 1903 px window (toolbar 1527 px wide, measured in `test_visual_xrd_card`); in a 1280 px window the groups wrap as whole units (in the screenshot the "Processed" group is on a second line) | the groups need more width than the workspace has at 1280 px |
| Tab widths | the four tabs share the width of the bar | easy targets, clear separation |
| Global segmented style | changed for the whole app (filled accent active segment), not only the XRD card | "one segmented-control style" |
| Axis default of Phase evolution | still Potential | existing panels and habits |

## 11g.5 Generic composition parsing (review round 3, step 1)

* `core/filename_tokens.parse_material(name) -> Material(composition, description)`. A **formula** is built only from element symbols (the 118 of the periodic
  table) and contains a digit (`V2S3`, `TiS2`, `Li6PS5Cl`, `LiFePO4`; `LI2S` is read case-insensitively as `Li2S`; `RC`, `Cyc`, `CNF` and cell ids such as `XCL08` are
  not formulas; a count never starts with 0). A **known term** comes from the project dictionary. A **composite** joins them with `-`; adjacent formulas written
  without a dash are split where a known term ends or before Li / Na / K / Mg that follows a counted element when both parts are formulas (`V2S3Li2S` ->
  `V2S3-Li2S`; `Li6PS5Cl`, `LiFePO4` stay whole). Optional **modifier**: a ratio `\d+(-\d+)+M?` or `only` (also glued: `TiS2only`). Written
  `<ratio> <composite> [only]`: `1-1M V2S3-Li2S`, `TiS2 only`.
* The search starts after the batch token (else after the date). Words in front of the composition are the **description** (`CTRL for`: an all-capital
  word with a vowel is lower-cased, an acronym without one stays). The composition ends at a stop word (state, potential, C-rate, cycle token such as `C2`) or at
  the first word that is not part of it (`V2S3-Mix` -> `V2S3`). Nothing found: empty composition, shown amber "not detected" (metadata editor, XRD import).
* **Dictionary**: project-level, stored in `app_meta['composition_terms']` (JSON list), seeded with LFP, NMC, NCM, LCO, LTO, LPSCl, LGPS, LPS, editable in
  Project ▾ **Composition dictionary…**, loaded when a project opens (`CatalogManager.load_composition_terms` -> `set_known_terms`). **Learning**: a composition the
  user confirms or types (experiment metadata, Assign composition, scan properties, Confirm on a scan) adds its parts that are neither a ratio, `only`, a formula nor
  a known term (`learn_terms`).
* **Matching** (`composition_key`) uses the canonical form, so `V2S3Li2S_1-1M`, `V2S3-LI2S_1-1M` and `1-1M V2S3-Li2S` are one composition in the Library.
* **Decision (user, 2026-11-01):** the words in front of the composition are **not stored separately**; they are already part of the experiment's verbatim
  `description` (the file-name segment that tells apart experiments of one batch and cell). The parser still returns them, nothing writes them to a field, and
  notes stay empty on import (Rule 2). An optional Control tag for control cells is in `DESIGN_BACKLOG.md` section 14.
