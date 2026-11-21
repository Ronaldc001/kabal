# Phase 14 — XPS (PHI Genesis / MultiPak): design

Status: design written 2026-11-15 (round 1); the user's answers, the `.pro` findings and the physics checks were added the same
day (round 2, sections 0, 1.5, 1.6); **step 14a is built** (section 16). Rules 14 / 15 apply: every statement about the files in
section 1 was read in this session from `tests/data/xps/` (git-ignored by `tests/data/*/`), with throwaway scripts in the
scratchpad (not in the repo). An interpretation that was not confirmed is marked **inferred** or **unknown**. Numbers not
computed from the data are written **to be computed**.

Contents: 0 Decisions · 1 What the files contain · 2 Scope and principles · 3 Import · 4 Core data model · 5 Energy calibration ·
6 Backgrounds · 7 Peak fitting · 8 Quantification · 9 Depth profiles · 10 Views · 11 Storage (schema v17) · 12 Tests and golden
plan · 13 Build steps · 14 Proposed defaults · 15 Open questions · 16 Step 14a as built.

---

## 0. Decisions given by the user (2026-11-15, final)

1. **No more files.** What is in `tests/data/xps/` is everything: six `.spe`, two `.pro`, one `.vms` (photo only). There will be
   **no VAMAS or ASCII export**, so the readers are validated by physics and internal consistency instead (byte counts, energy
   axis vs region table, doublet splittings measured on real peaks, C 1s after calibration, the trend across sputter cycles):
   section 1.6. The VAMAS and ASCII fallbacks of 3.3 stay in the design but have no sample to test against.
2. **Fitting:** own layer on `scipy.optimize.least_squares`, **no new dependency** (option A of 7.5).
3. **File names (XPS files only):** the potential has an **implicit decimal after the first digit**: `035V` = 0.35 V,
   `21V` = 2.1 V, `-013V` = −0.13 V (`05V` = 0.5 V). The XRD "p" convention stays for XRD. `prist` = pristine, `Dch` = discharged,
   `Ch` = charged. All amber until confirmed. One file says `013V` but is really −0.13 V (the minus is missing): the potential must
   be easy to correct by hand when confirming, and a **discharged sample with a positive potential near 0 V gets an amber
   "check sign" hint**.
4. **Attach:** as XRD, each XPS sample is an **ex-situ entry under its batch** with state and potential, comparable in Compare;
   an optional link to a cycling experiment.
5. **RSFs:** no table is available. **Component fractions within one region** (chemical states) need no RSF and are the priority.
   Atomic % across elements uses an editable RSF table (empty by default, source shown) and stays **disabled until RSFs are
   entered**. No built-in values.
6. **Build order:** surface spectra first (14a), depth profiles later (14e).
7. **Optional "Theoretical (Al Kα)" RSF set** (Scofield cross-sections × IMFP × approximate transmission, labelled
   semi-quantitative): only from a published, citable table stored in the repo with its reference, never typed from memory.
   **Left out:** no such table is in the repository or among the user's files, and none was added in this round (copying a table
   from an outside source needs its licence checked and the user's approval first). The option can be added later if a citable
   table file is provided.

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

*(Round 1.)* **There is no `.pro` file and no depth profile in any file.** *(Round 2: two `.pro` files were added afterwards,
`Ronal_01_163_17_B21_05V_Dch_02_1.pro` (50 313 B) and `Ronal_01_164_13_B25_05V_Dch_01_1.pro` (39 476 B); see 1.5.)* In all six `.spe` headers: `TargetSputterTime: 0.0 min`,
`GCIBSputterRate: 0.0 A/min`, `SputterCurrent: 0.000 uA`, `Presputter: no`. File 172 has `DefectPosComment: sputter_test_02`
(text only, no sputter values). The photo header inside the `.vms` says `Presputter: yes`, `PresputterGun: GCIB`,
`PresputterSetting: 5kV10nA`, `PresputterTime: 6.00 (min)`, dated `2026 11 6`. The spectra are dated `2026 11 9` (120, 149, 151, 155), `2026 11 10` (162) and `2026 11 11` (172) *(corrected in round 2: round 1 said all six were `2026 11 9`, a line not read for every file)*; both `.pro` files `2026 11 10`.

### 1.2 `.spe` structure (decoded, every byte accounted for)

A `.spe` file is an ASCII header followed by one binary block:

1. **Header**: CRLF text from `SOFH` to `EOFH`, `Key: value` lines (about 290 lines). Instrument fields read:
   `InstrumentModel: GENESIS`, `SoftwareVersion: SS 3.5.2.2`, `XraySource: Al 1486.6 mono`, `XrayPower: 25.00 W`,
   `XrayBeamDiameter: 100.0 um`, `SourceAnalyserAngle: 45.0 d`, `AnalyserWorkFcn: 4.382 eV`, `AnalyserMode: FAT`,
   `EnergyReference: none 0.0`, `EgunNeutMode: Neutralize`, `AutoEGunNeut: yes`, `AutoIonNeut: yes`, `FileDate` (e.g. `2026 11 9`)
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
   | data offset | n × float32, intensity in **counts per second** (tag `c/s`) | values finite and positive in all regions of the six `.spe` (the survey of profile 163 has points at 0 c/s, round 2); the last data byte equals the file size in **all six files** |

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
potential rule unchanged. *(Decided in round 2, section 0 item 3.)* The `.pro` names end with an extra `_1`
(`B21_05V_Dch_02_1`), whose meaning is unknown; their `DefectPosName` has no `_1` (`B21_05V_Dch_02`, `B25_05V_Dch_01`).

### 1.5 The `.pro` depth-profile files (round 2, read in this session)

| file | `FileType` | `SputterMode` | `NoDPDataCyc` | regions (in acquisition order) | pass energy |
|---|---|---|---|---|---|
| `Ronal_01_163_17_B21_05V_Dch_02_1.pro` | `DEPTHPRO` | `Alternating` | 4 | Su1s, C1s, O1s (540 → 507 eV, 331 points), S2p, Cl2p, P2p | 224 (survey), 55 |
| `Ronal_01_164_13_B25_05V_Dch_01_1.pro` | `DEPTHPRO` | `NoSputter` | 3 | Su1s, Ti2p, C1s, Ti2p, Cl2p, Ti2p (Ti 2p three times per cycle) | 224 (survey), 55 |

**Header.** Same `SOFH`…`EOFH` text as a `.spe`, with these keys added (read): `NoDPDataCyc`, `NoPreSputterCyc: 0`,
`ProfSputterDelay` (30.0 in 163, 0.0 in 164), `ProfXrayOffDuringSputter: no`, `ProfSourceBlankDuringSputter: no`,
`ProfZalarHighAccuracyInterval: 20`, `SampleRotation: off`, `DepthRecal: no`, `SputterMode`, `NoDepthReg: 1` and one `DepthCalDef`
line:

* 163: `DepthCalDef: 1 Layer1 1 0.0000 0.0000 Ar+ 6.00 1.50 4 '2kV2x2_1myA' 2.000 120 5.00 0 0 1666 1202 125 2.0 2.0 0.30 -0.25 0.00 4.50 Ar`
* 164: `DepthCalDef: 1 Continuous 1 0.0000 0.0000 Ar+ 45.60 0.00 3 'PREVIOUS' 2.000 120 5.00 0 0 1622 1332 116 2.0 2.0 0.36 -0.25 0.00 4.50 Ar`

In 163, `6.00 / 1.50 = 4` = `NoDPDataCyc` (inferred: total 6.00 min in 1.50 min steps). The ion named in `DepthCalDef` is `Ar+`
with the gun setting `'2kV2x2_1myA'`; the GCIB keys (`GCIBBeam: 5.000 kV`, `GCIBClusterSize: 2000 atom`) are present as in the
`.spe` files and `GCIBSputterRate: 0.0 A/min`. **Which gun sputtered is not stated unambiguously in the file** (Q11).

**Binary block.** Same layout as a `.spe` (1.2), every byte accounted for in both files (last data byte = file size), with:

* descriptor int [6] = **number of cycles** (4 in 163, 3 in 164; 1 in every `.spe`), tag text `pnt` / `cyc` instead of `pnt` / `sar`;
  byte count = n points × cycles × 4. A region's data are **cycle after cycle** (cycle 0 all points, then cycle 1 …): verified
  by the peak maxima, which fall at the same energies in every cycle chunk (e.g. S 2p in 163 at 161.4–161.6 eV, uncorrected).
* the block header announces **8 descriptors for 6 regions**: descriptors 7 and 8 are **tables** with tag text `cyc` / `reg`,
  int [4] = 8 resp. 2, int [5] = cycles, int [6] = regions, cycles × regions float32 values, stored **region after region**
  (verified below):
  * descriptor 7, unit **`s`**. 163: every region reads `90 180 270 360` (inferred: cumulative sputter time per cycle, consistent
    with `1.50` min steps). 164 (`NoSputter`): values increase through the region order and the cycles (`119 1046 1974` for the
    survey … `933 1860 2787` for the last Ti 2p), i.e. it looks like the elapsed time at which each region was acquired: **meaning
    not verified**.
  * descriptor 8, unit **`c/s * eV`**: an area per region and cycle computed by MultiPak (background and window unknown). Its
    trend per region follows the trend of a simple area computed here (straight-line background) for every region, which is what
    confirms the region-after-region order (e.g. C 1s in 163: MultiPak `8463 8001 7549 6541`, here `22072 22000 20004 16788`; the
    absolute values differ, the background method being unknown). **Not used** for any result; kept as metadata.
* Whether cycle 0 of 163 was acquired **before** the first sputter step (surface) or after it is not stated: the time table gives
  90 s for cycle 0 (Q12).

### 1.6 Physics and internal-consistency checks (round 2, computed in this session)

Computed with throwaway scripts (two GL(30) peaks on a Shirley background, splitting free, j = 1/2 : 3/2 area 1 : 2; and,
model-free, the distance between the Savitzky–Golay-smoothed maxima in the 3/2 and 1/2 windows). "Pass" = consistent with the
expected value given by the user.

| check | result | verdict |
|---|---|---|
| Byte accounting | last data byte = file size in all 8 files; counts and offsets agree with the region table | pass |
| Energy axis vs region table | start + step·(n−1) = end for every region of all 8 files | pass |
| S 2p splitting ≈ 1.18 eV | 155: 1.174 eV; 163 cycles 0–2: 1.174 / 1.181 / 1.187 eV; 163 cycle 3: 1.277 eV | pass where one species dominates |
| | 149: 1.304; 151: 1.640; 162: 1.610 eV | not a single doublet (several sulfur species): needs the 14c fit model, not a reader issue |
| V 2p splitting 7.3–7.6 eV (joint region) | maxima: 155 7.2, 162 7.6, 163 cycle 1 7.5 eV | pass (155 at the low edge) |
| | 163 cycles 0 / 2 / 3: 6.7 / 5.2 / 3.3 eV | V 2p too weak in those cycles to measure this way |
| Ti 2p splitting 5.7–6.1 eV | 149: fit 5.953 eV (separate FWHM 1.90 / 2.71 eV), maxima 6.0 eV; 151: maxima 6.2 eV | pass for 149; 151 slightly above |
| | 164 (nine Ti 2p spectra): maxima 4.7–6.3 eV, fits at their bounds | not measurable with a single doublet (low signal / several species) |
| C 1s after calibration | C 1s max → 284.8 eV needs shifts of +0.7 (149) … +3.1 eV (172, 164) | differential charging differs per sample: per-acquisition shift needed |
| Positions after C 1s calibration (149) | Li 1s 61.2, P 2p 132.4, S 2p 162.2, Cl 2p 198.9, Ti 2p 456.8, O 1s 532.0 eV (smoothed maxima) | for the user to judge |
| Trend across sputter cycles (163) | C 1s area falls monotonically over the 4 cycles (MultiPak table −23 % from cycle 0 to 3; own estimate −24 %); S 2p, Cl 2p, P 2p and O 1s maxima stay within 0.1–0.3 eV on the uncorrected axis while the C 1s maximum moves from 285.6 eV (cycle 0) to 284.5 eV (cycles 1–3) | pass (C 1s drops); the C 1s shift after cycle 0 is why an internal reference (S 2p) is needed after sputtering |
| No-sputter series (164) | positions stable (Ti 2p 455.0–455.5, C 1s 281.7 eV uncorrected in every cycle); areas rise slightly (own estimate C 1s +5 %) | consistent with "no sputtering" (no drop expected) |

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
* State and potential (decided, section 0 item 3): `prist` / `Dch` / `Ch` (and the words the XRD parser already knows) give the
  state; a `[-]<digits>V` token gives the potential with the implicit decimal after the first digit. Both amber until confirmed;
  the potential field of the import row is editable and has a **± button** that flips the sign; a discharged sample whose
  potential is positive and below **0.2 V** (proposal, `CHECK_SIGN_BELOW_V`) shows the amber hint "check sign". `035V` (0.35 V,
  discharged) gets no hint; `013V` (0.13 V, discharged) does.
* Attach (decided, section 0 item 4): a sample entry under its batch by default; the import row offers the experiments of the
  project as an optional link (no automatic match: the names carry no cell id).

### 3.5 Raw bytes

The `.spe` / `.pro` files are 15–50 kB: the original bytes are stored **in the acquisition row** (`xps_acquisitions.file_blob`) so a
reader fix can re-read them. They are not put in `raw_files`: the orphan clean-up of the catalog deletes every `raw_files` row
that no dataset references, so XPS bytes stored there would be lost when an experiment is deleted.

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
**Decided (round 2): A**, no new dependency.

## 8. Quantification (`core/xps/quant.py`)

* Atomic % = (A_i / RSF_i) / Σ_j (A_j / RSF_j), with A the background-subtracted area of a region (or the sum of a doublet's
  two components; or a single component for **component %** within an element).
* **Priority (decided): component % within one region** (chemical states of one element: e.g. the S 2p species, the V oxidation
  states), which needs no RSF: fraction = component area / sum of the component areas of that region (doublet = both partners).
* **RSF table** (decided): no RSF is in the files (1.3) and no table is available. A project table `xps_rsf` (element, line, RSF,
  source, note), **empty by default** and editable; atomic % across elements is **disabled until RSFs are entered** for every
  element involved, and the source of each RSF is shown next to the result. No built-in values (the optional theoretical set is
  left out, section 0 item 7).
* Only regions measured at **the same pass energy** are quantified together; mixing pass energies is refused with a message
  (survey 224 eV vs narrow 27 eV in these files; file 120 has C 1s at 55 eV).
* Whether the RSFs expect transmission-corrected data, and whether the stored c/s already are, is unknown (1.3): the
  quantification banner says "relative atomic %, RSF source: …" and is a WARNING until Q5 is answered.
* Uncertainty: the area 1σ from the fit is propagated to atomic % (shown as ± in tables, error bars in plots).
* Element totals for overlapping regions (the joint V 2p + O 1s region) come from the components assigned to each element.

## 9. Depth profiles (`core/xps/profile.py`)

* **Model (format-independent):** a profile is an `XpsSeries` of acquisitions of one spot, each with `cycle_index` and
  cumulative `sputter_time_s`; the GCIB settings are stored once.
* **Readers:** `.pro` (native) is decoded (1.5); the core reader of 14a already returns all cycles and the two tables, but the
  import accepts only `SPECTRUM` files until step 14e (a `DEPTHPRO` file is listed in the import dialog with "depth profiles come
  in step 14e"). The sputter time of a cycle is taken from descriptor 7 **only when `SputterMode` is not `NoSputter`**, labelled
  "sputter time (as stored)"; for `NoSputter` series the axis is the cycle index. A **set of `.spe` files** of one spot ordered by
  the user (each with a typed sputter time) stays possible.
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
* **Align spectra** (user's request of 2026-11-16; details in 17.5): in a Region overlay, choose a region and a common peak or
  point; every spectrum is shifted so that peak lands on one energy. The shift of each spectrum is shown, can be undone, and is
  kept apart from the calibration.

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

**Step 14a creates only `xps_acquisitions`, `xps_regions` and `xps_points`** (with `cycle_index` in the regions / points keys, so a
profile fits without a change). The fit, RSF, line-default and series tables below are added by the steps that use them, each with
its own migration (next free version then): an empty table nobody writes is not created ahead of time.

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
* `xps_acquisitions.file_blob`: the original file bytes (3.5; not `raw_files`).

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

**Round 2 status:** Q1 answered (two `.pro` files, no exports: 1.5, 1.6), Q2 (scipy), Q3 (names), Q4 (attach) and Q5 (RSFs)
answered in section 0; Q8 cannot be done (no exports): replaced by the checks of 1.6. Still open: Q6, Q7, Q9, Q10 and these new ones:

11. **Which gun sputtered profile 163?** `DepthCalDef` names `Ar+` with the setting `'2kV2x2_1myA'` (reads like the monatomic Ar⁺
    gun, 2 kV, 2 × 2 mm, 1 µA), while you said GCIB; the GCIB keys are in every header whatever was used. The profile view will
    show the setting text as stored.
12. **Cycle 0 of 163:** surface (before any sputtering) or after the first 1.5 min? The stored time table says 90 s for cycle 0.
13. **What is the final `_1` of the `.pro` names** (`B21_05V_Dch_02_1`)? Ignored for now.
14. **"Check sign" threshold:** a discharged sample with 0 < E < 0.2 V gets the hint (proposal). Is 0.2 V right?

**Answers (user, 2026-11-15, round 3):**

* **(11)** Confirmed: the depth profiles were sputtered with **monatomic Ar⁺** (as the header says), **not GCIB**, and not every
  sample has a profile (many are surface-only). The ion source is shown **exactly as the header gives it** (the `DepthCalDef` ion
  and setting text, e.g. `Ar+ '2kV2x2_1myA'`). Profile plots carry the visible note: *"Monatomic Ar+ sputtering: metal reduction
  and preferential S loss can be beam-induced; compare with an unsputtered sample of the same state."* Compare marks each entry
  **surface-only** or **sputtered**. (Design text that assumed GCIB, sections 0 / 1.5 / 9, is superseded by this answer.)
* **(12)** Unknown whether cycle 0 is the unsputtered surface: the x axis is labelled **"Sputter cycle"**; the decoded times are
  shown marked **"unverified"**.
* **(13)** The `_1` suffix of `.pro` names is ignored.
* **(14)** 0.2 V is fine for the "check sign" hint; the threshold is **editable** (a project setting).

---

Round-1 questions, as asked:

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

---

## 16. Step 14a as built (2026-11-15)

Scope as asked: the `.spe` reader (region table, binary data, energy axis), import as an XPS technique, file-name parsing per
section 0 item 3, region plots in the Experiment view with a selectable calibration reference, a golden test on the user's files.
Fitting, backgrounds, quantification, depth profiles, Compare and Dashboard are **not** in 14a.

**Code.**

| module | content |
|---|---|
| `core/xps/formats_phi.py` | `.spe` / `.pro` reader with every check of 1.2 / 1.5 (region numbering, points, cycles, `f4`, `c/s`, byte counts, offsets, axis end, last byte = file size); `.pro` cycles and the two tables are decoded too |
| `core/xps/model.py`, `detect.py`, `lines.py` | parsed data classes, detection by content (`SOFH` + `Technique: XPS`), region labels (`S2p` → `S 2p`, `Su1s` → `Survey`, repeats numbered) |
| `core/xps/filename.py` | XPS name tokens: batch, potential with the implicit decimal, `prist` / `Dch` / `Ch`, composition (same free-text rule as other files); read from the header's `DefectPosName`, else the file name; `check_sign_hint` |
| `core/xps/calibration.py` | `Calibration` (none / C 1s / internal / manual, JSON), `measure_peak` (smoothed maximum + parabolic refinement, optional window), `compute_shift`, `apply_shift` |
| `storage/schema.py`, `storage/xps.py` | schema **v17**: `xps_acquisitions` (with `file_blob`), `xps_regions`, `xps_points`; migration v16 → v17 (tables only, automatic backup); `XpsStore` (add / get / list / regions / region data / update / confirm tokens / calibration / delete) |
| `storage/catalog.py`, `core/techniques.py` | XPS batches and compositions join the autocompletes; deleting an experiment unlinks its XPS acquisitions (they stay as sample entries); technique tag and filter `XPS` |
| `ui/xps_import_section.py`, `ui/import_dialog.py`, `ui/dialogs.py` | an "XPS acquisitions" card in the one Import dialog; `.spe` / `.pro` in the file pickers and the folder scan (the type is still decided by content) |
| `ui/xps_section.py`, `ui/xps_plots.py`, `ui/experiment_view.py` | the XPS card: acquisition and region selectors, Calibrated / As measured axis, calibration controls, calibration line, state / potential / ± / Confirm, the plot (binding energy high → low) |
| `ui/catalog_sidebar.py`, `ui/app.py` | XPS sample entries in the Library (tag `XPS`, amber "from name, unconfirmed"), click opens the card; after an XPS-only import the first acquisition opens; the open sample entry is saved in the session |

**Behaviour.**

* Import: each PHI spectrum becomes a sample entry under its batch (link to an experiment optional in the dialog). Batch, state,
  potential and composition read from the name are amber until **Confirm values** or an edit; the **±** button flips the potential's
  sign; a discharged sample with 0 < E < 0.2 V shows **check sign** (also in the toast after the import). Files already in the project
  (same SHA-256) are skipped unless ticked. Depth profiles are listed with "imported from step 14e on" and not stored. Unreadable files
  are listed with the reader's message.
* XPS card: shows C 1s first when there is one. Calibration choices are stored with the acquisition at once; C 1s defaults to
  284.8 eV; an internal peak needs a region and a typed value (none assumed); the line under the plot states the measured position,
  the method ("smoothed maximum"), the target and ΔE, or why no shift could be computed (amber). The shift applies to every region of
  the acquisition. A dotted line marks the measured reference peak when the reference region is shown.
* The card sits half width in an experiment's grid (when acquisitions are linked) or full width for a sample entry, like the XRD card.

**Defaults chosen in 14a (to approve).**

| topic | default | why |
|---|---|---|
| Check-sign threshold | 0 < E < 0.2 V for a discharged sample | catches `013V`, not `035V` (Q14) |
| Peak position for calibration | maximum of a 7-point, order-2 Savitzky–Golay smoothing, parabolic refinement; no window unless given | fitting comes in 14c; the method is named in the UI |
| First region shown | C 1s, else the first narrow region | the calibration reference is checked first |
| Name of an acquisition | the stage-position name (`B25_035V_Dch_01`), editable at import | what the user typed at the instrument |
| Original bytes | in `xps_acquisitions.file_blob` | section 3.5 |
| XPS-only experiments' summary card | not adapted (an experiment normally has cycling data; XPS sample entries have their own header) | out of 14a scope |

**Tests.** `tests/test_xps_core.py` (synthetic byte-level files from `tests/xps_fixtures.py`: round trip, 13 corrupted-file
checks, detection, names, labels, calibration), `tests/test_xps_storage.py` (schema, migration with backup, store, catalog hooks,
Compact), `tests/test_xps_ui.py` (figure, Library, card, calibration, ±, check sign, session, import dialog, ingest),
`tests/test_xps_golden_local.py` (section 1.6 checks on the user's 8 files + an intensity checksum snapshot in the git-ignored
`tests/_golden_local/xps_checksums.json`; skipped without the files). Four older tests that pinned schema v16 now expect v17.

**Not in 14a / still open.** Delete an acquisition from the UI (the store has `delete_acquisition`; the typed-"yes" delete flow of
Phase 10 F is not wired for XPS yet); link / unlink an experiment after import; the "Re-read file names" action for XPS; Compare and
Dashboard (14f); background, fitting, component % (14b–14d); depth profiles (14e).

**Round 3 additions (answers 11–14).** `core/xps/profile.py`: the ion source exactly as the header gives it (`Ar+ '2kV2x2_1myA'`,
from `DepthCalDef`), `sample_kind` (**sputtered** = a depth profile whose `SputterMode` is not `NoSputter`, else **surface-only**),
`cycle_times` (only when every region has the same time per cycle and the series was sputtered) and `cycle_tick_labels`
(`0 · 90 s (unverified)`), `MONATOMIC_AR_NOTE`. `ui/xps_plots.build_profile_region_figure` draws a profile region with a
"Sputter cycle …" legend, the source in the title and the note in the figure; it is **not shown anywhere yet**: profile plots arrive
with step 14e and use it then. Shown now: the import dialog's profile rows (kind, `SputterMode`, the source as written, the cycles
with unverified times, the note), the surface-only / sputtered label in the XPS card, the sample header and the Library row
(Compare uses the same `sample_kind` in step 14f; there is no XPS Compare yet). The "check sign" threshold is a project setting
(`app_meta['xps_check_sign_below_V']`, default 0.2 V, 0 < value ≤ 5 V), editable in the import dialog and in the XPS card. The `_1`
suffix of `.pro` names is ignored (the tokens come from the position name; a test covers the file-name fallback too).

**Bug report of 2026-11-15 (user: "only C 1s and the survey are offered").** Checked on the user's files, imported through the import
section: every region of every `.spe` is stored and offered (`tests/test_xps_golden_local.py`). Files **120** and **172** really
contain only Survey + C 1s (`NoSpectralReg: 2`), and file 120 has the **same position name as file 151** (`B25_035V_Dch_01`, 8
regions), so the Library showed two identical entries. A browser test that switches from a 2-region entry to a 3-region one shows
both lists updating (`tests/test_visual_xps.py`). Changes: the region selector lists every region with the survey first; the
calibration dropdown lists every region (the survey included); the card names its file, its id and its regions
(`File Ronal_01_120_….spe (XPS-0001) · 2 regions: Survey, C 1s`); Library rows that share a name show their XPS id, and the tooltip
names the file. The two `.pro` files are not imported in 14a (step 14e), so their regions are not offered yet.

**Calibration presets (user's request of 2026-11-15).** `core/xps/presets.py`: a preset is a name (`Cl 2p3/2 (LPSCl)`), an element line
(normalised: `Cl2p` → `Cl 2p`), a reference binding energy and a source / citation, **all required and all typed by the user**; the
app ships none. Presets are a project setting (`app_meta['xps_calibration_presets']`, JSON; no schema change), edited in the XPS card
under "Calibration presets (project)" (deleting one needs the word `yes` typed). The reference "Saved preset" picks a preset and
points the reference region at the first region of its line (changeable, e.g. `Ti 2p (2)`). The calibration stores a **snapshot** of
the preset (name, line, value, source), so editing or deleting a preset never changes a calibration already made. Every calibrated
plot carries a note in the figure, e.g. `Calibration: preset “Cl 2p3/2 (LPSCl)” (Cl 2p = … eV; source: …)`, so exported figures keep
it. `calibration.mixed_references_warning` returns the warning for samples calibrated against different references (same preset
line and value, or the same C 1s value, count as one reference); it is tested but **not shown yet**, since the XPS Compare view comes
with step 14f.

## 17. Review of 2026-11-16

### 17.1 One sample entry per sample (schema v18)

The user's project showed 32 XPS entries for batch B21, most with only C 1s (some O 1s): the PHI writes each acquisition of a stage
position to its own file, and 14a made one entry per file. Now the files of one sample are **one entry**.

* **Rule.** Files belong to one sample when their batch and name (the stage-position name, `B21_-013V_Dch_01`) match, case and spacing
  ignored (`core/xps/samples.group_key`). On import a file whose batch and name match an existing entry joins it; the import dialog row
  says so ("Joins the sample entry … (XPS-0001, 1 file so far)" / "Same sample as <file>: imported as one entry"), and the import
  report lists each file that joined.
* **Storage.** `xps_acquisitions.sample_id` (schema **v18**). The entry is the row of its first file (`sample_id = acq_id`); it carries
  the sample's name, batch, state, potential, experiment link, calibration and region choices. The other files point at it and keep
  their own rows, regions and points unchanged. The Library, the experiment links and the technique filter count entries only.
  Deleting an entry deletes every file of it; `XpsStore.detach_file` makes a wrongly grouped file an entry of its own (no UI yet).
* **Regions.** The entry's regions are the union of its files: the survey first, then each line where it first appears, its copies
  together. Each region keeps its **source file** (the instrument number `120`, read from the file name after the header's
  `FileDesc: Ronal_01`; the XPS id when the name does not follow that pattern) and its **pass energy**. A region is named by its key
  `XPS-0003:2` (file id : index in that file).
* **A line in more than one file (or twice in one).** Every copy is kept and offered (`C 1s · file 120 · PE 55 eV`,
  `C 1s · file 151 · PE 27 eV`). Which copy is used for C 1s calibration (and later for fitting) is a choice stored with the entry
  (`meta.sample.region_choice`); the default is the first copy in file order, never a guess from the pass energy.
* **Calibration.** One shift per sample, applied to every region of every file of it (the files of one position were measured in one
  session). An internal / preset peak can sit in any file of the sample. Calibrations stored by region index (14a) still work: the
  index is read as a region of the entry's own file.
* **Migration v17 → v18.** Existing files are grouped by the same rule; the entry is the lowest id of its group. The entry keeps its own
  calibration; an entry without one adopts the calibration of its only calibrated file. Nothing else changes; the backup is written as
  for every migration.

**Re-import of the user's files (`tests/test_xps_golden_local.py`, computed in this session).** The six `.spe` files in `tests/data/xps/`
make five entries; the two `.pro` files are still not imported (step 14e):

| Entry (batch · name) | Files | Regions (union) |
|---|---|---|
| B25 · B25_035V_Dch_01 | 120, 151 | Survey ×2, Li 1s, P 2p, S 2p, Cl 2p, C 1s ×2 (120: PE 55 eV, 151: PE 27 eV), Ti 2p, O 1s |
| B25 · B25_prist_01 | 149 | Survey, Li 1s, P 2p, S 2p, Cl 2p, C 1s, Ti 2p, O 1s |
| B21 · B21_prist_01 | 155 | Survey, Li 1s, P 2p, S 2p, Cl 2p, C 1s, O 1s |
| B21 · B21_21V_Ch_01 | 162 | Survey, Li 1s, P 2p, S 2p, Cl 2p, C 1s, O 1s |
| B21 · B21_-013V_Dch_03 | 172 | Survey, C 1s |

The 32 B21 entries of the user's own project are not in this repository; opening that project migrates it to v18 and groups its files
by the same rule (the migration is tested on a synthetic v17 project, `tests/test_xps_samples.py`).

### 17.2 Region chips on the Library rows

Each XPS row of the Library shows the entry's regions over every file of the sample as small outline chips on one wrapping line, in the
user's order: `Survey · C · O · S · P · Cl · V · Ti · Li`, then any other element alphabetically; each element once
(`core/xps/samples.region_chips`). The chips are read for all rows in two queries (`XpsStore.entry_summaries`). The row's tooltip names
the entry, its id and its files ("B25_035V_Dch_01 (XPS-0001) · 2 files: Ronal_01_120_….spe, Ronal_01_151_….spe").

### 17.3 Calibration fields

* The region that holds the calibration peak is chosen among the **narrow regions only** (every file of the sample); the survey is never
  offered (its 0.8 eV step and 224 eV pass energy, read from the files, do not locate a peak well enough).
* The reference value is a text box: empty shows the placeholder "BE of the peak, eV"; it never shows `NaN` (a number box did for an
  empty value). `284,8` and `284.8 eV` are read as 284.8; a box without a finite number counts as empty and the status line asks for
  a value. The preset editor's value box works the same way and refuses text that is not a number.

### 17.4 XPS card redesign

Built after `docs/ui_style.md` (new section "The XPS card"). From top to bottom:

* **Header:** the title and **✎ Edit info** (an outline button). Below them, read-only chips: kind (Surface-only / sputtered), batch,
  composition, state, potential (`−0.13 V`, a real minus), "check sign", date, then the id with the file count (`XPS-0001 · 2 files`).
  A value read from the name and not confirmed is an amber chip. The page header of a sample entry keeps only the name and "XPS sample
  entry (no electrochemistry)"; it no longer repeats the values.
* **Region chips:** one pill per line (`Survey · C 1s · Li 1s · P 2p · S 2p · Cl 2p · O 1s …`), the survey first, single choice. The
  active pill is filled navy. When the line is in more than one file, a muted line follows: "C 1s is in 2 files: use
  [file 151 · PE 27 eV ▾]". The choice is stored with the sample (17.1).
* **Guided steps:** `① Calibrate → ② Background → ③ Fit → ④ Quantify` as text tabs joined by arrows, with one help sentence for the
  active step (what it does and why). Steps 2–4 say "Coming in step 14b / 14c / 14d" until they are built.
* **Calibrate:** one chip, `Calibration: C 1s → 284.8 eV ✎`, amber when the shift cannot be computed. Next to it is the
  `[Calibrated | As measured]` toggle. The chip opens a small popover: a floating card under the chip, out of the page flow, so the plot
  does not move (checked by bounding boxes). The popover holds the method, the preset, the peak region (narrow regions only), the value,
  a line that says where the value comes from, "Manage presets…" (the project presets editor) and Done.
* **Plot** (340 px), then the muted status line: what was measured and the shift, "applies to every region of the sample (2 files)".
* **Edit info drawer** (`ui/drawer.Drawer`, modal, 420 px, mounted by the app and linked to the other drawers):
  * Sample: name, batch, composition.
  * Electrochemical state: state, potential (a text box with a placeholder, no NaN), the ± button, the amber notes ("from name,
    unconfirmed", "check sign") and ✓ Confirm values.
  * Project setting: the check-sign threshold.
  * Files of this sample: the regions line and the list of files.
* **Height:** the card is as tall as its content. The fixed 600 px minimum, the clipped bottom and the grey "Calibration presets" box
  under the controls are gone; the presets editor lives in the popover.

**Screenshots at 1280 px (`test-artifacts/`, read in this session).**

* **Before** (`xps_card_before_1280_card.png`, 14a):
  * The card is a fixed 600 px box.
  * A Region dropdown and the Calibrated / As measured toggle sit above a "File … · 3 regions" line.
  * Under the plot sit the Calibration dropdown, the status line and a State / Potential / ± / Confirm values / "check sign below" row.
  * The bottom row is cut off by the card edge.
* **After** (`xps_card_after_1280.png`, 884 × 642 px card):
  * The title with "✎ Edit info" at the right.
  * The chips "Surface-only · B25 · V2S3 · Pristine · 2026-11-09 · XPS-0001 · 2 files".
  * The pills "Survey · C 1s · S 2p" with C 1s filled navy.
  * "C 1s is in 2 files: use [file XPS-0001 · PE 27 eV ▾]".
  * The step bar with "① Calibrate" underlined, and its help sentence.
  * The chip "Calibration: none (as measured) ✎" beside the toggle.
  * The plot, then the green status line, with no empty space below it.
* **Popover** (`xps_card_after_1280_popover.png`):
  * A white card with a shadow over the plot's upper left corner.
  * "Energy calibration", Method "C 1s (adventitious carbon)", Reference "284.8", the adventitious-carbon note, "Manage presets…" and "Done".
  * The chip reads "Calibration: C 1s → 284.8 eV ✎", and the plot shows the dashed marker at 285.
* **Drawer** (`xps_card_after_1280_drawer.png`):
  * "Edit XPS sample info" over a dimmed page, with the sections Sample, Electrochemical state, Project setting and Files of this sample.
  * State and potential are amber, with the notes and "✓ Confirm values read from the name".
  * In the card behind, the chips show "Discharged", "0.13 V" and "check sign" in amber.

### 17.5 Compare: "Align spectra" (design for step 14f; nothing built)

User's request: "choose a region and a common peak or point; each spectrum is shifted so that peak coincides (shift shown per
spectrum, reversible), separate from calibration".

* **What it is for.** To compare line shapes (broadening, a shoulder, a new component) when the samples' calibrations leave small
  offsets. It is a display choice of one comparison, not a correction of the energy scale.
* **Where.** XPS Compare, Region overlay (and Stacked): an "Align" control beside the normalisation.
  * Off (default).
  * "On a peak": a search window in eV, typed or dragged on the plot. Each spectrum's maximum in that window is found with the same
    smoothed-maximum method as the calibration (`calibration.measure_peak`, parabola-refined).
  * "On a point": a typed energy. Each spectrum's crossing of a chosen intensity level near that energy (e.g. the half-height of a
    leading edge) is used.
* **Target.** One of three:
  * the first sample's peak (default);
  * a chosen sample's peak;
  * a typed energy.
* **Shift.** ΔE_align(sample) = target − measured position, applied on top of that sample's calibration. Each legend entry and the
  table under the plot show it (`B21_prist_01 · align +0.12 eV`), with what was measured and how.
* **A sample with no peak in the window** is left unshifted and marked "no peak in window". It is never moved by a guess.
* **Reversible.** Switching Align off restores the calibrated spectra. The alignment is stored only in the comparison's PlotSpec
  (`align = {region line, mode, window or point, target}`), so dashboards and exported figures reproduce it. The sample's stored
  calibration, its fits and its quantification never use it.
* **Honesty.** An aligned plot says so on the figure ("Aligned on S 2p 160.0–163.0 eV: shifts per spectrum in the legend"). Binding
  energies read off an aligned plot are relative positions only. The mixed-reference warning (`mixed_references_warning`) still shows,
  since alignment does not make the references the same.
* **Tests (with 14f).** Synthetic spectra with known offsets, aligned to zero residual offset. A spectrum without a peak in the window
  stays unshifted and is marked. Switching Align off gives back the calibrated traces. The PlotSpec round trip.

### 17.6 Step 14b as built: backgrounds

**Core (`core/xps/background.py`, pure).** `BackgroundSpec` holds:
* the method: Shirley (default), Tougaard, Linear or None;
* the range `lo_eV` / `hi_eV` on the **as-measured** axis, so a later calibration moves it with the peaks (`None` = the window edge);
* an optional `split_eV`;
* the endpoint averaging `avg_eV` (0.3 eV, design section 6);
* the Tougaard `C` (1643 eV², design section 6).

`compute_background` returns the background on the input order, NaN outside the range, or `ok = False` with a message for the user.

* **Endpoints.** Each level is the mean intensity within 0.3 eV of the endpoint inside the range. That window is one-sided, so for the
  straight line each level sits at the window's **mean energy**. Placing it at the endpoint itself tilted a test line.
* **Shirley, solved directly.** On the user's files the textbook fixed-point iteration (B ← I_lo + step · A(E)/A_total) **diverged on
  12 of the 28 narrow regions**: the normalising area swings through zero and changes sign. The fixed point obeys
  B′(E) = c·(y − B) with B(lo) = I_lo. For a given c that is a linear trapezoid recurrence. c is the **first** root of
  B_c(high-BE end) = I_hi, searched from 0 in the sign of the step (a log grid from 1e-4 to 10^2.5 per eV, then Brent's method).
  * **Agreement.** Where the iteration converged, the two agree (largest difference 0.15 c/s; 2.4 c/s on 120 C 1s, whose step is
    2406 c/s). 149 O1s has a falling high-BE end; the first-root search in the sign of the step handles it.
  * **No fit.** Sometimes no root exists, or the only root hugs the data. The second case is a background that leaves less than
    `SHIRLEY_MIN_AREA_FRACTION` = 20 % of the area above the straight background (**proposal**). Either way the result says:
    "No Shirley step reaches the high-BE end … narrow the range (move its ends closer to the peaks) or use Linear or Tougaard".
* **Tougaard.** The universal cross-section B·T/(C + T²)², integrated over the measured grid from the low-BE end. B is fitted so the
  background meets the high-BE endpoint. It is refused when the high-BE end is not above the low-BE end.
* **Linear.** The straight line through the two endpoint levels.
* **Split / joint.** `split_eV` gives two backgrounds, each with its own endpoints. Without it, one background covers the range: the
  **joint** case. A wide O 1s window gets an explanatory note (`samples.joint_window_suggested`, which compares window widths only:
  the B21 O1s window is 33 eV against 20 eV for the others). The note: "Wide O 1s window (33 eV; the other narrow windows 20 eV): it may
  hold V 2p too. One joint background covers the whole window; type a split energy for two backgrounds." The default (one background
  over the whole window) is already the joint one.

**Storage.** One spec per region key in the entry's `meta.sample.backgrounds`; no schema change.
* `XpsStore.background_spec` returns the stored spec, or the default Shirley over the whole window.
* `set_background` validates the method, finite energies and a positive C.
* `background_result` computes the background on the stored points.

**Card.** Step **② Background** is built; its "coming" note is gone.
* `[Shirley | Tougaard | Linear | None]`, `[Data + background | Subtracted]`.
* **From / To / Split at (eV)**: text boxes on the axis shown (calibrated when the toggle says so; stored as measured), empty = the
  window edge / one background.
* The joint note, and a muted status line with the result or the reason it failed.

The plot draws the background as a dashed line ("Shirley background") from step ② on, or the data minus the background. Step ①
shows no background.

**On the user's six `.spe` files (`tests/test_xps_golden_local.py`, computed 2026-11-16), default Shirley over each full window.**
* **Fits (16 of 28):** 120 C 1s; 149 Li 1s, P 2p, S 2p, C 1s, Ti 2p, O 1s; 151 P 2p, C 1s; 155 P 2p, C 1s, O 1s; 162 P 2p, C 1s,
  O 1s; 172 C 1s.
* **No fit, with the message (12):**
  * 149 Cl 2p;
  * 151 Li 1s, S 2p, Cl 2p, Ti 2p, O 1s;
  * 155 Li 1s, S 2p, Cl 2p;
  * 162 Li 1s, S 2p, Cl 2p.

  In those windows the data keep rising past the peak to the window's high-BE end. For example, 155 S 2p falls to about 595 c/s after
  the peak, then rises steadily to 1157 c/s at 175 eV. A narrower range fits: 155 S 2p with To = 172, 170, 168 or 166 eV.
* **Linear** fits all 28.
* **Tougaard** fits all but 149 O1s, whose high-BE end is lower than its low-BE end.
* **Joint window:** both B21 O1s windows (155, 162; 507–540 eV) take one joint Shirley background.

**Open for review.**
* The 20 % degeneracy threshold.
* Whether the default range should stop short of the window's high-BE end, instead of the user narrowing it, when no Shirley fits.
* "Shirley + linear slope" (design section 6, later step) would cover the rising windows without narrowing.

**Screenshots at 1280 px (`test-artifacts/`, read in this session).**
* `xps_card_14b_1280.png`: "② Background" is underlined, with its help sentence and no "coming" note.
  * `[Shirley | Tougaard | Linear | None]` with Shirley active, beside `[Data + background | Subtracted]`.
  * The From / To / Split boxes are empty, showing their placeholders "window edge" / "one background".
  * The muted line reads "Shirley background · 276.00–296.00 eV.".
  * The synthetic C 1s peak has a dashed red-brown background along its flat base.
* `xps_card_14b_1280_subtracted.png`: Linear and Subtracted are active, and the line reads "Linear background · 276.00–296.00 eV.".
  The plot shows the peak minus its background, with the base at 0.

### 17.7 Review of 14b (2026-11-16): the user's answers, as built

* **Shirley may not lie above the data** (answer 1; the 20 % rule stays). The data minus the background, smoothed over 5 points, may
  not fall below −4 noise units anywhere in the range. A noise unit is σ·√(1/5 + 1/n), with n the points averaged at each end, so
  the noise of the end levels is counted too. σ is the robust scatter of the region's second differences, never below 0.1 % of
  the mean intensity. A Shirley that fails says "The Shirley background lies above the data at … eV (k× the noise): narrow the
  range … or use Linear or Tougaard". Linear and Tougaard are still drawn, with "Warning: the background lies above the data at …".
  The factor 4 is a **proposal**: on a synthetic Shirley step with √counts noise, 2 of 1000 noise draws are rejected over the full
  window and 0 of 300 over the automatic range (computed in this session).
* **Automatic range** (answer 2). Empty From / To place each end at the lowest point of the 5-point smoothed data between the main
  peak and the window edge on that side. The main peak is the highest point above the straight line between the window edges, so a
  flank rising to an edge is not taken for it. For a doublet line the high-BE search starts beyond the partner (main peak + largest
  splitting of the line's doublet default, `core/xps/doublets.py`). Without this, 149 Ti 2p ended at 459.6 eV, in the valley between
  2p3/2 and 2p1/2; it now ends at 468.7 eV. Each end level is the mean of the **n nearest measured points** (`avg_points`, default 5,
  editable as "Average (points)"; it replaces the ±0.3 eV window). The placeholders of the empty boxes show the values used
  ("auto · 155.00"). The status line says "auto range", "typed range" or "auto / typed range". The message only appears when even
  the automatic range fails.
* **On the user's files** (`test_xps_golden_local.py`, computed in this session):
  * Shirley on the automatic range fits **all 28** narrow regions and nowhere lies above the data.
  * Over the full windows Shirley now fits **9 of 28**: 149 Li 1s, P 2p, C 1s, Ti 2p, O 1s; 151 P 2p; 155 C 1s; 162 C 1s; 172 C 1s.
    Seven that fitted before are now refused because the background passes above the data: 120 C 1s, 149 S 2p, 151 C 1s, 155 P 2p
    and O 1s, 162 P 2p and O 1s.
  * On the automatic range, Tougaard fails on 151 Li 1s and 155 Li 1s; Linear fits all 28. Linear warns on 149 C 1s and Ti 2p, and
    Tougaard on none.
  * The B21 O1s windows still take one joint background: 507.0–535.1 eV (155) and 508.5–533.9 eV (162).
* A spec stored by the first 14b build keeps its method and range; its `avg_eV` is ignored and the default 5 points are used.
* **Detach file** (answer 3). Edit info → "Files of this sample" has a file selector, "Detach file…", and a confirmation that says
  what happens: the file leaves with its regions and becomes an uncalibrated sample entry of its own. To group it again, delete
  that entry and import the file again. The old entry forgets that file's region choices and backgrounds (and later fits). An
  internal-peak or preset calibration whose region was in that file loses its region, and the card asks for one again (amber); a C 1s
  calibration simply uses the first C 1s left. The row is hidden when the sample has one file.

### 17.8 Step 14c as built: peak fitting

**Core (pure).**
* `core/xps/lineshapes.py`: GL(m) in the CasaXPS product form (height 1; F is exactly the FWHM at m = 0 and 100, close to it between,
  as in CasaXPS). Its area per unit height and width is integrated numerically and cached. Pseudo-Voigt (η = m/100) is the XRD
  function. A component is `area × shape / shape area`, so the area itself is the fitted parameter.
* `core/xps/doublets.py`: the doublet defaults of design 7.2.
  * S 2p 1.18, P 2p 0.86 and Cl 2p 1.6 eV are fixed, with a shared FWHM.
  * V 2p is fitted in 7.3–7.6 eV (start 7.45) and Ti 2p in 5.7–6.1 eV (start 5.9). Both have a "separate" FWHM: the 2p1/2 may be up
    to 2× broader (the factor 2 is a **proposal**).
  * The area ratio is 0.5 (2 : 1) for every line.
  * The source of every row is "user brief (design 7.2)", and nothing was typed from memory. The middle values used as starts for
    V 2p and Ti 2p are the middles of your ranges.
  * **Editable project table.** It is stored in `app_meta` (`xps_line_defaults`), like the calibration presets, so it needs no
    schema change; the `xps_line_defaults` table of design section 11 is not created. Fits already made keep their own values.
* `core/xps/fit.py`, an own layer on `scipy.optimize.least_squares` (trf, bounds, `x_scale="jac"`; no new dependency):
  * **Component.** Centre, FWHM, % Lorentzian (fixed at 30 by default: GL(30)) and area. Each is free, fixed or **linked**: centre =
    another centre + offset; FWHM = another FWHM; area = another area × ratio. Links point at a component whose own value is not
    linked (no chains, and the message says so).
  * **Doublet.** The 2p1/2 sits at centre + splitting, with area × ratio and FWHM × `fwhm_ratio`. The splitting is fixed, or fitted
    inside its bounds; `fwhm_ratio` is 1, or fitted in [1, max] (the broader Ti 2p1/2).
  * **Bounds.** Centres stay inside the fit range, FWHM 0.2–6 eV (**proposal**), areas ≥ 0.
  * **Quality.** R²; the RMS residual next to the noise of the data (the robust second-difference σ of 14b); the Abbe criterion;
    the number of free values and points; 1σ from (JᵀJ)⁻¹·RSS/(n − p); correlations |ρ| > 0.95; values at a bound ("went to 0" for
    an area); components below 3σ of their own area marked "not significant". The fit is unweighted (counts per point unknown), so
    no χ² is shown.
  * **Detect peaks** (`detect_and_fit`) is a loop: one component at the largest unexplained maximum of the 5-point smoothed
    residual, then a fit. A new component is kept only if it is significant and lowers the RMS by ≥ 10 %. The loop stops at RMS ≤
    1.1 × noise, or after 4 components. A maximum counts above 5 σ and 2 % of the highest point. These values are **proposals**.
    The start FWHM is twice the low-BE half width (the high-BE side may hold the partner), clipped to 0.5–3 eV.
  * **Add component** (`suggest_components(force=True)`) places one component at the largest unexplained maximum, even below those
    thresholds.
* **The fitted data.** The data minus the background of step ② inside its range, on the **as-measured** axis. A calibration moves
  the components with the data. With background "None" the whole window is fitted on the raw data. A failed background means no
  fit: "No background to fit on: … (step ② Background)".

**Storage.** `meta.sample.fits[region key]` holds the model, the last result (values, 1σ, metrics, warnings), the model digest and
the background spec it was fitted on. A result whose model or background changed since is **stale**: drawn with a dashed envelope,
titled "not fitted since the last change", and the line says "press Fit". There is no schema change. `XpsStore`: `fit_model`,
`fit_record`, `set_fit_model`, `clear_fit`, `subtracted`, `run_fit`, `detect_fit`, `list_line_defaults` / `save_line_defaults`
(validated) / `reset_line_defaults`, `region_doublet`. Detaching a file drops the fits of its regions.

**Card, step ③ Fit (`ui/xps_fit_step.py`).**
* Buttons: **Detect peaks** (primary) · **+ Add component** · **Fit** · **Remove all** · **Doublet table…**, each with one help
  sentence under the row.
* The components table: Name, Centre, FWHM and % Lorentzian are edited with a double-click; Area and ± 1σ (both partners of a
  doublet), Doublet ("Δ 1.18 eV · 2:1 · FWHM ×1.27") and Status (fixed / linked / not significant) are read-only. Centres are typed
  on the axis shown and stored as measured.
* Details of the selected row, each with its help sentence: shape (GL / pseudo-Voigt), "Keep fixed" (centre, FWHM, % Lorentzian,
  area), "Centre follows" + offset, "FWHM equals", "Area follows" × ratio, Doublet (on / off from the table, with its splitting rule),
  Remove. Linking sets the offset or ratio from the current values; both stay editable.
* The quality line, then the warnings (amber), then the background the fit stands on.
* The plot (470 px in this step) shows the subtracted data as points, the components filled and light, the envelope dark, and the
  residuals in a strip under it on the same axis.
* The doublet table popover: an editable table (Line, Splitting, Min, Max, Area ratio, FWHM shared / separate, Max × (largest FWHM ratio),
  Source; the headers explain themselves in tooltips; empty cells stay empty, never NaN), with "+ Line", "Save", "Factory values"
  and "Close".

**On the user's files** (`test_xps_golden_local.py::test_fits_of_the_real_s2p_and_ti2p`, default Shirley on the automatic range,
then Detect peaks; computed in this session, positions as measured).

| region | components | largest component | R² | RMS / noise (c/s) | Abbe |
|---|---|---|---|---|---|
| 149 S 2p | 3 doublets | 161.254 eV | 0.9996 | 44.4 / 32.6 | 0.80 |
| 151 S 2p | 2 doublets | 158.527 eV | 0.9993 | 21.5 / 15.6 | 0.52 |
| 155 S 2p | 3 doublets | 160.012 eV | 0.9998 | 21.2 / 15.1 | 0.90 |
| 162 S 2p | 3 doublets | 159.611 eV | 0.9997 | 25.4 / 18.8 | 0.61 |
| 149 Ti 2p | 2 doublets: 456.104 and 456.560 eV; splittings 6.078 / 5.745 eV; 2p1/2 FWHM ×1.27 / ×1.82 | — | 0.9985 | 36.8 / 21.6 | 0.51 |
| 151 Ti 2p | 1 doublet at 452.860 eV, FWHM at its 6 eV bound | — | 0.358 | 34.6 / 19.4 | 0.33 |

* **One Ti 2p doublet on 149** (a single component started at the maximum): splitting **5.947 eV**, FWHM **1.94 / 2.79 eV**, R² 0.974,
  Abbe 0.06 (structure left). This agrees with the independent check of section 1.6 (5.953 eV, 1.90 / 2.71 eV, another background
  and range). Detect peaks prefers two overlapping doublets there: their areas correlate (ρ = −0.97) and the card says so.
  Whether 149 holds two Ti species is for you to judge.
* **151 Ti 2p** is weak: its smoothed maximum is 2270 c/s and the lowest smoothed point on its low-BE side 2085 c/s, against a noise of
  19 c/s. The detected doublet runs to its FWHM bound, and the warnings say so. It is not a usable fit without your input.

**Open for review.**
* The proposals: FWHM 0.2–6 eV; the 2p1/2 up to 2× broader; the Detect thresholds (5 σ, 2 %, 10 % gain, 1.1 × noise, 4
  components).
* Whether Detect peaks should stop at one doublet per expected species when the residual structure is weak (149 Ti 2p).
* Templates and linking across spectra (design 7.3) come with depth profiles (14e).

### 17.9 Review of 14c (2026-11-16): the user's answers, as built

| answer | built | commit |
|---|---|---|
| FWHM min 0.5 eV (editable; below the resolution at 27 eV PE is unphysical), max 6 eV | `FitLimits` (`core/xps/fit.py`), project setting `app_meta.xps_fit_limits`, "Smallest / Largest FWHM (eV)" under the fit with one help sentence. A fit records the limits it used; other limits make it outdated ("the FWHM limits changed") | 7bcdd0c |
| 2p1/2 up to 2× broader; over-the-data 4σ | kept as they were | — |
| Detect peaks: BIC instead of "RMS −10 %", report ΔBIC, max 4; show 1 vs 2 doublets for 149 Ti 2p and let the user choose | BIC = n ln(RSS/n) + k ln n (k = free values). A component is kept only when ΔBIC < 0. Every model tried is stored with its BIC / ΔBIC and listed under the fit ("Models tried by Detect peaks", radio list); picking one uses its fitted values. The quality line shows the BIC | 5fcb0b8 |
| Fit on calibrated data; outdated when the calibration changes; centres shift with it; warn when uncalibrated | The components stay stored as measured and every centre shown or reported is stored + the sample's shift: a fit is translation-invariant, so this is the fit on the calibrated axis, and a new calibration moves the centres with it. The fit records the shift; a different one makes it outdated ("the calibration changed: the centres moved by +2.800 eV with it") and drops the models tried. No calibration (or one that cannot be computed): an amber line in the quality block and a warning on Fit / Detect peaks | 18311e6 |
| Component names: a project list of chemical-state names the user types, assignable to each component / doublet; no BE from memory | `core/xps/states.py`; `app_meta.xps_state_names` (name + optional note); "Chemical states…" popover; a "State" column (list editor) and a "Chemical state" select in the details. A name is a label: it does not outdate the fit (the fit digest ignores it; 14c fits keep matching). A name given to components cannot be removed | 9e49817 |

**Detect peaks with BIC on the user's files** (default Shirley on the automatic range, positions as measured; computed in this session,
`test_xps_golden_local.py::test_fits_of_the_real_s2p_and_ti2p`). The kept models are the same as with the 10 % rule.

| region | kept | BIC of the models tried (ΔBIC) |
|---|---|---|
| 149 S 2p | 3 doublets | 926.4 · 859.7 (−66.7) · 630.9 (−228.8) · 4th: 621.3 (−9.6, comparison only) |
| 149 Ti 2p | 2 doublets | **1 doublet 1913.9 · 2 doublets 1408.4 (−505.5)** · 3rd: 1392.3 (−16.1, comparison only) |
| 151 S 2p | 2 doublets | 821.9 · 517.2 (−304.6) · 3rd: 497.6 (−19.6, comparison only) |
| 151 Ti 2p | 1 doublet | 1123.9 (no further component could be fitted) |
| 155 S 2p | 3 doublets | 983.7 · 936.3 (−47.3) · 621.2 (−315.2) · 4th: 619.1 (−2.1, comparison only) |
| 162 S 2p | 3 doublets | 856.8 · 763.7 (−93.2) · 530.8 (−232.8) · 4th: 498.7 (−32.2, comparison only) |

* Every search stopped because **no further peak stood out of the noise** (5σ and 2 % of the maximum), never on the BIC. The extra
  component placed for comparison lowers the BIC in 5 of 5 cases, yet in 149 / 155 / 162 S 2p it is "not significant" (area < 3σ)
  or makes values correlate. The fit is unweighted and the residuals are not independent (Abbe 0.5–0.9), which makes BIC favour extra
  components; the placement threshold is what stops the search. Hence the extra model is shown, never kept.
* **149 Ti 2p, 1 vs 2 doublets:** 1 doublet R² 0.9743, RMS 151 c/s (noise 22), Abbe 0.06; 2 doublets R² 0.9985, RMS 37 c/s, Abbe 0.51.
  BIC prefers 2 doublets by 505.5. Two symmetric GL doublets may also stand for ONE asymmetric line (a conductive compound has an
  asymmetric tail); the app cannot tell these apart: the choice is the user's (radio list).

### 17.10 Step 14d as built: quantification

* **`core/xps/quant.py`.** `state_shares(components, area_cov)`: components with the same chemical-state name are added; share = their
  total areas (both partners of a doublet) / all components of the region; an unnamed component is its own group under its component
  name. 1σ by the delta method with the **covariance of the total areas**, which the fit now returns (`FitResult.area_cov` = G · cov ·
  Gᵀ, G = ∂ total area / ∂ free value, links included). Without it (results stored before 14d), the per-component 1σ is used as if
  independent. `integrated_area`, `atomic_percent`, `SensitivityFactor` (line, RSF, source; validated: positive, source required).
* **Storage.** `app_meta.xps_sensitivity_factors` (empty by default; no value is assumed). `region_shares(entry, key)` (from the stored
  fit; an outdated fit still gives its shares, flagged). `quantify(entry)`: per line in use (survey left out): pass energy, area =
  data − background integrated over the background range (independent of the fit), RSF, atomic %, shares and fit status; per
  chemical state: share of its line and atomic % (= line atomic % × share, 1σ = line atomic % × share 1σ). Plain dicts, meant for
  14f as well. No schema change.
* **Atomic % rule (section 8 as decided):** only when **every** line in use that has an area has an RSF, and all were measured at
  **one pass energy**; otherwise none, and the card says why ("no sensitivity factor for C 1s", "different pass energies (27 / 55 eV)").
* **Step ④ Quantify** (`ui/xps_quant_step.py`): "Sensitivity factors…" (popover: Line, RSF, Source; the sample's lines are listed with
  an empty RSF; an empty RSF drops the row), three read-only tables, each with its help sentence: *Shares of this region* (Chemical
  state, Components, Area, Share %, ± 1σ), *Lines of this sample* (Line, File, PE, Area, RSF, Atomic %, Fit), *Chemical states of this
  sample* (Line, Chemical state, Share of line %, ± 1σ, Atomic %, ± 1σ). Amber notes: outdated fit, unnamed components, why there is no
  atomic %. The plot of step ④ is the fit of the region shown.
* The Fit table headers became "State" and "% Lor." (full meaning in the header tooltips) so the nine columns fit the card at 1280 px.

**On the user's files** (149 etc., default Shirley on the automatic range, Detect peaks; shares in % ± 1σ, computed in this session):

| region | integrated area / sum of fitted areas (c/s·eV) | shares (%) |
|---|---|---|
| 149 S 2p | 16401 / 16406 | 74.5 ± 1.3 (161.254 eV) · 14.5 ± 1.0 · 11.0 ± 0.4 |
| 149 Ti 2p | 12517 / 12402 | 46.5 ± 1.5 (456.104 eV) · 53.5 ± 1.5 (456.560 eV); areas correlated ρ ≈ −0.97 |
| 151 S 2p | 5118 / 5068 | 80.8 ± 0.4 · 19.2 ± 0.4 |
| 155 S 2p | 10531 / 10519 | 85.1 ± 0.4 · 7.9 ± 0.3 · 7.0 ± 0.2 |
| 162 S 2p | 9089 / 9092 | 77.8 ± 0.4 · 14.5 ± 0.2 · 7.7 ± 0.3 |

No atomic % is reported: no RSF has been entered.

**Open for review.**
* Atomic % needs an RSF for every line in use (section 8). Should a line be excludable (e.g. a weak Li 1s), giving "relative atomic %
  of S, Ti, P, Cl" instead?
* The RSFs are applied to the stored c/s as they are (I / RSF); whether the PHI RSFs expect transmission-corrected data is still Q5.
* The line atomic % has no 1σ (the integrated area's uncertainty is not estimated); the species atomic % carries the share's 1σ only.
* A new "Detect peaks" replaces the components and their names; names are not carried over by position.

### 17.11 Review of 14d (2026-11-16): the user's answers (A), as built

* **Include in atomic %**: an "Include" tick per line in step ④ (sample setting `quant_excluded`). Atomic % is normalised over the
  included lines, each of which needs an RSF; the card names the lines left out.
* **RSF convention (Q5)** stays open: the card says under every atomic % that the RSFs are applied to the stored c/s as they are and
  that the transmission convention is not confirmed.
* **No ±1σ on a line's atomic %** for now, said under the table.
* **Detect peaks again keeps the names**: when the region has components, the card asks first (amber box, Replace / Cancel). Each old
  component's chemical-state name, and its component name if the user typed one, moves to the nearest new component within
  **0.3 eV** (closest pairs first, one to one; `core/xps/fit.transfer_names`), in the kept model and in every model tried.

### 17.12 Review of 14d: weighted fits (B) and weak signals (C), as built

**B. Weights.** Counting noise grows with the intensity: σᵢ = s·√mᵢ, mᵢ = the measured intensity BEFORE the background is removed
(5-point mean, floored at 1 % of its maximum), s from the robust scatter of the second differences normalised by √(6 mᵢ), so the σᵢ
match the measured noise (`core/xps/fit.poisson_sigma`). Every fit of the card is weighted; χ² = Σ(rᵢ/σᵢ)², BIC = χ² + k ln n, the
quality line shows χ²/dof (≈ 1 = residuals at the noise level), the 1σ are scaled by χ²/dof. Fits stored before are outdated ("made
without the counting-noise weights"). The weighted problem has more local minima: searching with weighted fits gave 162 S 2p
χ²/dof 4.28 (two components 0.05 eV apart); so "Detect peaks" **searches unweighted** (which components, which start values) and
**refits each model weighted**; the weighted BIC decides. A plain Fit tries the weighted fit from the current values and from the
unweighted fit and keeps the lower BIC.

| region (Shirley auto range, as measured) | kept | χ²/dof | BIC of the models tried (ΔBIC) | main shares (%) |
|---|---|---|---|---|
| 149 S 2p | 3 doublets (same) | 1.33 | 6759.0 · 2055.5 · 131.3 · 4th 123.1 (−8.1, comparison only) | 75.7 ± 0.8 · 14.0 · 10.3 |
| 149 Ti 2p | 2 doublets (same) | 2.99 | **1 doublet 8012.3 · 2 doublets 585.1 (−7427.2)** · 3rd 512.5 (−72.6, comparison only) | 48.8 ± 1.6 · 51.2 ± 1.6 |
| 151 S 2p | 2 doublets (same) | 1.81 | 3698.4 · 160.3 · 3rd 125.2 (−35.1, comparison only) | 80.9 · 19.1 |
| 151 Ti 2p | 1 doublet (same, FWHM at 6 eV) | 3.26 | 513.7 · 2nd 268.3 (−245.4, comparison only) | — |
| 155 S 2p | 3 doublets (same) | 1.49 | 5973.8 · 2929.7 · 168.7 · 4th 167.5 (−1.2) | 85.3 · 8.0 · 6.7 |
| 162 S 2p | 3 doublets (same) | 1.60 | 8230.3 · 3739.5 · 146.4 · 4th 120.4 (−26.0) | 77.8 · 14.1 · 8.0 |

* The kept models do not change; the centres move by at most 0.04 eV, the S 2p shares by ≤ 1.2 points. 149 Ti 2p: 2 doublets are
  preferred by ΔBIC −7427 weighted; χ²/dof 2.99 with 2 doublets says structure is still left (an asymmetric line would also do this).
* Every comparison-only model lowers the weighted BIC; they are not kept because no peak stands out there (5σ). Residuals are not
  fully independent (Abbe 0.4–0.75), which still makes BIC lean towards extra components.

**C. Weak signals** (151 Ti 2p: peaks near 451.0 and 455.7 eV as measured, ~140 c/s over the background, noise 19 c/s; shoulder
452–453 eV).
* **Seeds from every peak at once** (`find_peaks_seeds`, `seed_components`): the maxima of the smoothed data with a prominence
  above the threshold, each with the **FWHM measured at half its prominence**; on a doublet line, a maximum one splitting
  (table bounds ± 0.3 eV) above another and not higher is its 2p1/2: the pair seeds **one doublet**. Detect fits the k highest
  seeds together for k = 1, 2, … (BIC), then continues on the residual. A component added on the residual gets the FWHM measured
  on its residual peak (narrower half width, so a neighbour does not widen it).
* **Weak signal** (checkbox by Detect peaks): threshold 3σ and 1 % of the maximum, 9-point smoothing (normal 5σ, 2 %, 5 points).
  On 151 Ti 2p the 451.0 eV peak stands only ~83 c/s above the valley next to it, under 5σ = 97 c/s: only Weak signal sees it.
* **Place peak** (toggle, then a click on the data points): a component (a doublet on a doublet line) at the clicked energy, with
  the height left unexplained there and the FWHM measured on that local peak, then everything is fitted.

| 151 Ti 2p (weighted) | doublets (2p3/2, FWHM 2p3/2 / 2p1/2, splitting) | R² | χ²/dof | Abbe |
|---|---|---|---|---|
| before (normal Detect) | 452.87 eV, 6.00 / 8.53 eV (FWHM and splitting at their bounds) | 0.358 | 3.26 | 0.33 |
| Weak signal | 455.63 (2.20 / 3.28, 6.10) · 451.52 (2.79 / 5.59, 5.70): shares 40.4 ± 3.5 / 59.6 ± 3.5 % | 0.716 | 1.50 | 0.74 |
| + Place peak at 452.6 | 455.62 (1.33 / 2.66) · 450.96 (1.16 / 1.24) · 452.58 (3.40 / 6.81); all splittings 6.10 | 0.809 | 1.05 | 1.08 |

Every splitting of 151 sits at a bound of 5.7–6.1 eV: the region is too weak to measure them; fixing the splitting (Doublet table) is
the user's call.

### 17.13 Peak identification (E), as built

**Survey: a citable table could be included.** XrayDB (<https://github.com/xraypy/XrayDB>, database 10.0, module 4.6.1) places
its data files in the public domain (CC0 1.0; only its Python code is MIT), read on its installation page. Its `xray_levels` table
("binding energy for level (eV)") credits W. T. Elam, B. D. Ravel and J. R. Sieber, *Radiation Physics and Chemistry* 63(2),
121–128 (2002), DOI 10.1016/S0969-806X(01)00227-4. The table (Z = 3–92, 1284 levels) was read from the published package in a
throwaway environment and shipped unchanged as `src/kabal/core/xps/data/core_levels_elam2002.csv` with its citation and licence
(`data/README.md`). **XrayDB is not a dependency.** The XrayDB documentation does not name the original compilation nor the energy
zero (Fermi or vacuum): this is said next to the labels.

* **How a survey peak is labelled** (`core/xps/identify.py`): peaks = maxima of the 5-point smoothed survey with a prominence above
  5σ and 0.5 % of the largest. A peak **inside one of the sample's narrow regions takes that region's line** (the user's own
  measurement). Other peaks get table candidates (levels between 20 eV and the Al Kα energy; spin-orbit partners ≤ 2 eV apart are
  one level): within 8 eV for an element the sample measured, within 4 eV otherwise; ranked by measured element, then by the
  number of survey peaks the element explains, then by distance. The plot shows "S 2s?" for a measured element's candidate and
  "?" otherwise; the hover lists the 4 nearest levels with their distance. Labels are on the axis shown (calibrated or not).
* **Why region labels first:** the table's light-element energies are far from measured peaks: its O K level is 543.1 eV, the O 1s
  peaks of the user's surveys are at 528.0–530.4 eV as measured; S 2p is 1.5–3.9 eV off. Table-only nearest levels of the user's
  surveys are often exotic (Nd, Os, Y, Rh, Sb), the table having no line intensities: they are never drawn as a fact.
* **On 149 (as measured):** 161.6 S 2p · 225.6 S 2s? · 284.8 C 1s · 456.8 Ti 2p · 530.4 O 1s · 562.4 Ti 2s?. Peaks near 973–975 eV
  (all surveys) have no tabulated level within reach (an Auger peak, not in the table).

**Chemical states: the user's library.** The chemical-state names became a library: Name, Line, BE (eV), Source, Note
(`core/xps/states.py`). A row with an energy needs its line and its source; a name may have one row per line. In step ③ the details
of a component show "Suggested: <name> (<BE> eV, <source>; Δ … eV)" for the library entries of its line within **0.5 eV** of its
centre on the calibrated axis, with a "Use" button; nothing is assigned without the click. The library popover and the survey
note link the **NIST X-ray Photoelectron Spectroscopy Database (SRD 20), <https://srdata.nist.gov/xps/>** (home page verified,
Version 5.0, DOI 10.18434/T4T88K; no per-element URL was verified, so the link goes to the home page with "choose Data for One
Element"). No chemical-state energy is built in.

### 17.14 Guided workflow redesign (D), as built

* `ui/xps_guide.py`: per region, ① done = a calibration that computes or "Continue as measured" (sample setting
  `calibration_skipped`); ② done = the background computes; ③ done = a fit that is not outdated; ④ done = every component named.
  Steps open in order; the step bar shows ✓ on done steps and greys locked ones; a 4-segment progress bar counts the steps done in
  order ("2 of 4 steps done · S 2p").
* One large primary button per step (Calibrate… → "Next: ② Background →", "Next: ③ Fit →", Detect peaks, Sensitivity factors…);
  "Next: ④ Quantify →" appears once the fit is done. One short sentence per step; the control explanations behind "ⓘ How this step
  works". The fit constraints sit in a collapsed "Advanced" card. Friendly status per step; the ① status says that one shift moves
  every region of the sample, with the count of regions and files, and the test checks that every region is drawn shifted.
* Screenshots at 1280 px on 149 (`test_visual_xps_guide.py`): `xps_guide_1280_survey.png`, `…_step1.png` … `…_step4.png`.
* The style rules are in `docs/ui_style.md` "The guided XPS workflow".

### 17.15 Review of 17.11–17.14 (2026-11-17): the user's answers (A), as built

1. **Never keep a component on ΔBIC alone.** The peak threshold is the gate: Detect peaks adds a component only where a peak stands
   out (5σ, or 3σ with Weak signal) AND the BIC goes down. The extra model fitted where no peak stands out is `info_only`: shown in
   grey under the models list as information, never selectable (`use_candidate` refuses it); an extra component comes only from
   Place peak.
2. **Survey: every measured line is labelled**, whatever the threshold (`identify.label_measured_lines`): a narrow-region window
   with no labelled peak gets its label at the survey's smoothed maximum inside it, hover "below the detection threshold". On 149
   (as measured): Li 1s 60.0, P 2p 132.0, Cl 2p 199.2 eV added to the six labels of 17.13.
3. **Fix splitting from another fit**: in the details of a doublet, "Splitting from another fit" lists the doublets of the same
   line fitted elsewhere in the project (stored fits and the models their Detect peaks tried); "Fix splitting" fixes it (this
   doublet or all doublets of the region) and records the source in `Component.splitting_source` (shown in the details and as
   "(from another fit)" in the table); "Back to the doublet table" undoes it. On the user's files (weighted): 149 Ti 2p, 1-doublet
   model, splitting **5.930 eV** (unweighted 5.947). 151 Ti 2p with it fixed: Weak signal R² 0.710, χ²/dof 1.51, Abbe 0.72; with a
   peak placed at 452.6 eV R² 0.801, χ²/dof 1.07, Abbe 1.04 (no splitting at a bound any more; some 2p1/2 FWHM ratios at 2).
4. The 4 / 8 eV reach of table candidates and the 0.5 eV suggestion tolerance are approved as they are.

### 17.16 Auger peaks (B), as built

No published Auger kinetic-energy table could be shipped (searched 2026-11-17; details in `src/kabal/core/xps/data/README.md`):
XrayDB has none; NIST SRD 20 is an online service with no downloadable file whose licence could be checked; the Mendeley K-MM
dataset (DOI 10.17632/m36ync4yjs) covers only K-MM lines of Z ≥ 18 (K shells that Al Kα cannot ionise here) and shows no licence in
the search result; classic compilations are copyrighted. So, as asked, a survey peak above **900 eV** binding energy that no
narrow region explains is labelled **"Auger?"**, its hover giving the kinetic energy (1486.6 eV − BE). On the user's surveys: 120
975.2, 151 973.6, 155 974.4, 162 972.8, 172 974.4 eV (KE 511.4–513.8 eV), as measured.

### 17.17 Identification on hover (C), as built

Every XPS plot of the card (region plots of steps ①–②, the survey, the fit plot of steps ③–④) carries, **only in the hover** of
its data points, the candidates at that binding energy (`core/xps/identify.hover_candidates`, `XpsStore.hover_info`), compared on
the calibrated axis (as measured when the sample is not calibrated), in this order:
1. "in your S 2p region" for each measured narrow region whose window holds the point; "library: <name> (<line>, <BE> eV,
   <source>; Δ …)" for chemical-state library entries within 0.5 eV;
2. "element-level candidate (± several eV): …": up to 3 levels of the Elam table within 8 eV (measured elements, listed first) or
   4 eV (others);
3. "Auger? (kinetic energy … eV; no Auger table shipped)" above 900 eV.
Nothing is drawn on the plots for this (the survey labels of 17.13 / 17.15 stay).

### 17.18 Guided workflow as variant C, and the residual noise band (2026-11-17), as built

**Stepper (variant C of `docs/mockups/xps_stepper/`).** `ui/xps_stepper.Stepper` (a small ReactiveHTML component: four real
`<button>`s, `value` = the step shown) replaces the text tabs with arrows and the 4-segment progress bar. Each step is a 28 px circle
with its title (14 px / 700) and a one-line summary beside it; 2 px lines join the steps. Done = navy circle with ✓, green summary
("shift +0.75 eV", "Shirley", "3 doublets · χ²/dof 1.33", "every state named"); the step shown has a navy ring and a pale halo;
locked steps are pale, `aria-disabled`, and say "opens after Calibrate" (words: a circled ① at 12 px read like ⓘ in the first
screenshot). The full status line is each item's tooltip. Summaries come from `xps_guide.step_state(...).short`.

**Sample / This region box.** One hairline box with two 32 px rows under the status line, at the same place in every step:
*Sample* = the calibration chip (opens the popover, which now floats under the chip) and what its one shift does ("moves all 8
regions by +0.75 eV", "binding energies as measured", amber when it cannot be computed); *This region* = the copy shown ("S 2p from
file 149 · PE 27 eV", a selector with "in 2 files" when the line has copies; this replaces the separate "C 1s is in 2 files: use …"
line) and Calibrated / As measured. The row labels share one 104 px column, so both rows' controls start at one x (checked by
bounding boxes). The box sits **before** the step's own actions (the mockup put the primary button first) so it does not move between
steps whose action areas differ in height.

**Polish.** The large primary buttons are navy (they rendered in the framework blue); the card's segmented controls (axis, background
method and view, line shape) use `style.SEGMENTED_CSS` (navy active segment; the page rule does not reach into their shadow roots);
spacing on the 8 px grid (16 px between pills, stepper, box, actions and plot).

**Residual noise band.** Under every fit (steps ③ and ④) the residual strip shows the expected counting noise as a shaded band,
±2σᵢ with σᵢ = `core.xps.fit.poisson_sigma` of the measured data before the background is removed (the σ of the weighted fit, ∝
√intensity), from `XpsStore.fit_data`. One help line under the plot: "A good fit: residual inside the band, no pattern, χ²/dof ≈ 1."
Synthetic check (`tests/test_xps_stepper.py`): Poisson noise on a known peak, residual of the true model → between 90 and 99 % of
the points inside the band (±2σ ≈ 95 %).

**Screenshots at 1280 px (`test-artifacts/`, from `test_visual_xps_guide.py` on file 149, read in this session).**
* `xps_guide_1280_step1_start.png`: circle 1 navy-ringed "Calibrate · choose a reference"; 2–4 pale "opens after Calibrate". Amber
  status "Not calibrated yet …". Box: SAMPLE "Calibration: none (as measured) ✎ · binding energies as measured"; THIS REGION
  "**S 2p** from file 149 · PE 27 eV" and [Calibrated | As measured] with Calibrated navy. Navy "Calibrate…" (40 px) beside the
  outline "Continue as measured", then the S 2p plot.
* `xps_guide_1280_step1_popover.png`: the "Energy calibration" popover under the chip, over the primary button and the plot top.
* `xps_guide_1280_step2.png`: ✓ Calibrate "shift +0.75 eV" and ✓ Background "Shirley" (navy line between them), 3 "Fit · detect
  peaks", 4 locked. SAMPLE row "moves all 8 regions by +0.75 eV". Navy "Next: ③ Fit →", the Shirley / Tougaard / Linear / None and
  Data + background / Subtracted segments, the From / To / Split / Average boxes, the dashed background on the plot.
* `xps_guide_1280_step3.png`: three ✓ circles, "3 doublets · χ²/dof 1.33"; 4 "Quantify · 3 without a name". Under the fit, the
  residual strip with its grey band, wider under the peak; the legend has "Expected noise ±2σ"; the help line under the plot.
* `xps_guide_1280_step4.png`: circle 4 ringed ("2 without a name" after Li2S was given to #1), the Quantify tables, the fit and band.

### 17.19 Step 14e as built: depth profiles (2026-11-17)

Scope as asked: the user's `.pro` files, the monatomic Ar⁺ note, the "Sputter cycle" axis with the decoded times marked unverified
(answers 11–13). No schema change: the 14a storage already keeps every cycle (`xps_points.cycle_index`) and the two tables
(`meta.tables`); everything new lives in `meta.sample` like 14b–14d.

* **Import.** A `DEPTHPRO` file is reviewed like a spectrum (name, batch, state, potential amber until confirmed) plus its profile
  line (sputtered / surface-only, `SputterMode`, the ion source as written, the cycles with unverified times, the Ar⁺ note), and is
  stored with every cycle as **a sample entry of its own**: it never joins a spectra entry and spectra never join it
  (`find_entry` skips profiles). *Decision to confirm (rule 10):* a profile of the same position as surface spectra stays a separate
  entry.
* **Cycle 0 is the template.** The guided steps ①–④ work on cycle 0 (the "This region" row says "cycle 0 of 4 (the template)").
  The card of a profile gets a view choice `[Guided steps (cycle 0) | Depth profile]` under the region pills.
* **Depth profile view** (`ui/xps_profile_view.py`), for the region chosen in the pills:
  * a header: kind, cycles, `SputterMode`, the ion source exactly as the header gives it, "times decoded from the file are
    unverified" (or "no time per cycle: the axis is the cycle number"), and the Ar⁺ note in an amber box (sputtered series only:
    164 names `Ar+ 'PREVIOUS'` but is `NoSputter`, so it gets no note);
  * **Cycles of the region shown**: one curve per cycle, each on its own calibrated axis;
  * **Every line over the cycles**: `[Area ÷ cycle 0 | Area | Atomic %]`. The area of a cycle = data − the region's step ②
    background computed on that cycle (automatic range per cycle), integrated over its range. Atomic % per cycle uses
    `storage.xps.atomic_rule` (extracted from `quantify`: an RSF for every included line, one pass energy), so step ④'s RSFs and
    Include ticks apply;
  * **Chemical states over the cycles**: "Fit every cycle" fits each cycle with the region's step ③ model as the template, each
    cycle starting from the one before (design 7.3, sequential first pass; `core.xps.profile.fit_cycles`), weighted like step ③.
    Shares per chemical state with ±1σ; names given in step ③ apply to every cycle; components below 3σ are listed per cycle. The
    stored fits (`meta.sample.profile_fits`) are outdated when the template, the background, the fit settings or a cycle's shift
    change;
  * a **Cycles** table: cycle, time (as decoded, unverified), the calibration shift of that cycle, the fit quality of the region shown.
* **Every profile figure** has "Sputter cycle" ticks `0 · 90 s (unverified)` (or `0, 1, 2`) and, for a sputtered series, the Ar⁺ note
  written in the figure (so an exported figure keeps it) and "sputtered with Ar+ '2kV2x2_1myA'" in its title.
* **Calibration per cycle** (design section 5): the sample's calibration is measured again on every cycle; a cycle whose reference
  cannot be measured keeps no shift and says why (never interpolated). Not built: switching the reference along the series
  ("C 1s for cycles 0–1, S 2p from 2 on"), global fits with shared parameters, the heatmap, a depth axis, Compare / Dashboard (14f).

**On the user's files** (`test_xps_golden_local.py::test_profiles_imported_as_series_entries`, computed in this session; Shirley on the
automatic range of every cycle, no RSF, as measured unless said):

| profile | cycles · kind | line areas ÷ cycle 0, cycles 0 → last | C 1s shift per cycle (C 1s → 284.8 eV) |
|---|---|---|---|
| 163 `B21_05V_Dch_02` | 4 · sputtered, `Ar+ '2kV2x2_1myA'`, 90 / 180 / 270 / 360 s (unverified) | C 1s 1 · 0.950 · 0.893 · 0.745; O 1s 1 · 1.136 · 1.181 · 1.067; S 2p 1 · 1.071 · 1.132 · 1.021; Cl 2p 1 · 1.009 · 1.039 · 0.846; P 2p 1 · 1.171 · 1.262 · 1.018 | −0.71 · +0.25 · +0.29 · +0.27 eV |
| 164 `B25_05V_Dch_01` | 3 · surface-only (`NoSputter`), no times | Ti 2p (first copy) 1 · 1.203 · 1.186; C 1s 1 · 1.074 · 1.106; Cl 2p 1 · 1.078 · 1.057 | +3.10 · +3.11 · +3.12 eV |

* 163 C 1s falls by 25.5 % over the four cycles (design 1.6: MultiPak's table −23 %, a straight-line estimate −24 %). Its maximum
  moves after cycle 0 (shift −0.71 eV, then about +0.27 eV), as in 1.6: C 1s as the reference after sputtering is questionable,
  which is why the reference switch along the series is listed as not built.
* **163 S 2p, Fit every cycle** (template = Detect peaks on cycle 0: 3 doublets, χ²/dof 0.95; scratch run, not a regression test):
  χ²/dof 0.95 / 0.96 / 0.81 / 1.07; shares (%) #1 (161.47 eV) 69.2 · 70.8 · 70.9 · 69.4, #2 (162.7 eV) 18.7 · 18.6 · 21.2 · 23.1, #3
  12.1 · 10.6 · 7.9 · 7.5, each ±1–2. Component #3 sits 0.3 eV from #1 and its centre wanders between cycles (161.14 / 161.62 /
  161.04 / 161.57 eV): fixing its offset from #1 (step ③, Advanced) would be the user's call.

**Screenshot at 1280 px** (`test-artifacts/xps_profile_1280_fitted.png`, `test_visual_xps_profile.py` on 163, read in this session):
chips "Sputtered · B21 · Discharged · 2026-11-10"; pills Survey · C 1s · O 1s · S 2p · Cl 2p · P 2p with S 2p active; the segments
"Guided steps (cycle 0)" | "Depth profile" (active); the Sample / This region box with "S 2p from file 163 · PE 55 eV · cycle 0 of 4
(the template)"; the header line with the ion source in code type and "unverified", the amber Ar⁺ box; the four S 2p cycles
(legend "Sputter cycle 0 · 90 s (unverified)" …); the five line trends ÷ cycle 0 with C 1s the only one falling steadily; "✓ 4 cycles
fitted with the template of cycle 0."; the three S 2p component shares (about 70 / 20 / 10 %) with error bars; the Cycles table
(not calibrated, χ²/dof 0.95 / 0.96 / 0.81 / 1.07).

**Open for review.** (1) A profile and surface spectra of the same position: separate entries (as built) or one? (2) The template is
cycle 0; should it be selectable (e.g. the last cycle when a species appears only after sputtering)? (3) The reference switch along
the series (design 5) and whether an internal S 2p reference should replace C 1s after cycle 0 for 163. (4) Heatmap, global fits.

### 17.20 Review of 14e (2026-11-17): the user's answers, as built (unattended run)

1. **One entry, two views.** A `.pro` joins the surface spectra of the same batch and position (in either import order;
   `find_entry` no longer skips profiles). The store has two region scopes (`sample_regions(entry, "surface" | "profile")`,
   `scope_of`, `main_scope`); the card shows `[Surface spectra | Depth profile]` when both exist. The Library row and the card's
   kind chip say "Surface + sputtered profile" (or "Surface + profile (no sputtering)"). Step ④ quantifies the surface spectra; the
   profile has its own areas per cycle.
2. **Template cycle** (sample setting `template_cycle`, default 0): a "Template" selector in the This region row of the Depth
   profile view. The guided steps (Depth profile → "Guided steps on the template cycle") show, background-correct and fit that cycle
   (`key_cycle`); a fit made on another cycle is outdated ("the template cycle changed"). "Fit every cycle" starts at the template
   and walks forward, then back (`fit_cycles(start=…)`).
3. **Calibration by cycle**: rules "from cycle N use reference X" (`meta.sample.profile_calibration`; `calibration_rules`,
   `cycle_calibration`). Cycle 0 and every cycle before the first rule use the sample's calibration (the chip). A rule is C 1s at a
   typed value, one of the project's presets (its region = the profile's region of the preset's line), or none. Shown in the cycles
   plot (annotation "Calibration: cycle 0: C 1s → 284.8 eV · from cycle 1: preset “…” → … eV"), in the Cycles table (Reference
   column) and under the rule editor. Screenshot `xps_profile_1280_fitted.png` (163 with a test preset "S 2p3/2 (test value)" =
   161.6 eV, typed for the test, not a literature value): shifts −0.71 eV (cycle 0, C 1s) and +0.08 eV (cycles 1–3, the preset).
4. **Fit sanity**: two components of one region whose centres are closer than the smallest FWHM allowed (0.5 eV by default) get the
   amber warning "… are 0.30 eV apart, closer than the smallest FWHM (0.5 eV): likely over-fitting (remove one, or fix their
   offset)." (`core.xps.fit.close_components`; added to every fit, and shown for fits stored before the check).

**Decisions taken unattended.**
* An entry with more than one `.pro` uses the first one (by id) as its profile; the others stay members (listed in Edit info). No
  sample of the user's has two.
* Profiles imported as separate entries by the first 14e build (today) are **not merged automatically**: delete the separate profile
  entry and import the `.pro` again to group it (a silent merge of stored settings was judged riskier).
* In the Depth profile view the calibration chip still edits the sample's calibration (the cycle-0 reference); rules live in the
  series part ("Calibration by cycle").
* The over-fitting check compares 2p3/2 centres of doublets; the threshold is the project's smallest FWHM (one setting, no new one).
* Screenshots: `xps_profile_1280_grouped_surface.png`, `xps_profile_1280_grouped_template_steps.png` (synthetic grouped entry: chips
  "Surface + sputtered profile · B21 · Discharged", `[Surface spectra | Depth profile]` with Depth profile active, pills C 1s · S 2p,
  `[Guided steps on the template cycle | Series over the cycles]`, the stepper on step ①, the box row "C 1s from file XPS-0002 ·
  PE 27 eV · Template [0 · 90 s (unverified)] · [Calibrated | As measured]", the C 1s plot); `xps_profile_1280_fitted.png` (real 163).

### 17.21 Step 14f as built: XPS in Compare and the Dashboard (unattended run, 2026-11-17)

* **Compare ▸ XPS** (`ui/xps_compare.py`; figures in `ui/xps_compare_render.py`, shared with the Dashboard). An "XPS" plot button
  whenever the project has XPS entries; inside, `[Overlay | Stacked | Chemical states]`.
  * **Samples** are chosen in the XPS controls (a MultiChoice of every sample entry in reaction-path order, `core/xrd/path.path_order`:
    pristine, discharge by falling potential, charge by rising potential). The first time: the entries linked to the compared
    experiments, else those of their batches, else the first four of the project.
  * **Region**: the lines the chosen samples measured. Each sample uses its own calibration, background and fit (the copy of the line
    in use on its surface spectra; a profile-only sample shows its template cycle).
  * **Spectra**: `[Data | Data − background]`, normalisation None / Maximum = 1 / Area = 1, stack offset (× the largest maximum).
  * **Surface-only vs sputtered**: solid vs dashed lines, "sputtered (cycle N)" in the legend, a note under the plot.
  * **Calibration-reference warning** (`calibration.mixed_references_warning`) written in the figure when the samples use different
    references (e.g. C 1s = 284.8 eV for two samples, none for the others).
  * **Align spectra** (design 17.5, `core/xps/compare.py`): a window on the calibrated axis; each spectrum's peak in it (the calibration's
    smoothed maximum) goes onto the target (the first sample's peak, or a typed energy); "align +0.12 eV" in each legend entry; a
    spectrum with no peak in the window (maximum on the window edge) is left unshifted and marked "not aligned (no peak in window)".
    Switching Align off gives back the calibrated spectra; the sample's calibration, fits and quantification never see the shifts. The
    figure says "Aligned on S 2p 162–164.5 eV → 163.31 eV: … energies read off this plot are relative."
  * **Chemical states**: the shares of the region in every sample, matched by chemical-state NAME, as grouped bars or vs potential,
    ±1σ error bars; unnamed components stay their own group ("S 2p #2 (no name)") with a note.
* **PlotSpec v4** (`xps_overlay`, `xps_stack`, `xps_shares`; `experiments` = the sample entries; migration v3 → v4 is a no-op). ☆ in
  Compare stores the recipe; the Dashboard renders it through the same functions (a missing sample is a note); **Edit** of an XPS
  panel opens Compare with its samples and settings.

**Decisions taken unattended.**
* XPS samples are picked in the XPS controls, not by Library ticks (XPS rows have no Compare tick; adding one would change the
  Library for every technique). **Superseded 2026-11-17 (17.22): the Library ticks choose them.**
* Labels in the legend leave "surface-only" out (line style + note say it) to keep the legend short; the sample list keeps it.
* The notes and the legend sit **above** the plot (in the top margin): under the plot they collided with the x title in the small
  Compare figure at 1280 px (first screenshots).
* The panel recipe does not snapshot the fits or calibrations (a panel follows the samples' current settings), unlike the XRD panels'
  processing snapshot; the subtitle says what is shown. To be reviewed. **Superseded 2026-11-17 (17.22): a ☆ panel stores a snapshot.**
* No "Profile overlay" (atomic % vs cycle of several profiles) yet: only two profiles exist and they are of different batches.

**Screenshots at 1280 px** (`test_visual_xps_compare.py`, synthetic samples, read in this session):
* `xps_compare_1280_overlay_aligned.png`: Compare with `[Overlay | Stacked | Chemical states]` (Overlay active), the four samples
  listed, Region S 2p, "Align spectra on a peak" ticked with 162 / 164.5 eV. The plot: the amber two-line reference warning (C 1s =
  284.8 eV for B21_prist_01 and B21_-013V_Dch_03; none for B21_05V_Dch_02 and B21_21V_Ch_01), the alignment note, the legend
  (B21_prist_01 · Pristine · align +0.00 eV; B21_05V_Dch_02 · … · sputtered (cycle 0) · not aligned (no peak in window); …
  align −0.10 eV; … align +1.23 eV), then the S 2p curves with the profile dashed.
* `xps_compare_1280_stacked.png`: the same, stacked, with the "Stack offset" slider.
* `xps_compare_1280_shares.png`: bars per sample (Li₂S, PS₄³⁻ typeset), the note "B21_05V_Dch_02: not fitted (step ③ Fit)".
* `xps_compare_1280_dashboard.png`: the "XPS board" with one panel "XPS chemical states · S 2p · B21_p…", subtitle "shares by
  chemical-state name", the same bars.

### 17.22 Answers to the open questions of the unattended run (2026-11-17), as built

* **☆ panels render as saved.** The PlotSpec of `xps_overlay`, `xps_stack` and `xps_shares` has `analysis.snapshot` (a free object,
  new field type `json`; no spec version change: a spec without it follows the samples as before). Per sample entry it holds the
  region `key` and, for the spectra, the calibration `shift` (and `be` / `y`, the background-subtracted data, when the plot shows
  "subtracted"); for the shares the list `[state name, fraction, 1σ]` and the fit's warning. Only what can change is stored: the
  raw spectra never change. The Compare view's ☆ takes the snapshot (`XpsCompare.to_spec`); the Dashboard draws from it.
* **"fit updated since saved · Refresh".** On every render the live values are computed again and compared with the snapshot
  (`snapshot_changes`, values rounded to 7 significant figures so equality is exact). A difference gives the badge "fit updated since
  saved" (the tooltip names the samples) and the panel shows a **Refresh** button: it takes the snapshot again from the samples'
  current calibration / background / fit, saves it with the panel and redraws. Align, normalisation and offsets are settings of the
  panel and are never part of the snapshot.
* **Regroup XPS entries (Library).** An amber box under the filters appears while two XPS entries share a batch and name (the import
  rule, case and spacing ignored; `core/xps/regroup.py`, `XpsStore.regroup_plan` / `regroup_entries`). It is two steps: the button
  lists exactly what will be merged, then "Yes, merge N". The entry with the lowest id stays; the other entries and their files
  become files of it. The target keeps its own settings and takes what it lacked (experiment link, state, potential, composition;
  the absorbed entry's backgrounds, fits, region choices and, when the target has none, its calibration). A group whose values
  **contradict** each other (two different potentials, ...) is never merged: the box says so. Points and files are untouched;
  **Detach file** undoes one merge. An old panel that holds an absorbed id shows the entry it joined.
* **XPS samples in Compare come from the Library ticks.** Every XPS row has the Compare tick (project selection stored with the
  experiments' and scans'); ticking XPS samples with nothing else ticked opens the XPS overlay, like the XRD cascade. The XPS box
  names the plotted samples ("2 samples ticked in the Library: ..."); with nothing ticked it falls back to the entries linked to
  the compared experiments (or their batches) and says so, else it says "No XPS sample ticked". The old sample list is hidden.

**Decisions taken unattended.** The snapshot is per panel, not per project; a panel without one (saved before) keeps following the
samples and never shows the badge. Refresh takes the whole panel's samples at once (not one sample). The fallback to the experiments'
linked entries was kept so that comparing an experiment still brings its XPS along. A Compare plot opened from a Dashboard panel
shows the current fit (the snapshot is a Dashboard property); its next ☆ saves the current one.

### 17.23 Compare ▸ XPS fixes (2026-11-17, second unattended run), as built

* **"Compare shows at most 3 samples" was not reproduced.** Checked and found no cap: the data layer (`figure_regions`), the Library
  ticks → `set_selected_xps` → `XpsCompare` chain and a real browser all drew every ticked sample (tests `test_xps_compare_many.py`,
  `test_visual_xps_compare_many.py`: seven synthetic samples ticked one by one, seven traces in the Plotly figure; the same with the
  user's real PHI files imported through `add_acquisition`: 5–7 spectra per line). Two real defects that look like it were fixed: (1) the
  legend was one row per curve above the plot, so with many samples it ate the plot area (about 120 px high at 1280 px) — more than four
  curves now use the **short sample names in wrapped rows** (the full label is in the hover), sized for the narrow Compare card; (2) a
  sample without the chosen region is only a note, so the title now says "N of M ticked samples (the others have no S 2p)". If the
  report was about a different symptom, the sample set that shows it is needed.
* **Align spectra.** The window is order-agnostic (typed in any order it is shown low → high; `align_shifts` takes `min` / `max`).
  Turning Align on with no window fills it **around the dominant peak of every selected spectrum** (`core/xps/compare.dominant_peak` /
  `default_window`: lowest to highest peak, ± 2 eV) until the user types or drags one. **A window is dragged on the plot** (box select,
  horizontal): box selection reports a range only when there are points to select, so an invisible row of markers (`meta =
  align-select-helper`, no legend entry) lies along the bottom of the data; the range goes to the From / To boxes. The window is shaded
  on the plot and **the spectra without a peak in it are named in an amber box at the window** ("No peak in this window: …", or "none of
  the 7 spectra"), besides the "not aligned" tag in the legend.
* **Calibrate all ticked samples** (`core/xps/calibrate_many.py`, `XpsStore.plan_calibration` / `apply_calibration_plan`): choose C 1s
  (typed energy, 284.8 eV default) or one of the project's presets (the app ships none); **Preview…** measures each sample's own peak of
  the line in the copy in use (the calibration's own smoothed-maximum method) and shows sample / peak / shift / current calibration;
  samples without that line (or whose peak cannot be measured) are listed under "Skipped" with the reason and are not touched;
  **Apply to N samples** stores the calibration (a real one: background, fit and quantification use it; Align stays display-only).
  **Undo per sample:** `set_calibration` keeps the calibration it replaces (`meta.sample.calibration_previous`, one level); the
  calibration chip's popover has "↶ Undo last calibration" (a second undo redoes it).

**Decisions taken unattended.** The preset's line is matched on the element line (`S 2p`), so the peak measured is the strongest of the
doublet (2p3/2 for S, Cl, P); one level of undo only; the preview is never stored and is dropped when the ticked samples or the region
change.

### 17.24 Round of 2026-11-21, as built: card layout, Calibrate all references, named analyses

* **Card layout.** The XPS card and the sample pane were capped at the pane's height (Bokeh's default `max-height: 100%`), so in step ④
  the step panel overflowed under the plot and "Chemical states of this sample" was hidden. Both now grow with their content
  (`max-height: none`). `tests/test_visual_xps_layout.py` measures every leaf block of the card at 1280 px in steps ①–④ (no two
  intersect; none is below the card's edge).
* **Calibrate all ticked samples** (Compare) offers the same references as the Experiment calibration: C 1s, every saved preset (read
  again at each preview) and **Internal peak** (a region measured by the ticked samples, with how many have it, and the typed BE;
  `core.xps.calibrate_many.internal_source`). Samples without that region are listed as skipped.
* **Named analyses (schema v20, `core.xps.analyses`).** A sample holds several analyses; each is its calibration (+ undo), backgrounds,
  fits (components, constraints, chemical-state names, results), the lines included in atomic % and the depth-profile choices. The
  sample's identity, region copies, RSFs, chemical-state list, doublets and presets are shared. The working fields of earlier phases are
  always the **active** analysis (the card edits them as before); the others are snapshots in `meta.sample.analyses`. Card header:
  Analysis ▾, + New (empty: as measured, default backgrounds, no fits), ⧉ Duplicate (independent deep copy), ✎ Rename, ★ Primary,
  🗑 Delete (type "yes"; never the last), ⤓ Export analysis (.zip: `analysis.json`, `components.csv`, `quantification_lines.csv`,
  `chemical_states.csv`). Compare and the Dashboard read through `XpsStore(catalog, analysis=…)`: the ★ primary of each sample, or an
  analysis name chosen in Compare (PlotSpec `analysis.xps_analysis`, "" = primary; a sample without that name uses its primary and the
  notes say so). A write through such a view (Calibrate all) lands in the analysis shown, never in the card's working state. The v19 → v20
  migration writes each sample's current work as "Default" (active, primary); the project is backed up first, as for every migration.
* **Decisions taken in this run (to review).** RSFs and the chemical-state list stay project-wide (not per analysis); region-copy
  choices stay per sample; analysis names are matched across samples by name (case and spacing ignored); regrouping samples keeps the
  target's analyses.
