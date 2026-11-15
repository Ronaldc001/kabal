# Phase 14 — XPS (PHI Genesis / MultiPak): design

Status: **design only** (2026-11-15). No app code was written in this round. Rules 14 / 15 apply: every statement about the files
in section 1 was read in this session from `tests/data/xps/` (git-ignored by `tests/data/*/`), with a throwaway script in the
scratchpad (not in the repo). An interpretation that was not confirmed is marked **inferred** or **unknown**. Numbers not
computed from the data are written **to be computed**.

Contents: 1 What the files contain · 2 Scope and principles · 3 Import · 4 Core data model · 5 Energy calibration ·
6 Backgrounds · 7 Peak fitting · 8 Quantification · 9 Depth profiles · 10 Views · 11 Storage (schema v17) · 12 Tests and golden
plan · 13 Build steps · 14 Proposed defaults · 15 Open questions.

---

## 1. What the files contain (read in this session)

### 1.1 Files present

| file | bytes | header `FileType` | regions acquired |
|---|---|---|---|
| `Ronal_01_120_14_B25_035V_Dch_01.spe` | 14 864 | `SPECTRUM` | Su1s, C1s |
| `Ronal_01_149_12_B25_prist_01.spe` | 21 741 | `SPECTRUM` | Su1s, Li1s, P2p, S2p, Cl2p, C1s, Ti2p, O1s |
| `Ronal_01_151_14_B25_035V_Dch_01.spe` | 21 743 | `SPECTRUM` | same 8 as 149 |
| `Ronal_01_155_3_B21_prist_01.spe` | 21 095 | `SPECTRUM` | Su1s, Li1s, P2p, S2p, Cl2p, C1s, O1s (wide, see below) |
| `Ronal_01_162_16_B21_21V_Ch_01.spe` | 21 107 | `SPECTRUM` | same 7 as 155 |
| `Ronal_01_172_19_B21_-013V_Dch_03.spe` | 14 885 | `SPECTRUM` | Su1s, C1s |
| `ronal_01_101.vms` | 147 965 095 | VAMAS, 4 blocks | **no spectra**: four `MAPSV` blocks of the stage photo `Ronal_01_101.pho` (2721 × 2729 values each) |

**There is no `.pro` file and no depth profile in any file.** In all six `.spe` headers: `TargetSputterTime: 0.0 min`,
`GCIBSputterRate: 0.0 A/min`, `SputterCurrent: 0.000 uA`, `Presputter: no`. File 172 has `DefectPosComment: sputter_test_02`
(text only, no sputter values). The photo header inside the `.vms` says `Presputter: yes`, `PresputterGun: GCIB`,
`PresputterSetting: 5kV10nA`, `PresputterTime: 6.00 (min)`, dated `2026 11 6`; the six spectra are dated `2026 11 9`.

### 1.2 `.spe` structure (decoded, every byte accounted for)

A `.spe` file is an ASCII header followed by one binary block:

1. **Header**: CRLF text from `SOFH` to `EOFH`, `Key: value` lines (about 290 lines). Instrument fields read:
   `InstrumentModel: GENESIS`, `SoftwareVersion: SS 3.5.2.2`, `XraySource: Al 1486.6 mono`, `XrayPower: 25.00 W`,
   `XrayBeamDiameter: 100.0 um`, `SourceAnalyserAngle: 45.0 d`, `AnalyserWorkFcn: 4.382 eV`, `AnalyserMode: FAT`,
   `EnergyReference: none 0.0`, `EgunNeutMode: Neutralize`, `AutoEGunNeut: yes`, `AutoIonNeut: yes`, `FileDate: 2026 11 9`
   (a date, **no time of day** anywhere), `DefectPosID`, `DefectPosName`, `DefectPosComment`, `StagePosition`, and the GCIB
   settings (`GCIBBeam: 5.000 kV`, `GCIBClusterSize: 2000 atom`, `GCIBEnergyPerAtom: 1.25 eV/atom`).
2. **Region table** in the header. `SpectralRegDefFull` / `SpectralRegDef2Full` describe the acquisition template (9 rows in
   149, including a `V2p3` row 507–527 eV whose second field is `0`); `NoSpectralReg` + `SpectralRegDef` / `SpectralRegDef2`
   describe what was acquired (the `V2p3` row is absent in 149). Example acquired row:
   `SpectralRegDef: 6 6 C1s 6 201 -0.1000 296.0000 276.0000 295.0000 277.0000 1.600000 27.00 HEIGHT`.

   | field | example | meaning | status |
   |---|---|---|---|
   | 1, 2 | `6 6` | region index, acquisition index | inferred (sequential); in the `Full` list field 2 is 1/0 (enabled?) — inferred |
   | 3 | `C1s` | region name as typed in MultiPak (`Su1s` = survey) | read |
   | 4 | `6` | atomic number (Li 3, C 6, O 8, P 15, S 16, Cl 17, Ti 22, V 23; survey 111) | inferred, consistent in every row |
   | 5 | `201` | number of points | **verified** (= points in the binary block) |
   | 6 | `-0.1000` | step (eV) | **verified**: start + step·(n−1) = end in every region |
   | 7, 8 | `296 276` | first and last energy (eV), binding energy, decreasing | verified arithmetic; "binding energy" inferred (survey 1100 → 0 eV with Al Kα) |
   | 9, 10 | `295 277` | start + 1 / end − 1 for narrow regions, equal to 7, 8 for the survey | **unknown**, not used |
   | 11 | `1.600000` | a time-like value; 0 in the `Full` list | **unknown** (see below), not used |
   | 12 | `27.00` | pass energy (eV): 224 survey, 27 narrow, 55 for C1s in file 120 | inferred; to confirm |
   | 13 | `HEIGHT` | unknown | not used |
   | Def2: 2 | `20.0` | region width (eV) | verified (= start − end) |
   | Def2: 3 | `10` | integer 1–30, probably the number of sweeps | inferred |
   | Def2: 4–6 | `0 8 1` | unknown (field 5 is 1 for surveys, 8 for narrow regions, 4 for the PE 55 region) | not used |

   Field 11 equals Def2 field 3 × a constant: × 0.16 for the narrow regions of 120, 149, 151 and 172, × 0.32 for those of 155
   and 162; the surveys have 0.02 or 0.04. `SurvNumCycles` (1 or 2) does **not** follow Def2 field 3 of the survey (155: 2 vs 1;
   172: 1 vs 2). So no dwell time or sweep count is used for any calculation until the user confirms them in MultiPak.
3. **Binary block** after `EOFH\r\n` (little endian):

   | offset (from block start) | content | status |
   |---|---|---|
   | 0 | int32 = 1 | unknown |
   | 4 | int32 = number of regions | verified (= `NoSpectralReg`) |
   | 8 | int32 = 96 × number of regions | verified (descriptor bytes) |
   | 12 | int32 = 16 | verified (length of this block header) |
   | 16 + 96·k | 24 int32 descriptor: [0] region index, [1] 1, [2] 1, [3] region index, [4] 1, [5] n points, [6] 1, [7] 1, ASCII tags `pnt`, `sar`, `c/s`, `f4`, [19] byte count = 4·n, [20] data offset, [21..23] 0 | n, byte count and offset **verified**; the 1s and `pnt` / `sar` unknown (may be cycle / area counts in a profile: unverifiable without one) |
   | data offset | n × float32, intensity in **counts per second** (tag `c/s`) | values finite and positive in all regions; the last data byte equals the file size in **all six files** |

   The first value belongs to the first (highest) binding energy. Sanity check computed from the data: the maximum of the
   stored C 1s region lies at 281.7–284.0 eV on the **uncorrected** axis depending on the file (e.g. 284.0 eV in 149, 282.3 eV in
   162, 281.7 eV in 172), i.e. the axis is binding energy and the files need a per-spectrum charge correction (section 5).
4. **V 2p and O 1s.** In the B21 files (155, 162) the region named `O1s` (atomic number 8) runs **540 → 507 eV, 331 points**,
   so V 2p and O 1s are one region. In the B25 files (149, 151) `O1s` runs 543 → 523 eV and the template's `V2p3` row was not
   acquired: **these files contain no V 2p3/2 region**. Ti 2p (469 → 449 eV) is present only in 149 and 151.

### 1.3 Not found / not decoded

* **Sensitivity factors (RSF):** none in any header. MultiPak keeps them in its own database.
* **Transmission function:** `TFCParameters` (33 numbers), `IntensityCalCoeff: 38.903 0.245`, `IntensityRecal: no` and 32
  `Channel Info` gains are present but not decoded; whether the stored c/s are transmission-corrected is **unknown**.
* **Acquisition time of day:** absent (date only). A time axis across acquisitions is not possible from these files.
* **Depth profile storage** (`.pro`, cycles, sputter times): no sample, nothing decoded. Not guessed (rule 4).
* `SurvTimePerStep: 20.000000`, `Detector Acq Time: 20.0 (min)`: meaning unknown, not used.

### 1.4 File names

`Ronal_01_149_12_B25_prist_01` = `FileDesc` (`Ronal_01`) · file counter (149) · stage position id (12) · then the position name
typed at the instrument, which is also in the header as `DefectPosName: B25_prist_01`. **Verified:** the third token equals
`DefectPosID` in all six files. Running the existing parsers on these names (scratch script, read-only):

| name part | `parse_xrd_filename` gives | probable meaning (to confirm, Q3) |
|---|---|---|
| `B25`, `B21` | batch | batch |
| `035V` | **35.0 V** | 0.35 V? |
| `21V` | **21.0 V** | 2.1 V? |
| `-013V` | **−13.0 V** | −0.13 V? |
| `prist`, `Dch`, `Ch` | state **None** (not recognised) | pristine / discharged / charged |
| `_01`, `_03` | nothing (no cycle) | repeat / spot number? |
| — | no cell id, no composition | — |

So the potential convention of these names differs from the "p" decimal of the XRD names, and the import must not reuse the XRD
potential rule unchanged. Nothing is decided here (rules 10, 18).

---

## 2. Scope and principles

* XPS is **a technique of an experiment or a sample**, like XRD (Phase 11b): no new top-level mode. An acquisition without an
  experiment is a sample-only entry in its batch group (pristine powders, references).
* **Non-destructive.** The stored intensities never change. Calibration, background, fit models and quantification settings are
  stored parameters; results are derived on read and cached (like XRD processing).
* **SI-like internal units for XPS:** energies in eV (the domain unit; no conversion to J), intensity in counts per second as
  stored, sputter time in s. Binding energy is the stored axis; kinetic energy is derived only for display if asked.
* `core/xps/` imports no Panel, DuckDB or UI (rule 3).
* Every number shown on a fit or a quantification carries its provenance (calibration reference, background, RSF source).

## 3. Import

### 3.1 Detection (by content, never by extension)

`core/xps/detect.py::detect_xps_format(head: bytes)`:

* `SOFH\r\n` at byte 0 and `Technique: XPS` → **PHI MultiPak native**. `FileType: SPECTRUM` → spectrum reader;
  `FileType: PROFILE` (or any other type) → "not supported yet" with the exact type in the message until a sample exists (Q1).
* First line `VAMAS Surface Chemical Analysis Standard Data Transfer Format` → **VAMAS** (ISO 14976).
* Otherwise a two-column numeric text with a decreasing or increasing energy column and an `eV` / `BE` / `Binding` header word →
  **ASCII** (MultiPak or CasaXPS export), mapped with the generic column mapper rules.

### 3.2 PHI `.spe` reader (`core/xps/formats_phi.py`)

* Parse the header into an ordered dict (repeated keys such as `Channel Info` kept as lists); keep the full text in the
  acquisition metadata.
* Region table from `NoSpectralReg` / `SpectralRegDef` / `SpectralRegDef2` only (the `Full` rows are the template).
* Binary block exactly as in 1.2; **validation inside the reader**: block header region count = `NoSpectralReg`, descriptor
  bytes = 96·n, every descriptor's n = header n, byte count = 4·n, the tag reads `f4` and `c/s`, data inside the file and the
  last data byte = file size. Any mismatch is an error naming the check (no partial import).
* Energy axis: `start + step · i`; the header values are kept so a stored spectrum can be re-derived.
* Region → element / line: the name (`S2p`, `V2p3`, `Su1s`) and the atomic number. The line label is parsed from the name
  (`<Element><n><l>[j]`); `Su1s` / atomic number 111 = survey. The joint `O1s` region of the B21 files is labelled by its name
  but its range is shown (`O1s · 540–507 eV`), and the fit view offers V 2p components inside it.
* Values kept as **unverified metadata only** (shown in the properties, never used): field 11, Def2 fields 3–6, `SurvNumCycles`,
  `SurvTimePerStep`, `Detector Acq Time`, the transmission-function fields.
* `XPS_PARSER_VERSION` recorded with each acquisition.

### 3.3 Fallbacks

* **VAMAS**: a reader for `NORM` and `SDP` experiment modes, `REGULAR` scans, technique `XPS` (corresponding variables, the
  abscissa label / start / increment, and the "experimental variable" used by depth-profile exports for the sputter time).
  `MAP` / `MAPSV` blocks (images such as the `.vms` above) are skipped with a message ("image block, not a spectrum").
  Whether MultiPak writes the sputter time into the experimental variable or into a comment line is **unknown** (Q1).
* **ASCII**: two columns (BE, intensity) per region; the region name comes from the file name or the user.
* A file that holds the same acquisition as one already imported (same region names, ranges and identical intensities) is
  flagged as a duplicate, like electrochemistry files.

### 3.4 Names, batch, state, potential

* Batch from a `B<number>` token, amber until confirmed (rule 18); the position name `DefectPosName` is the source of the
  tokens (it is what the user typed at the instrument; the file name only adds the file counter and position id).
* Stage position id and name are stored as metadata (`position_id`, `position_name`): two files with the same position are the
  same spot (120 and 151 share position 14 `B25_035V_Dch_01`).
* State and potential: **blocked on Q3**. Until answered the import shows the raw token text (`035V`, `Dch`) amber and stores
  no potential.
* Attach: like XRD, an experiment is proposed only when batch **and** cell match. These names carry no cell id, so every file
  would become a sample-only entry under its batch unless the user picks an experiment in the import dialog (Q4).

### 3.5 Raw bytes

The `.spe` files are 15–22 kB: the raw bytes are stored in `raw_files` (as for electrochemistry; XRD stores only the hash) so a
reader fix can **Reprocess** them. VAMAS files above a size limit (default 50 MB, **proposal**) are stored as hash only, with a
note.

## 4. Core data model (`core/xps/model.py`)

```
XpsAcquisition   one measurement event (one .spe, or one cycle of a profile)
  id, source, header (dict), photon_energy_eV (1486.6 from "Al 1486.6 mono"), work_function_eV,
  source_analyser_angle_deg, position_id, position_name, date, sputter_time_s (None for a single spectrum),
  cycle_index (0 for a single spectrum), regions: list[XpsRegion]
XpsRegion
  name, line (element, orbital, j or None), atomic_number, be_eV: ndarray (as stored), intensity_cps: ndarray,
  pass_energy_eV, n_points, step_eV, raw_fields (unverified header values)
XpsSeries        acquisitions of one spot ordered by sputter time (a depth profile), or a single acquisition
```

## 5. Energy calibration (`core/xps/calibration.py`)

* **One shift per acquisition** (one spot at one time): ΔE = E_ref − E_measured, applied to **every region** of that acquisition.
  In a depth profile each cycle (sputter step) has its own shift; neutralisation can drift between cycles.
* **Reference choices** (selectable, stored with the acquisition):
  1. `C 1s` adventitious carbon, default 284.8 eV (editable value).
  2. **An internal peak**: any fitted component, e.g. S 2p3/2 of PS4³⁻, with a user value (no built-in value is assumed; Q6).
  3. A typed shift (manual).
  4. None (the `EnergyReference: none 0.0` state of the files).
* **Measured position**: the centre of the chosen fit component (preferred), or, before any fit exists, the maximum of a
  Savitzky–Golay-smoothed region inside a ±window (the method is stored and shown: "from fit" / "from maximum").
* **Depth profiles**: the reference can change along the series ("C 1s for cycles 0–1, S 2p3/2 PS4³⁻ from cycle 2 on" — the
  adventitious carbon disappears after sputtering). Stored as a list of (cycle range, reference). Cycles whose reference
  component cannot be found keep **no** shift and are flagged (never interpolated silently); "interpolate from neighbours" is an
  explicit option.
* Calibration is applied on read (the stored axis stays as measured). Every plot title / ⓘ recipe names the reference.
* Comparing acquisitions calibrated against different references is allowed but noted under the plot.

## 6. Backgrounds (`core/xps/background.py`)

All pure functions `(be, y, params) -> background`, endpoints chosen in eV, each endpoint value = mean over a small averaging
window (default ±0.3 eV, **proposal**).

* **Shirley** (default): iterative, B(E) proportional to the peak area at lower binding energy, until the change falls below
  1e-6 of the step height or 50 iterations; failure to converge is reported, not hidden.
* **Tougaard**: universal cross-section K(T) = B·T / (C + T²)², C = 1643 eV², B fitted so the background meets the
  high-BE endpoint (or user-fixed); three-parameter variant (C, D) **later** if asked.
* **Linear**: straight line between the endpoints.
* **Offset Shirley / Shirley + linear slope**, for regions with sloped pre-edges: proposal, later step.
* **Joint V 2p + O 1s background**: one background over a single range that covers both lines (the B21 `O1s` region,
  507–540 eV), with the components of both fitted together (O 1s sits on the high-BE side of V 2p1/2). For files where V 2p
  and O 1s are separate regions, a joint background is not possible and the view says so.
* **Optimised background**: option to fit the Shirley endpoints together with the components (a "background in the fit"); off
  by default.

## 7. Peak fitting (`core/xps/fit.py`, `core/xps/lineshapes.py`)

### 7.1 Line shapes

* **GL(m)** in the CasaXPS product form: `exp(−4 ln2 (1 − m/100)(x − E)²/F²) / (1 + 4 (m/100)(x − E)²/F²)`, m = 0–100
  (% Lorentzian), height-normalised; the area is integrated numerically on a fine grid and reported.
* **SGL(m)** (sum form) and **pseudo-Voigt** (η, area-normalised; the same function as `core/xrd/peaks.pseudo_voigt`, reused).
* Asymmetric shapes (LA(α, β, m), Doniach–Šunjić) for conductive phases: **later step**, only if asked.
* Every component: centre, FWHM, m (or η), area; bounds on each.

### 7.2 Doublets

A **doublet object** owns two peaks (j = 3/2, 1/2 for p; 5/2, 3/2 for d): `centre_low` free, `centre_high = centre_low + Δ`
with Δ **fixed** (or bounded), `area_high = r · area_low` with r = 0.5 for p (2:1), shared shape m, and an FWHM policy.

| line | Δ default (eV) | area ratio | FWHM policy (default) | source |
|---|---|---|---|---|
| S 2p | 1.18 | 2 : 1 | shared | user brief |
| P 2p | 0.86 | 2 : 1 | shared | user brief ("~0.86") |
| Cl 2p | 1.6 | 2 : 1 | shared | user brief ("~1.6") |
| V 2p | 7.3–7.6 (bounded) | 2 : 1 (can be freed) | separate, bounded ratio (Q7) | user brief |
| Ti 2p | per component, user value (Q7) | 2 : 1 | **separate** (Coster–Kronig broadening of 2p1/2) | user brief |

Doublet defaults live in an editable project table (`xps_line_defaults`, section 11), not in code constants only, so the
user can adjust a splitting once for the project.

### 7.3 Linking across depth steps and spectra

* A fit model is a **template** applied to a series. Each parameter of each component has a link mode:
  `free` (per spectrum) · `shared` (one value for the whole series, e.g. FWHM of PS4³⁻ S 2p) · `fixed` · `offset from` another
  component (chemical shift fixed, e.g. a second sulfur species at +ΔE from PS4³⁻).
* **Global fit**: all spectra of the series are fitted together with one parameter vector; the Jacobian is block-sparse
  (shared parameters touch every block), which keeps 20–50 depth steps tractable. Sequential fit (each step starting from
  the previous result) is the fallback and the default for the first pass.
* A component that drops below 3 × its own 1σ area in a step is flagged `not significant` in that step (like the XRD 5σ rule;
  the threshold is a **proposal**).

### 7.4 Fit quality

Residuals (data − model) plotted under every fit, standardised by √counts when counts can be recovered (c/s × time is not known
until the dwell / sweep fields are confirmed; until then unweighted, and the residual plot says so), reduced χ² (only when
weighted), R², the Abbe criterion (used by CasaXPS for structured residuals), parameter 1σ and correlation warnings
(|ρ| > 0.95), and "at bound" flags.

### 7.5 Fitting library — proposal

| option | pros | cons |
|---|---|---|
| **A. Own layer on `scipy.optimize.least_squares`** (recommended) | no new dependency; keeps the `core/` rule (numpy / scipy / pandas only) and the Pyodide plan; XRD already fits pseudo-Voigts this way; links and doublets are an explicit parameter map (free vector → full parameters) that is easy to test; sparse Jacobian for global depth fits; bounds native (`trf`) | we write and maintain the parameter-mapping layer (~300–500 lines), the error propagation for derived values (doublet partner areas, % components) and the report |
| **B. `lmfit`** (new dependency) | mature `Parameters` with bounds and `expr` constraints, ready-made reports, confidence intervals, built-in Voigt / pseudo-Voigt models | new dependency + its own (asteval, uncertainties, dill: **to verify** in a throwaway environment, as was done for gemmi); `core/` would import it (PRD 4.1 lists only numpy / scipy / pandas / galvani: needs your approval); `expr` strings are evaluated by asteval (harder to test exhaustively); global fits over many spectra build one big dense problem (no sparse Jacobian); licence BSD-3 (**to verify**) |

Recommendation: **A**, with the parameter map designed so that `lmfit` could be dropped in later behind the same interface.
Decision is yours (Q2).

## 8. Quantification (`core/xps/quant.py`)

* Atomic % = (A_i / RSF_i) / Σ_j (A_j / RSF_j), with A the background-subtracted area of a region (or the sum of a doublet's
  two components; or a single component for **component %** within an element).
* **RSF table**: no RSF is in the files (1.3). A project table `xps_rsf` (element, line, RSF, source, note), empty at the start
  and editable; **import from a MultiPak export** of the user's RSF table (format **unknown**: needs a sample, Q5). No values are
  shipped in code unless you provide or approve a list.
* Only regions measured at **the same pass energy** are quantified together; mixing pass energies is refused with a message
  (survey 224 eV vs narrow 27 eV in these files; file 120 has C 1s at 55 eV).
* Whether the RSFs expect transmission-corrected data, and whether the stored c/s already are, is unknown (1.3): the
  quantification banner says "relative atomic %, RSF source: …" and is a WARNING until Q5 is answered.
* Uncertainty: the area 1σ from the fit is propagated to atomic % (shown as ± in tables, error bars in plots).
* Element totals for overlapping regions (the joint V 2p + O 1s region) come from the components assigned to each element.

## 9. Depth profiles (`core/xps/profile.py`)

* **Model (format-independent):** a profile is an `XpsSeries` of acquisitions of one spot, each with `cycle_index` and
  cumulative `sputter_time_s`; the GCIB settings are stored once.
* **Readers:** `.pro` (native) is **blocked** until a sample file exists (Q1). Two paths that can work before that:
  a profile exported to VAMAS (one block per region per cycle), and a **set of `.spe` files** of one spot ordered by the user
  (each with a typed sputter time).
* **Axis:** sputter time (s or min). **Never depth**: the header has `GCIBSputterRate: 0.0 A/min`; a depth axis needs a
  rate typed by the user and is labelled "depth (nominal, rate x nm/min)".
* Calibration per cycle (section 5), fit template + links (7.3), atomic % and component % per cycle (section 8).

## 10. Views

### 10.1 Experiment view — XPS card and workspace

* **XPS card** (only when the experiment / sample has XPS), half width like EIS / XRD: one compact plot (the last-used region,
  default the survey), a line `N acquisitions · regions S 2p, P 2p, …` and `⤢ Expand`.
* **Workspace** (shared `ExpandedChrome`, same tab bar as XRD): **Survey · Regions · Fit · Quantification · Profile**
  (Profile only for a series).
  * *Survey*: the survey with element-line markers (from the region names and a small line table), BE axis reversed
    (high → low, the XPS convention).
  * *Regions*: one region at a time or a small-multiples grid; calibrated / as measured toggle; the active line
    `Calibration: C 1s 284.8 eV (from fit) · ΔE = … eV`.
  * *Fit*: background controls, components / doublets table, residual plot under the fit, quality metrics, "Apply template to
    series", "Save as template".
  * *Quantification*: RSF source, region/component selection, the atomic % table with ±1σ, export CSV.
  * *Profile*: stacked spectra vs sputter time (the XRD cascade renderer), heatmap (BE × sputter time; reuses
    `core/xrd/heatmap.normalise_rows` and the XRD heatmap figure code), atomic % vs sputter time, component % vs sputter time.

### 10.2 Compare

* Plot button **XPS** (shown when a compared experiment has XPS), with a view selector: **Region overlay** (one region across
  samples, e.g. S 2p of pristine / 0.35 V / 2.1 V; normalisation: none / max / area / to a chosen peak), **Stacked**,
  **Atomic % bars** (one group per sample), **Component % bars**, and **Profile overlay** (atomic % vs sputter time of several
  samples). Each sample uses its own stored calibration and fit (like the XRD "active processing" rule).
* Order of ex-situ states: the reaction-path ordering of XRD (`core/xrd/path.py`) is reused once state / potential are known.

### 10.3 Dashboard ☆ and PlotSpec

New kinds (spec v4, following the v3 precedent of `rate_summary`): `xps_survey`, `xps_region`, `xps_fit`, `xps_quant`,
`xps_overlay`, `xps_profile_stack`, `xps_profile_heatmap`, `xps_profile_atomic`, `xps_profile_component`. A panel stores the
full recipe (acquisition ids + name snapshots, calibration, background, fit model **and** result id, RSF table snapshot), so it
never changes when the acquisition's settings change later (the XRD 11c rule). ⓘ recipe on every XPS panel; Edit returns to the
view of origin. `xps_overlay` with a potential axis joins `POTENTIAL_KINDS` only if a potential axis is added (not planned).

### 10.4 Templates and export (Phase 8d)

All XPS figures are ordinary Plotly figures built through the same style path, so the project default template, the Style panel,
SVG / PDF / PNG / TIFF export, source CSV and the embedded recipe apply unchanged. XPS-specific: the reversed BE axis is part of
the figure, not of the template; a "fit envelope / components / residual" line-style group is added to the template's curve
styles.

## 11. Storage — schema v17

Next free version: `CURRENT_SCHEMA_VERSION = 16` in `storage/schema.py` (read); `docs/phase_10_xrd_plan.md` names no schema
change. If anything else lands first, XPS takes the next number. Migration `v16 → v17` adds tables only (automatic backup as
usual), all added to `SCHEMA_TABLE_STATEMENTS` (Compact) and `CANONICAL_PRIMARY_KEYS`.

* `xps_acquisitions`: `acq_id` (`XPS-0001`, counter in `app_meta`), name, batch, composition, `experiment_id` (optional),
  sample name, state (+ source / confirmed), potential_V (+ source), reference electrode, `position_id`, `position_name`,
  `series_id` (profile; null for a single spectrum), `cycle_index`, `sputter_time_s`, date, file name / sha256 / format / parser
  version, photon energy, work function, analyser angle, `calibration_json`, `meta_json` (full header + unverified fields),
  notes, created / updated.
* `xps_regions`: (`acq_id`, `region_index`) → name, element, line, atomic number, pass energy, n points, start / step (eV),
  `raw_fields_json`.
* `xps_points`: (`acq_id`, `region_index`, `point_index`) → `be_eV`, `intensity_cps` (physically ordered, no ART index, like
  `eis_points`).
* `xps_series`: `series_id`, name, spot (position id / name), GCIB settings, sputter-rate (user, optional), notes.
* `xps_fit_models`: `model_id`, scope (`acquisition` / `series` / `template`), target ids, region name, name,
  `model_json` (background, components, doublets, link modes, bounds), engine version, created / updated.
* `xps_fit_results`: `result_id`, `model_id`, `acq_id`, region, `params_json` (values, 1σ, at-bound flags), `metrics_json`,
  model hash (a result whose model changed is stale and redrawn as such).
* `xps_rsf`: (element, line) → rsf, source, note.
* `xps_line_defaults`: (element, line) → doublet splitting, ratio, FWHM policy, source.
* `raw_files`: reused for the `.spe` bytes (3.5).

## 12. Tests and golden plan

**Committed (synthetic, no user data):**
* A byte-level `.spe` builder (header + block header + descriptors + float32), like the STOE `.raw` builder: reader round trip;
  each validation check fails on a corrupted copy (wrong count, wrong byte count, truncated data, wrong tag).
* VAMAS: a hand-written minimal NORM file and a MAPSV block that must be skipped.
* Shirley on a synthetic peak + step with a known step height (background recovered within a tolerance to be fixed in the test);
  Tougaard on a synthetic loss tail; linear trivial.
* GL(m) / SGL / pseudo-Voigt: m = 0 is a Gaussian and m = 100 a Lorentzian of the given FWHM; numerical area vs analytic.
* Doublets: a synthetic S 2p (known Δ, 2:1, noise) is fitted back within 1σ; the constraint holds exactly; Ti 2p with separate
  FWHM recovers both widths.
* Linking: a synthetic 10-step profile with one shared FWHM and a component that fades out; global and sequential fits agree.
* Calibration: a synthetic C 1s at 282.0 eV shifted to 284.8 eV moves every region of the acquisition by the same ΔE; the
  per-cycle reference switch works; a missing reference gives no shift and a flag.
* Quantification: known areas and RSFs → known atomic %; mixed pass energies refused; 1σ propagation vs Monte Carlo.
* Storage / migration v16 → v17 / Compact; PlotSpec round trip of every new kind; visual tests per view with saved PNGs.

**Local golden tests on the user's files** (`tests/data/xps/`, skipped when absent, never committed):
* Reader: for each of the six files, region names, point counts, axis endpoints, pass energies and the byte accounting
  (1.2) — these are file facts, already read.
* Intensities: a per-region checksum snapshot written once by the reader (`tests/_golden_local/`, like Phase 9d.1), plus a
  **point-by-point comparison against a MultiPak ASCII export** of the same file when the user provides one (Q8). The reader
  is not considered validated before that comparison.
* Calibration / fit / quantification goldens: values **to be computed** and written to a validation report
  (`docs/xps_validation_report.md`) that the user checks against MultiPak; only approved values become regression tests
  (PRD 13.2, rule 14).
* VAMAS: `ronal_01_101.vms` must be recognised and refused as "image blocks only" quickly (it is 148 MB: the test reads only
  the block headers, with a time limit).

## 13. Build steps (one review each)

* **14a** Reader + detection + storage v17 + import dialog rows (no fitting): survey and region plots, XPS card, Library tag
  `XPS`, technique filter. Blocked parts: state / potential tokens (Q3), attach rule (Q4).
* **14b** Calibration + backgrounds + Regions tab.
* **14c** Fitting engine (library per Q2), doublets, Fit tab, residuals, templates.
* **14d** Quantification + RSF table (Q5).
* **14e** Depth profiles: series model, VAMAS / set-of-`.spe` path; `.pro` when a sample exists (Q1); global fits; Profile tab.
* **14f** Compare views, Dashboard kinds, ⓘ recipes, export.

## 14. Proposed defaults (to approve, rule 10)

| topic | proposal |
|---|---|
| Calibration reference | C 1s 284.8 eV, from the fitted C–C/C–H component, else the smoothed maximum |
| Background | Shirley, endpoints = region ends ± 0.3 eV averaging |
| Line shape | GL(30) |
| Doublet FWHM | shared, except V 2p and Ti 2p (separate) |
| Fit weights | unweighted until counts per point can be recovered (dwell / sweeps confirmed) |
| Significance | component area ≥ 3σ, else flagged |
| Profile axis | sputter time in min; depth only with a typed rate |
| Large VAMAS raw bytes | not stored above 50 MB (hash only) |
| Compare normalisation | none (absolute c/s) for one region across samples measured at the same pass energy; max otherwise |

## 15. Open questions

1. **Depth profiles.** None of the files is a profile (no `.pro`, all sputter fields 0). Can you put one GCIB depth profile in
   `tests/data/xps/` as **`.pro`** and, from MultiPak, the same profile exported as **VAMAS** (and, if possible, ASCII)? Were the
   profiles saved as one `.pro`, or as one `.spe` per sputter step? Is `_03` in `B21_-013V_Dch_03` / `sputter_test_02` part of a
   sputter test?
2. **Fitting library:** own layer on scipy `least_squares` (recommended, no new dependency) or `lmfit` (new dependency, also
   in `core/`)?
3. **Potential and state in the names.** Is `035V` = 0.35 V, `21V` = 2.1 V and `-013V` = −0.13 V (implied decimal after the
   first digit)? Then how would 1.5 V be written (`15V`)? Are `prist`, `Dch`, `Ch` = pristine / discharged / charged? Is the
   final `_01` / `_03` a spot or repeat number?
4. **Attach to experiments.** The names have batch but no cell id. Should an XPS acquisition attach to an experiment (which
   one, for `B25_035V_Dch`?), or stay a sample entry under its batch with the state / potential as metadata?
5. **RSFs.** Which RSFs do you use in MultiPak (the PHI factors for the Genesis)? Can you export the table, and does MultiPak
   apply a transmission correction to the data before quantification? Until then quantification is shown as relative with a
   warning.
6. **Internal reference.** Which binding energy do you use for S 2p3/2 of PS4³⁻ (I will not assume one), and from which
   sputter step on should it replace C 1s by default?
7. **V 2p and Ti 2p.** V 2p: free or fixed 2:1 area, separate FWHM for 2p1/2? Ti 2p: which splitting(s) per species? Should V 2p
   satellites / O 1s overlap be modelled explicitly?
8. **Validation export.** Can you export one file (e.g. `Ronal_01_149_12_B25_prist_01`) from MultiPak as ASCII, so the reader
   can be validated point by point (and the c/s convention checked), and confirm in MultiPak the pass energy, sweeps and dwell
   of one region (to decode header fields 11 and Def2 3)?
9. **B25 files have no V 2p3/2 region** (the template row `V2p3` was not acquired; `O1s` covers 523–543 eV). Expected, or is the
   V 2p data in another file?
10. **Kinetic energy / Auger.** Is a kinetic-energy axis or Auger parameter needed (not planned)?
