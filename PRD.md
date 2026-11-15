# PRD — Kabal (MVP)

**Owner:** Ronal (PhD candidate, solid-state batteries)
**Name:** Kabal — from Guatemalan slang "¡cabal!" (exactly, spot-on) and German "Kabel" (cable). Tagline: "Straight to the insight."
**Developer:** Gemini CLI, working locally in this repository
**Version:** 1.0 — MVP scope: charge/discharge profiles, dQ/dV, efficiency

---

## 0. How to use this document (instructions for the AI developer)

1. Build **one phase at a time** (Section 14). Do not start a phase until the previous one passes its acceptance criteria and Ronal approves it.
2. The tech stack in Section 4 is **fixed**. Do not add, swap or remove dependencies without asking first.
3. **Never guess file formats silently.** If a sample file does not match what this document describes, stop and report what you found.
4. Every calculation must have tests (`pytest`). Run the full test suite before declaring any task done.
5. Never commit real experimental data. Only files in `tests/data/` may be versioned.
6. When something in this document is ambiguous, ask. Items marked **[ASSUMPTION]** are defaults that Ronal may change.

---

## 1. Context and goal

Battery researchers generate many files per week (galvanostatic cycling, CV, EIS) from different instruments (BioLogic EC-Lab, Maccor, others). Today the workflow is: process each file in Google Colab → export → re-plot and restyle each figure manually in Origin. This is slow and repetitive.

**Goal:** a local desktop app that lets the user:
- Import many files at once from different instruments, with automatic format and technique detection.
- Keep them in a **catalog** (rename, delete, tag, edit metadata).
- Select any combination of datasets and **compare them live** in interactive plots that auto-scale.
- Compute derived plots (dQ/dV, efficiency) automatically.
- **Refuse to plot** when required information is missing and explain exactly what is missing.

**Success for the MVP:** Ronal can import a folder of cycling files, pick 3 samples, and get publication-ready profile, dQ/dV and efficiency plots in under 2 minutes, without Colab or Origin.

---

## 2. Users

- Ronal and colleagues in a solid-state battery research group (international; **UI language: English**).
- Comfortable with basic Python/terminal usage. The app runs locally on each user's PC.
- Single user per app instance. No login, no cloud, no network access required.

---

## 3. Scope

### In scope (MVP)
- Import: BioLogic EC-Lab `.mpr` and `.mpt`, Maccor `.txt`, generic `.csv`/`.txt` via a column mapper.
- Technique detection (GCPL/cycling, CV, EIS, OCV). **Cycling** and, since Phases 9a–9c, **EIS** (PEIS) get analyses; CV and OCV do not yet.
- *(Phase 9a–9c)* EIS analysis: Nyquist and Bode plots, Lin-KK validation, and DRT (TR-RBF), shown per experiment in the EIS card and the EIS workspace (Section 11.1.1), and as Nyquist / Bode / DRT overlays in Compare "One plot". Computation lives in `core/analysis/` (UI-free); DRT results are cached in the project file (`drt_results`).
- Local catalog in a single project file.
- Analyses: charge/discharge profiles (nominal, specific, areal), dQ/dV, coulombic and energy efficiency, capacity retention.
- Requirements-and-warnings system for all plots.
- Figure export (PNG, SVG) and data export (CSV).

### Out of scope (MVP) — do not build
- ~~EIS analysis (Nyquist, DRT)~~ **superseded by Phases 9a–9c** (see "In scope"). Still out of scope: equivalent-circuit fitting, CV analysis (peaks, b-value, Dunn), GITT.
- Cloud sync, multi-user, authentication.
- Native binary formats other than `.mpr` (Maccor `.raw`, Neware `.nda`, Arbin `.res`).
- Web/Pyodide build and `.exe` packaging (future phases; see Section 4.3).
- Control cell background subtraction: subtracting a control cell's capacity contribution from an active cell (same electrolyte, matched current) to isolate the active material's capacity (future feature).

CV and OCV files **must still import** into the catalog (labeled by technique), showing the message: *"Analysis for this technique is not available yet."* (EIS files get their analysis since Phase 9; a CV card is planned, see `DESIGN_BACKLOG.md`.)

---

## 4. Technology stack (fixed)

| Purpose | Choice |
|---|---|
| Language | Python 3.12 |
| Environment and dependencies | `uv` (`pyproject.toml` + `uv.lock`) |
| UI | Panel (HoloViz), served locally and opened in the browser |
| Plotting | Plotly, using `Scattergl` for large series |
| Figure export (Phase 8d) | `kaleido` (pinned version; drives an installed Chrome / Edge headless), approved 2026-11-07; browser-side `Plotly.downloadImage` kept as fallback |
| Numerics | numpy, scipy, pandas |
| BioLogic `.mpr` reading | galvani |
| Storage | DuckDB (single project file) |
| Tests / lint | pytest, ruff |

### 4.1 Architectural rule (critical)
- `core/` (parsers + analysis) **must not import** Panel, DuckDB or anything UI/storage-related. It may only use numpy, scipy, pandas and galvani.
- `core/` functions take and return pandas DataFrames plus plain dataclasses/dicts.
- Reason: the same core will later run in a browser (Pyodide) and inside a packaged executable.

### 4.2 Launch
- `uv run kabal` starts the app and opens it in the default browser on a free local port (auto-select; never hard-code a port).
- Provide `start.bat` (Windows) and `start.sh` (macOS/Linux) that run the same command.

### 4.3 Future (not MVP)
- Packaged executable (PyInstaller `--onedir` + pywebview).
- Browser version (Panel → Pyodide, GitHub Pages).

---

## 5. Repository structure

```
kabal/
├─ PRD.md
├─ GEMINI.md
├─ pyproject.toml
├─ uv.lock
├─ start.bat / start.sh
├─ src/kabal/
│  ├─ core/
│  │  ├─ model.py          # canonical schema, dataclasses, unit constants
│  │  ├─ detect.py         # format + technique detection
│  │  ├─ parsers/
│  │  │  ├─ biologic_mpt.py
│  │  │  ├─ biologic_mpr.py
│  │  │  ├─ biologic_txt.py
│  │  │  ├─ maccor_txt.py
│  │  │  └─ generic_table.py
│  │  ├─ segmentation.py   # half-cycles, cycles, step types
│  │  ├─ linking.py        # experiment auto-linking and merging
│  │  ├─ analysis/
│  │  │  ├─ profiles.py
│  │  │  ├─ dqdv.py
│  │  │  ├─ efficiency.py
│  │  │  ├─ eis.py, lin_kk.py, drt.py      # Phase 9a/9b: EIS spectra, Lin-KK, DRT
│  │  │  └─ engine.py, filter.py           # shared analysis helpers
│  │  └─ requirements.py   # readiness checks and warnings
│  ├─ storage/             # (as built; Phase 3+)
│  │  ├─ database.py, schema.py, session.py, service.py   # DuckDB project file, schema, migrations
│  │  ├─ catalog.py        # CRUD operations
│  │  └─ eis_analysis.py, eis_export.py                   # Phase 9b: DRT cache, EIS/DRT CSV exports
│  └─ ui/                  # (as built; the original "tabs/" layout was replaced in Phase 8, see 11.1)
│     ├─ app.py, template.py, kabal.css/html   # shell: Library, Experiment/Compare mode switch
│     ├─ catalog_sidebar.py, import_dialog.py, metadata_editor.py, dialogs.py, banners.py
│     ├─ experiment_view.py, compare_view.py   # the two modes (11.1)
│     ├─ profiles_view.py, dqdv_view.py, efficiency_view.py, properties_sidebar.py
│     ├─ plot_style.py                         # shared plot styling
│     ├─ eis_workspace.py, eis_analysis_plots.py, eis_labels.py, kk_panel.py, drt_card.py, compare_drt.py, plot_probe.py   # Phase 9
└─ tests/
   ├─ data/                # small, approved sample files only
   └─ test_*.py
```

---

## 6. Canonical data model

All parsers convert to this schema. **Internal units are SI**; conversion to display units happens only in the UI.

### 6.1 Time-series table (cycling)

| Column | Type | Unit | Notes |
|---|---|---|---|
| `time_s` | float | s | Monotonic from test start |
| `voltage_V` | float | V | Working electrode vs reference/counter |
| `current_A` | float | A | **Positive = charge (oxidation of working electrode), negative = discharge.** Parsers must convert instrument conventions to this. |
| `step_index` | int | – | Instrument step, if available |
| `step_type` | category | – | `cc_charge`, `cc_discharge`, `cv_charge`, `cv_discharge`, `rest`, `other` (derived in `segmentation.py`) |
| `half_cycle` | int | – | Derived: increments at each charge↔discharge transition (rests ignored) |
| `cycle` | int | – | Derived (see 6.3), starts at 1 |
| `capacity_Ah` | float | Ah | Derived: `∫|I|dt`, **reset to 0 at the start of each half-cycle**, always positive |
| `energy_Wh` | float | Wh | Derived: `∫|V·I|dt`, reset per half-cycle |
| `c_rate` | float | – | Derived per half-cycle: `|mean current| / capacity_basis`. For every programmed step (`Ns`), determine `current_mode` (`"manual"` for `Apply I/C: I` or `"c_rate"` for `Apply I/C: C`). If EC-Lab used `Apply I/C: C` with a C/N setting, use the instrument's basis. If current was set manually (`Apply I/C: I`), basis is `theoretical_capacity_mAh_g × active_mass_g` (from user/sample metadata). Comments and filenames are stored verbatim in `header_extra["comment"]` and `header_extra["filename"]` and are NEVER interpreted: no mass, composite mass, C-rate or any other value is extracted from them (the allowed exceptions from filenames are `batch`, `cell_id` and, since Phase 11g, `composition`, the scan `state`/`cycle` and a C-rate token such as `0p05C`, which is kept as file metadata `filename_c_rate` and never used in a calculation; all are suggestions marked AMBER until confirmed). Files without programming info use the theoretical basis. If no basis is available, `c_rate` is NaN plus a warning. Store `current_mode` and `c_rate_basis_mAh` in `header_extra`, displayed next to C-rate in UI (e.g. "C/20 · manual current", or "C/20 · matched current" for control cells where the current was set manually to match an active cell). Displayed as nearest fraction ("C/20", "C/10", "1C", etc.). |
| `temperature_C` | float | °C | Optional |

Capacity and energy are **always recomputed** from `current_A` and `time_s`. The instrument's own capacity column, if present, is kept as `instrument_capacity_Ah` for cross-checking only (see 13.2).

### 6.2 Dataset metadata

| Field | Notes |
|---|---|
| `dataset_id` | UUID |
| `name` | Editable display name (default: filename stem) |
| `sample_id` | Links to a sample record (optional) |
| `cell_role` | `"active"` (default) or `"control"` — inherited from sample, user-overridable |
| `technique` | `cycling`, `cv`, `eis`, `ocv`, `unknown` |
| `instrument` | `biologic`, `maccor`, `generic` |
| `source_filename`, `file_hash` (SHA-256), `import_date` | |
| `mass_type` | `"active"` or `"composite"` (user-selectable; the EC-Lab mass field may hold either). If `"composite"`, `active_mass_g = composite_mass_g × active_fraction` |
| `composite_mass_g` | Mass of the composite electrode, if known |
| `active_fraction` | 0–1, fraction of active material in the composite **[ASSUMPTION]** |
| `active_mass_g` | Active material mass. Taken ONLY from dedicated instrument fields (e.g. EC-Lab "Mass of active material"), always amber until user confirms. If no dedicated field exists, `mass_source = "none"` and field is RED unless sample provides it. |
| `mass_source` | `file`, `user`, `inherited_from_sample`, `none` |
| `mass_confirmed` | bool — false until the user confirms a value read from a file |
| `theoretical_capacity_mAh_g` | Theoretical specific capacity, used to compute C-rate |
| `theoretical_capacity_source` | `file`, `user`, `inherited_from_sample`, `none` |
| `theoretical_capacity_confirmed` | bool — false until the user confirms a value read from a file |
| `nominal_capacity_mAh` | Nominal cell capacity (from EC-Lab battery capacity field if present) |
| `nominal_capacity_source` | `file`, `user`, `inherited_from_sample`, `none` |
| `nominal_capacity_confirmed` | bool — false until the user confirms a value read from a file |
| `header_extra` | dict — other parsed header values (molecular weight, electrons transferred, etc.) not currently used by analyses |
| `area_cm2` | Electrode area (for areal capacity) |
| `first_half_cycle` | `charge` or `discharge` — auto-detected, user-overridable |
| `tags`, `notes` | Free text |
| `parser_warnings` | List of strings produced at import |

*Note on metadata provenance:* Each of these fields (`mass`, `mass_type`, `theoretical_capacity_mAh_g`, `nominal_capacity_mAh`) has a `*_source` (`file`, `user`, `inherited_from_sample`, `none`) and `*_confirmed` flag, following the same logic as mass.

### 6.3 Cycle definition **[ASSUMPTION]**
- Detect the direction of the first non-rest half-cycle and store it in `first_half_cycle`.
- A **cycle** = the first half-cycle direction + the following opposite half-cycle.
  - Cells starting with charge (e.g. LFP vs Li): cycle = charge + discharge.
  - Cells starting with discharge (e.g. lithium-free TiS₂/V₂S₃ cathodes): cycle = discharge + charge.
- The user can override `first_half_cycle` per dataset; derived columns are then recomputed.
- The instrument's own cycle number is stored as `instrument_cycle` but **not** used for analysis.

### 6.4 Sample records
Samples group datasets (e.g. several cells of the same composition). Fields: `sample_id`, `name`, `cell_role` (`"active"` [default] or `"control"`), `composite_mass_g`, `active_fraction`, `area_cm2`, `tags`, `notes`. Datasets without their own mass or role **inherit** them from their sample.

### 6.5 Experiment linking

EC-Lab's *Modulo Bat* (MB) and linked-technique mode splits one physical experiment across several files — e.g. one file for charge half-cycles, another for discharge, with PEIS files inserted between them. These must be reunited to produce complete cycles.

#### 6.5.1 Hierarchy and Experiment entity

**Hierarchy:**
`batch` (optional, e.g. `B24`, `B25`) → `experiment` (unique `EXP-xxxx`) → `datasets`.
`cell_id` is an attribute of the experiment. Neither `batch` nor `cell_id` is unique per experiment (a batch contains multiple experiments; a cell body is reused across multiple experiments).

- **Batch (optional):** Extracted from filename tokens matching `^B\d+$` (e.g. `B24`, `B25`). Filename suggestion: AMBER until confirmed.
- **Cell ID (hardware):** Test cells are physical bodies reused across experiments. The user writes the cell ID manually as the LAST token of their part of the filename: letters (owner initials) + number, e.g. `XCL08`, `ZQ3`, `RC04`, `XCL05`.
  - In EC-Lab linked-technique files, EC-Lab appends an automatic suffix `__{NN}_{TECHNIQUE}_C{channel}` (e.g. `__03_MB_C04`). Strip that suffix first; the cell ID is the last underscore-delimited token before it (e.g. `XCL08`).
  - In files without that suffix (e.g. Maccor `..._0p05C_ZQ3.txt`), the cell ID is the last token before the extension (`ZQ3`).
  - Valid pattern: 1–4 uppercase letters followed by digits (`^[A-Z]{1,4}\d+$`). If the last token does not match, leave `cell_id` empty.
  - Like the batch, it is a filename suggestion: AMBER until confirmed. It is the second (and last) allowed exception to the "never interpret filenames" rule.
- **Channel (potentiostat hardware):** From header ("Run on channel : N") and the `C{nn}` in the EC-Lab suffix. Stored separately as `channel` (e.g. `4` or `47`). Never confuse channel with cell ID.

An **experiment** groups datasets that belong to the same physical cell run. Stored in the catalog (table `experiments`) with fields:
- `experiment_id`: unique sequential internal ID matching `EXP-xxxx` (e.g. `EXP-0001`, `EXP-0002`).
- `notebook_id`: optional, user-entered free text field linking the experiment to handwritten lab notes.
  - Belongs to the experiment, not to individual datasets; all member files share it.
  - Different from the internal `EXP-xxxx` ID, the batch and the `cell_id` (cells are reused; each physical run gets its own `notebook_id`).
  - Warns (does not block) if the same `notebook_id` is already used by another experiment.
  - Searchable and filterable in the catalog.
  - When present, it leads the display name: `"{notebook_id} · {batch} · {cell_id} · {start date}"`.
  - Never overwritten by reprocess (user data).
- `name`: editable display name, defaulting to `"{notebook_id} · {batch} · {cell_id} · {start date YYYY-MM-DD}"` (omitting missing parts, e.g. `B24 · XCL08 · 2026-09-22`).
- `base_name`: the full original shared filename base stored in metadata.
- `batch`: optional string (e.g. `B24`).
- `batch_source`: `"filename"` or `"user"`.
- `batch_confirmed`: boolean (`false` = AMBER suggestion, `true` = confirmed).
- `cell_id`: optional string (e.g. `XCL08`).
- `cell_id_source`: `"filename"` or `"user"`.
- `cell_id_confirmed`: boolean (`false` = AMBER suggestion, `true` = confirmed).
- `channel`: optional int or string (e.g. `4`).
- `merged_dataset_id`: the combined cycling dataset, if any.
- `link_confidence`: float 0–1.
- `is_ambiguous`: boolean.
- `notes`: user notes.

**Gap threshold & experiment separation:**
Configurable gap threshold (default 48 h). If files share the same base name but their start timestamps are separated by more than the threshold, they are not split automatically: they are kept in the candidate experiment, marked as **ambiguous**, and surfaced to the user for confirmation.

**Membership:** Membership lives only in the `experiment_members` table (`experiment_id`, `dataset_id`, `sequence_order`) as the single source of truth. A dataset belongs to at most one experiment.

#### 6.5.2 Auto-linking (confidence score)
Linking uses a **composite confidence score** from several cues — never a single one:

| Cue | Weight | Description |
|-----|--------|-------------|
| **Absolute time** | Strongest | File start datetime (from header) + relative time. Members of one experiment interleave in time without overlapping. |
| **Filename pattern** | Strong | Same base name, sequential technique index, same channel. EC-Lab linked-technique naming: `{base}__{NN}_{TECHNIQUE}_{CHANNEL}.{ext}` (e.g. `…XCL08__01_OCV_C04.mpr`, `…XCL08__02_PEIS_C04.mpr`, `…XCL08__03_MB_C04.txt`). |
| **Same channel** | Medium | Same potentiostat channel identifier (e.g. `C04`). |
| **Same cell metadata** | Medium | Matching mass, sample name, comments in file headers. |
| **Complementary current sign** | Supporting | One file contains only charge half-cycles, another only discharge — together they form complete cycles. |

#### 6.5.3 Merging
- **Tolerate missing members and time gaps:** Experiments must tolerate missing members and time gaps. For example, an OCV file (e.g. 16 h) may not be imported, so the timeline starts at ~16.5 h. A valid experiment does not need to start at t = 0.
- **Time handling:** Before merging, detect per file whether the relative time column restarts near 0 or is already continuous from experiment start (e.g. the MB `.txt` sample starts at ~16.5 h). Only add the file start datetime when needed, so time is never double-counted. Add a test for both cases.
- Build a **combined cycling dataset** by collecting all cycling half-cycles from the experiment's member datasets and ordering them by absolute time.
- Run normal segmentation (Section 6.3) on the merged timeline to assign `half_cycle`, `cycle`, `capacity_Ah`, `energy_Wh`, `c_rate`.
- The merged dataset is a new dataset entry that references its source datasets via `experiment_members`. The source datasets remain unchanged in the catalog.
- If a source dataset is reprocessed, the merged dataset is re-merged automatically.

#### 6.5.4 Linking behavior
- **High confidence:** link automatically and notify the user (non-modal banner: *"Linked 3 files into experiment '{name}'."*).
- **Ambiguous** (several candidate matches or low confidence): show the proposed grouping in the import dialog and let the user confirm or reassign. **Never merge silently when ambiguous.**
- The user can **manually link or unlink** datasets at any time via the catalog UI.

#### 6.5.5 PEIS and OCV files in experiments
PEIS and OCV files are imported and attached to the experiment with their absolute time, so a future EIS phase can associate each spectrum with its cycle position and state (after charge / after discharge), and OCV rest periods are documented. **No OCV analysis in the MVP** — only import, time-stamp, and attachment to the experiment.

*(Superseded for PEIS by Phases 9a–9c.)* PEIS spectra now get Nyquist, Bode, Lin-KK and DRT analysis. Each spectrum is placed on the experiment timeline by its absolute start time and labelled from the current sign of the last completed half-cycle: `Before cycling`, `After discharge N`, `After charge N` (+ ` · E V`) (Phase 9b.1, `ui/eis_labels.py`). Gaps in step numbering stay normal (GEMINI.md rule 17).

---

## 7. Input formats and detection

### 7.1 Detection pipeline (`detect.py`)
1. **Format/Instrument detection:** Both BioLogic headerless exports and Maccor exports use the `.txt` extension. Format detection must be based on content signatures (column names, current sign convention, header structure), never on file extension alone:
   - `.mpr` → BioLogic binary (galvani signature).
   - `.mpt` or text starting with the EC-Lab header marker (`Nb header lines`) → BioLogic text (`biologic_mpt`).
   - Headerless `.txt` matching BioLogic column conventions (`time/s`, `Ewe/V`, `I/mA`, `ox/red`, etc.) → BioLogic text (`biologic_txt`).
   - Text with Maccor-style header/columns (e.g. `Rec#`, `Cycle`, `Step`, `TestTime`, `Amps`, `Volts`, `State`) → Maccor (`maccor_txt`).
   - Anything else tabular → generic.
   *(Acceptance test in Phase 1b: each `.txt` sample in `tests/data/` is classified as the correct instrument.)*
2. **Technique detection:** By content:
   - Frequency column present → `eis`.
   - Linear potential sweep with direction reversals and no constant-current steps → `cv`.
   - Near-zero current with no applied steps → `ocv`.
   - Constant-current segments with alternating sign (or constant current half-cycles) → `cycling`.
3. If confidence is low, **ask the user** in the import dialog. Never silently guess.

Every parser returns: `(timeseries_df, metadata_dict, warnings_list)`.

### 7.2 BioLogic `.mpt` (text export)
- Header declares its own length (a line like `Nb header lines : N`). Use it; do not hard-code.
- Typical columns: `time/s`, `Ewe/V`, `I/mA` or `<I>/mA`, `(Q-Qo)/mA.h`, `cycle number`, `ox/red`, `mode`, `Ns`. Match column names flexibly; tolerate variants.
- **Encoding:** usually Windows-1252/Latin-1, not UTF-8.
- **Decimal separator:** may be a comma when exported on a PC with German/European locale. Detect and handle.
- **Mass and header metadata:** look for header lines mentioning the mass of active material / characteristic mass (with units). If found → `mass_source = file`, `mass_confirmed = false`. If zero or unparseable → treat as missing (`mass_source = none`).
  - Also extract battery capacity (`nominal_capacity_mAh`, `nominal_capacity_source = file`, `nominal_capacity_confirmed = false`). If missing → `nominal_capacity_source = none`.
  - Store other parsed header values (molecular weight, electrons transferred, etc.) in `header_extra` (dict). Missing fields must not cause errors.
  - If the EC-Lab header contains programmed C-rate settings, parse them into `header_extra` and use them to cross-check computed values; add a parser warning if they differ by more than 10%.
- Validate everything against the sample files in `tests/data/`.

### 7.3 BioLogic `.mpr` (binary)
- Read with `galvani`.
- If the mass cannot be extracted, set `mass_source = none` and add a warning. Do not reverse-engineer undocumented binary fields in the MVP.

### 7.4 Maccor `.txt`
- **Metadata header:** Tab-delimited key-value header (e.g. `Name:`, `Channel:`, `Tester`, `Procedure`, `Description`, `Started`, `SCap`, `C Rate`, `Ch. max. V`, `DisCh. min. V`, `Ch. max. I`, `DisCh. max. I`, `Comment:`).
  - Comments and filenames are stored verbatim in `header_extra["comment"]` and `header_extra["filename"]` and are NEVER interpreted: no mass, composite mass or any other value is extracted from them (exceptions since Phase 11g: composition, state, cycle and a `0p05C` token read as file metadata, see `docs/phase_11_xrd_design.md` section 11g).
  - Active mass: no dedicated instrument field exists in the Maccor export → `mass_source = "none"`, field is RED unless sample provides it.
  - Maccor "C Rate" (e.g. 0.001914 → 1.914 mAh) is the instrument's C-rate basis; use it for `c_rate` and store it as `c_rate_basis_mAh` with source `"instrument"`. Never mix it with any other capacity field.
  - Maccor header field "SCap" (0.002000): meaning is unconfirmed (may be nominal capacity in Ah or active mass in grams); store it as `header_extra["SCap"]` with an "unconfirmed" note, and do not use it for mass or capacity until confirmed.
  - Procedure limits: extract `Ch. max. V`, `DisCh. min. V`, `Ch. max. I`, `DisCh. max. I` into `header_extra`.
- **Table structure & Units row:**
  - Header row with column names (`Rec`, `Time`, `Voltage`, `Current` or variants like `Rec#`, `Cycle`, `Step`, `TestTime`, `Amps`, `Volts`, `State`).
  - Followed optionally by a **units row** (e.g. `[h]`, `[V]`, `[A]`), which must be detected and stripped from data rows.
- **Columns & Variants:**
  - *Minimal export (observed in sample):* 4 columns (`Rec`, `Time`, `Voltage`, `Current`). No `State`, `Cycle`, `Step`, `Amp-hr`, or `Watt-hr` columns.
  - *Full export:* columns include `Cycle`, `Step`, `State` (C/D/R), `Amp-hr`, `Watt-hr`.
- **Time format:** `Time` may be decimal hours (`[h]`, convert to SI seconds `time_s = Time * 3600`) or in `d hh:mm:ss` format.
- **Numbers & Separators:** Standard decimal `.` (dot); tolerate thousands separators if present in other templates.
- **Current sign convention & Turnaround Detection:**
  - When `State` column is present: use state (`C` → positive, `D` → negative, `R` → 0).
  - When `State` column is absent and current is strictly positive magnitude:
    - Primary signal: voltage reaching the procedure limits read from the header (`Ch. max V`, `DisCh. min V`, within a small tolerance), plus the IR jump at reversal.
    - Fallback: peak/valley detection (local extremum) plus the IR jump at reversal.
    - When the fallback or voltage-based sign inference is used, add the parser warning: *"Charge/discharge inferred from voltage; re-export with State column for reliable results."*
- **Capacity:** Derived from current and time per Section 6.1 (`∫|I|dt`); if the export contains an `Amp-hr` column, keep it as `instrument_capacity_Ah` for cross-checking. For exports without an instrument capacity column, comparison of `∫|I|dt` against `I·Δt` is self-consistency only.

### 7.5 Generic CSV/TXT (column mapper)
- Sniff delimiter (`,` `;` tab), decimal separator and header row.
- Show a preview (first 20 rows) and let the user map columns to canonical fields, with a unit selector per column (e.g. mA vs A, h vs s).
- Let the user choose the current sign convention (signed, or magnitude + state column).
- Save the mapping as a named **mapping profile** and auto-suggest it next time a file with the same column set appears.
- This covers Neware, Arbin and any other exported table.

---

## 8. Storage and catalog

### 8.1 Project file
- One DuckDB file per project, extension `.batdb`.
- Menu actions: **New project**, **Open project**, **Save a copy as…**
- The file is self-contained and portable: copying it to another PC and opening it in the app must restore everything.
- Store a `schema_version`; include a migration mechanism from day one.
- **DuckDB file safety:**
  - Always `CHECKPOINT` on close so no `.wal` file is left behind.
  - On open, if a leftover `.wal` exists, recover and warn: *"Recovered leftover write-ahead log (.wal). Project was saved cleanly."*
  - If the file is already open or locked by another process, show: *"This project is already open in another window or is locked by another program (e.g. sync)."*

### 8.2 Tables
- `app_meta`: key-value store (`schema_version`, `kabal_version`, `created_at`, `updated_at`, `next_experiment_seq`).
- `raw_files`: `file_hash` (PK, SHA-256), `filename`, `filesize_bytes`, `file_blob` (raw bytes blob for lossless reprocessing), `imported_at`.
- `batches`: `batch_id` (PK), `name`, `description`, `created_at`, `updated_at`.
- `samples`: `sample_id` (PK), `name`, `cell_role` (`active`/`control`), `composite_mass_g`, `active_fraction`, `area_cm2`, `tags`, `notes`, `created_at`, `updated_at`.
- `experiments`: `experiment_id` (PK, sequential `EXP-0001`, `EXP-0002`), `notebook_id` (optional free text lab notebook reference), `name` (editable display name), `base_name`, `batch`, `batch_source`, `batch_confirmed`, `cell_id`, `cell_id_source`, `cell_id_confirmed`, `channel`, `merged_dataset_id`, `link_confidence`, `is_ambiguous`, `notes`, `created_at`, `updated_at`.
- `experiment_members`: single source of truth for dataset membership: `experiment_id`, `dataset_id`, `sequence_order`, `is_canonical`, `is_duplicate`, `duplicate_of_id`, `linking_score`, `score_breakdown_json`. `PRIMARY KEY (experiment_id, dataset_id)`.
- `datasets`: metadata entity (`dataset_id` PK), `name`, `technique`, `instrument`, `source_filename`, `file_hash`, `sample_id`, `batch_id`, `mass_type`, `composite_mass_g`, `active_fraction`, `active_mass_g`, `mass_source`, `mass_confirmed`, `theoretical_capacity_mAh_g`, `theoretical_capacity_source`, `theoretical_capacity_confirmed`, `nominal_capacity_mAh`, `nominal_capacity_source`, `nominal_capacity_confirmed`, `area_cm2`, `first_half_cycle`, `header_extra_json`, `parser_warnings_json`, `is_merged` (boolean).
- `timeseries`: keyed by `(dataset_id, row_index)` with index on `dataset_id` (EC-Lab can record repeated timestamps). Stores `time_s`, `voltage_V`, `current_A`, `step_index`, `half_cycle`, `cycle`, `capacity_Ah`, `energy_Wh`, `step_type`, `c_rate`, `instrument_capacity_Ah`.
  - **Storage size optimization:** Datasets flagged as duplicates store metadata and raw file only; no timeseries rows (reprocessed on demand).
  - **Merged cycling dataset cache:** Stored as derived data (`is_merged = true`); rebuilt automatically whenever member datasets change or are reprocessed, notifying the user.
- `eis_spectra`, `eis_points`, `drt_results`, `drt_track_names`: EIS spectra and points (Phase 9a), the DRT cache (`drt_results`, schema v8, Phase 9b.1) and the user's DRT track names per experiment (`drt_track_names`, schema v9, Phase 9b.2).
- `dashboards`, `dashboard_panels`: dashboards and the PlotSpec of every panel (Phase 10, schema v10).
- `xrd_scans`, `xrd_points`, `xrd_references`: XRD scans (batch / sample, type, optional experiment link, potential, timestamp, radiation and its source, stored processing parameters), their points (2θ, intensity, optional esd) and the project's phase library (CIF text or peak list) (Phase 11, schema v11; see `docs/phase_11_xrd_design.md`).
- `batches.reference_electrode` (the default reference electrode of a batch) and `reference_offsets` (offsets in V vs Li+/Li of user-defined references) (schema v12; the upgrade from v11 is a real migration with the automatic backup).
- `experiments.composition`, `composition_source`, `composition_confirmed`, `filename_c_rate` and `xrd_scans.composition` (schema v13, Phase 11g): the composition text read from the file name (or typed), amber until confirmed. Phase 12 (rate capability) takes schema v14 and v15, and Phase 8d moves to v16 (reviews 2026-11-04 and 2026-11-06). Schema v16 (Phase 8d, built 2026-11-09): `figure_templates` (the project's figure style templates: id, name, template_version, template_json; the five built-in presets are code, not rows) and `figures` (composed figures, created empty for step F4); the project default template id is `app_meta.figure_default_template`. Phase 12a stores the EC-Lab protocol of a data file in `datasets.header_extra_json` (`ec_lab_protocol`) and derives rate steps on read: no schema change. Schema v14 (Phase 12): `batches.formulation_json` (default electrode formulation: a list of components, each with name, role — CAM, conductive additive, binder, solid electrolyte, other — and wt%; template name; confirmed flag) and `experiments.formulation_json` (per-experiment override, empty = inherit the batch's). Formulation templates are project metadata (`app_meta.formulation_templates`). Schema v15 (Phase 12e): `experiments.active_fraction` and `samples.active_fraction` are removed (a value other than 1.0 becomes an unconfirmed own formulation `CAM x % · rest (old active fraction)` unless the formulation in use already has that CAM share; every old value is archived in `app_meta.migrated_active_fraction_v15`); `experiments.rate_settings_json` holds the user's rate-series decisions (formation confirmed / rejected, cycles excluded from the step means, exclude the first cycle of each step). A CAM mass derived from the composite mass × the CAM share is used as an amber active mass when none is stored (never written).
- `xps_acquisitions`, `xps_regions`, `xps_points` (schema v17, Phase 14a): XPS acquisitions (PHI MultiPak `.spe`; batch / composition / state / potential read from the stage-position name, amber until confirmed; optional experiment link; the stored calibration choice; the original file bytes in `file_blob`), their regions and points (binding energy as stored, counts per second, per cycle). See `docs/phase_14_xps_design.md`.
- `mapping_profiles`: reserved for the deferred generic importer (`profile_id`, `name`, `format_json`, `created_at`).

### 8.3 Catalog operations
- Batch import via multi-file picker and drag & drop, with a progress bar. Processing must not freeze the UI.
- Duplicate detection by `file_hash`: warn and offer *skip* or *import anyway*.
- Duplicate detection by values: non-canonical duplicate representations flagged, linked to canonical member, excluded from timeseries storage and merged timeline.
- Rename, delete (with confirmation flag: `confirm=True`), edit metadata, assign to a sample/batch, link/unlink experiments, add tags.
- **Reprocess:** re-run the parser on the stored raw file blob (useful after parser updates or bug fixes).
  - **User edit preservation:** only fields whose `*_source` is `"file"` or `"none"` are refreshed from the raw file. Fields entered or confirmed by the user (`mass`, `area`, `theoretical_capacity`, names, `batch`, `cell_id`, links, `cell_role`, `notebook_id`) are NEVER overwritten.
- Search and filter by name, tag, technique, sample, instrument, batch, cell ID, notebook ID.
- Export a dataset's canonical time series and derived tables to CSV.

---

## 9. Analyses

All analysis functions live in `core/analysis/`, are pure functions, and are unit-tested.

### 9.1 Charge/discharge profiles
- **Nominal:** voltage (V) vs capacity (mAh).
- **Specific:** voltage vs mAh/g (requires active mass).
- **Areal:** voltage vs mAh/cm² (requires area).
- **Control cells (`cell_role = "control"`):** Cells containing no active material (e.g. CNF + electrolyte only, to measure electrolyte degradation). Default capacity display is absolute (mAh) or areal (mAh/cm²). Specific capacity is allowed only with an explicitly chosen reference mass, clearly labeled in axes and legends (e.g. "mAh/g (per composite mass)"). Show an info banner: *"Control cell — no active material."*
- Capacity resets at each half-cycle (from 6.1).
- **Cycle selector:** explicit list (`1, 2, 5, 10`), ranges (`1-10`), "every Nth", first/last.
- Show charge, discharge, or both.
- **Single dataset:** color by cycle with a sequential gradient (e.g. viridis) and a colorbar.
- **Multiple datasets:** color by dataset; cycles distinguished by line style or opacity; clear legend.

### 9.2 dQ/dV
Computed per half-cycle on **constant-current segments only** (exclude rests and CV steps).

Algorithm:
1. Take `(voltage_V, capacity_Ah)` for the half-cycle.
2. Enforce monotonic voltage: sort by voltage and average points with duplicate voltages. Drop the first seconds of the half-cycle if needed to remove the IR jump **[ASSUMPTION: configurable, default 0 s]**.
3. Interpolate capacity onto a **uniform voltage grid** with step ΔV (default 1 mV, adjustable 0.5–10 mV).
4. Differentiate with `numpy.gradient`.
5. Smooth with Savitzky–Golay (`scipy.signal.savgol_filter`); window (odd, default 11 points) and polynomial order (default 3) adjustable in the UI. Allow smoothing = off.
6. Sign convention: discharge dQ/dV plotted as **negative** by default (common in literature); toggle to show absolute values.

Units: nominal mAh/V; specific mAh g⁻¹ V⁻¹ (requires mass).
Cycle selection and multi-dataset overlay follow the same rules as 9.1.

**dQ/dV settings (Phase 10.5b).** The grid step ΔV (default 1 mV, 0.5–10 mV), the smoothing window (mV, default 10) and the polynomial order (default 3) are **one value per project**: the Experiment dQ/dV card and its expanded view, the Compare view and the Properties panel show and edit the same three numbers, they are saved with the project (`app_meta`, kept by Compact) and defined once in `core/analysis/dqdv.py`. A dashboard panel keeps its own values in its PlotSpec; while a panel is edited its values are shown in the views without replacing the project's.
Handle edge cases: half-cycles with fewer points than the smoothing window (skip with a warning), incomplete last cycle, flat plateaus.

### 9.3 Efficiency and cycle summary
Build a per-cycle summary table: `cycle`, `c_rate`, `Q_charge`, `Q_discharge`, `E_charge`, `E_discharge`, `CE`, `EE`, `retention`.

- **C-rate display:** `c_rate` is displayed as the nearest common fraction label (e.g. "C/20", "C/10", "C/5", "1C", "2C").
- **Coulombic efficiency** (depends on `first_half_cycle`):
  - Starts with charge: `CE = Q_discharge / Q_charge` (same cycle).
  - Starts with discharge: `CE = Q_charge / Q_discharge` (same cycle).
- **Energy efficiency:** same logic with energies.
- **Capacity retention:** `Q_n / Q_ref × 100 %`, where the reference cycle is user-selectable (default: cycle 1) **[ASSUMPTION]**.
- Plot: charge and discharge capacity vs cycle (left axis), CE in % (right axis). Retention as a separate plot.
- Incomplete cycles (missing one half) get CE = NaN and are marked in the table.
- Summary table exportable to CSV.

---

## 10. Requirements and warnings system

Every plot declares its requirements. Before rendering, `core/requirements.py` returns one of:
- **READY** — plot is shown.
- **INFO** — plot is shown with a neutral/blue informational banner (e.g. *"Control cell — no active material"*).
- **WARNING** — plot is shown with a yellow banner (e.g. unconfirmed mass).
- **BLOCKED** — plot is **not** shown. A panel explains what is missing and offers a direct action button.

| Plot | Requires | If missing |
|---|---|---|
| Nominal profile | time, voltage, current | BLOCKED: *"File has no usable voltage/current data."* |
| Specific profile | + active mass | BLOCKED: *"Active mass not found in this file. [Enter mass]"* |
| Areal profile | + area | BLOCKED: *"Electrode area unknown. [Enter area]"* |
| dQ/dV nominal | ≥ 1 complete CC half-cycle | BLOCKED if none |
| dQ/dV specific | + active mass | BLOCKED with *[Enter mass]* |
| Coulombic efficiency | ≥ 1 complete cycle | BLOCKED: *"No complete cycle found."* |
| Energy efficiency | + voltage and current over time | BLOCKED if not integrable |
| Any plot using mass read from file | `mass_confirmed = true` | WARNING: *"Mass read from file header ({value}) — please confirm. [Confirm] [Edit]"* |
| Any specific plot with theoretical capacity | specific capacity $\le 1.20 \times \text{theoretical}$ | WARNING: *"Specific capacity exceeds theoretical by X % — check mass, voltage window and reaction mechanism."* (triggered when theoretical capacity is known and specific capacity exceeds it by > 20 %) |
| Specific profile (control cell) | explicitly selected reference mass | BLOCKED: *"Control cell has no active material. Select reference mass (e.g. composite mass) to display specific capacity."* |
| Any plot for control cell | `cell_role = "control"` | INFO: *"Control cell — no active material."* |

Additional rules:
- When several datasets are selected and only some meet the requirements, plot those and list the excluded ones with the reason.
- The mass value and its source are always visible next to any specific plot.
- Once the user enters or confirms a missing value, affected plots update immediately.

---

## 11. User interface (English)

### 11.1 Layout
> **Superseded (Phase 8 / 9c) — the layout below is the original MVP plan; the current layout is described in 11.1.1.** The tab bar `Profiles · dQ/dV · Efficiency · Data` and the single right-hand Parameters panel no longer describe the Experiment and Compare views.

- **Left sidebar — Catalog:** search box, filters (technique, tag, sample, experiment), dataset list with checkboxes for selection (datasets with missing required fields show a ⚠ icon with hover tooltip), import button, project menu. **Experiment display:** show the merged dataset by default; its source datasets appear collapsed under the experiment, so the same data cannot be selected twice by accident. Allows manual linking/unlinking of datasets to experiments.
- **Main area — Tabs:** `Profiles` · `dQ/dV` · `Efficiency` · `Data` (raw table preview + summary table).
- **Right panel — Parameters:** context-sensitive controls for the active tab (cycle selector, units, smoothing, ΔV, reference cycle, charge/discharge toggles).
- **Warning banners** appear above the plot area.

### 11.1.1 Current layout (as built; Phases 8–9c)
- **Library (left, collapsible):** the catalog as in 11.1. **Mode switch:** `Experiment` · `Compare` (Phase 8c) · `Dashboard` (Phase 10).
- **Experiment mode** (one experiment): a grid of plot cards with a Properties panel (Phase 8): row 1 *Voltage profile* and *dQ/dV*; row 2 *Capacity & efficiency* and *Retention vs cycle 1*; row 3 (only when the experiment has EIS spectra, Phase 9c) the **EIS card at half the row width**. The right half of that row stays empty (reserved for a future CV card, `DESIGN_BACKLOG.md` section 9). Every card has an Expand button (full-screen overlay, Esc closes).
- **EIS card (Phase 9c, selection changed in Phase 9b.3):** only the Nyquist plot, a line saying what is shown, Expand and one status line (below). The card has **no spectrum selector of its own**: it follows the view's Cycles and Direction controls — Cycles One / Pick N shows the spectra adjacent to those cycles (*After discharge N* and / or *After charge N*), Direction Discharge / Charge keeps one kind, Both keeps both, Cycles All shows every spectrum including *Before cycling* (for example `3 spectra · after discharge · cycles 1–3`). The status line is `KK: N of M pass (t %) · DRT: not computed | computed (cached)`; clicking `KK` or `DRT` opens the workspace on that tab.
- **Spectrum filter (Phase 9b.3, `core/analysis/eis_select.py`):** the workspace has one filter shared by every tab (Nyquist, Bode, KK, DRT with Overlay, Cascade, Heatmap and Peak tracking): `All | Before cycling | After discharge | After charge | Potential window` (E_dc target ± tolerance in V, with `N spectra match`). The filter is applied first, then the workspace's All / One / Pick selection picks from the filtered list. The filter is saved with the project (`app_meta`: `eis_filter_mode`, `eis_filter_target_V`, `eis_filter_tol_V`). The workspace opens initialised from the card's state (Direction → filter, Cycles → Pick) when Cycles / Direction changed since it was last opened; the first open keeps the saved filter while the card is at Cycles All / Direction Both.
- **EIS workspace (Phase 9c, `ui/eis_workspace.py`):** full-screen overlay with tabs `Nyquist | Bode | KK | DRT` (the last tab is remembered for the session) and a left side panel: shared controls (spectra, Lin-KK threshold and "Exclude KK-flagged points", Area Ω·cm², Real-size) plus the section of the active tab — Nyquist: Equal axes, Exclude Z′<0, Max Z′, Markers, Label on, Save defaults (Phase 9a); Bode: none; KK: fit type, c, series C0 Auto/On/Off with evidence, residuals (Phase 9b.1); DRT: Compute DRT, λ selection (GCV + tolerance default, Manual), Same λ, Sensitivity (one spectrum only), Peaks, criterion plot, details table, exports (Phase 9b.1). The plot is a square sized to the available space. The Experiment view holds the single source of truth for all EIS state; the card and every tab only display and change it.
- **DRT evolution views (Phase 9b.2, `docs/phase_9b2_design.md`; display options Phase 9b.3, section 10 of that document):** the DRT tab has a view selector `Overlay | Cascade | Heatmap | Peak tracking`. Cascade: stacked curves, earliest at the bottom, labelled with the spectrum labels. Heatmap: discharge over charge, one column per spectrum (no interpolation between spectra), log τ with an f_c axis, requires the same λ for all spectra. Peak tracking: peaks linked across spectra by τ proximity (±0.25 decade, gap tolerance 1), τ and R against cycle per track, faded tracks (single spectrum, or robust share up to 50 %) never hidden, user names per experiment (table `drt_track_names`, schema v9), CSV export per experiment or per track. Compare "One plot" > DRT offers the same views (panels per experiment; tracks matched by name).
- **Max Z′ with Equal axes (Phase 9c review):** both axis ranges are computed in Python from the measured plot-area pixel size (`PlotSizeProbe`, event-driven), so the zoom really ends at Max Z′ at 1:1 Ω/px.
- **Compare mode (Phase 10):** one plot area laid out like the expanded Experiment plot: a side panel (the compared experiments as chips, then cycles, direction, units, plot type, shape and the ☆ button) next to the plot. Plot types Profile · dQ/dV · Capacity & CE · Retention, and for experiments with EIS also Nyquist · Bode · DRT overlays (Phase 9c; DRT uses one λ for all spectra; KK stays per experiment). The former four-plot Compare Dashboard and the `One plot | Dashboard` toggle were removed when Dashboard v1 replaced them.
- **Dashboard mode (Phase 10, `docs/phase_10_dashboard_design.md`):** a dashboard is a flow grid of panels, each a saved PlotSpec recipe recomputed on open. ☆ on a plot card (Experiment, Compare and their expanded views) always opens the *Add to dashboard* dialog (existing or new dashboard, optional title, size). A panel has *Expand* (full screen, Esc closes, ‹ › and the arrow keys move between panels), *Edit* (opens the expanded view of the plot it came from with an *Update panel / Cancel* box) and a size menu; the toolbar has *Present* (browser full screen, one panel per screen, ← / → to move, Esc to exit).

### 11.1.2 XRD as a technique (Phase 11b; replaces the XRD mode of Phase 11)
XRD is **not** a separate mode: it is one more technique of an experiment or sample, like cycling and EIS. Import data accepts XRD files (STOE `.raw`, ASCII `.xy` `.dat` `.xye`, PANalytical `.xrdml`), recognised by content; batch, cell, date and a potential written with the "p" decimal (`2p4V` = 2.4 V) are read from the filename and shown amber until confirmed; a scan is attached to the experiment with the same batch and cell or becomes a sample-only entry (precursor, pristine). The Library shows technique tags (GCPL, EIS, CV, OCV, XRD) and a multi-select Technique dropdown. The Experiment view has an XRD card (only when the experiment has XRD) whose Expand opens a workspace with Pattern, Baseline, Peaks and Phases; Compare offers XRD overlay, cascade (optional reference sticks), ex-situ XRD at selected states of charge and a heatmap vs potential (normalisation required, intensities relative); the Dashboard holds all of them and Edit returns to the view of origin. Peak detection keeps a peak only if its height above the baseline exceeds k x sqrt(raw counts), k = 3 by default. See `docs/phase_11_xrd_design.md` (Phase 11b).

**Phase evolution (Compare, consolidation run).** For each chosen phase (a CIF, a peak list or a measured scan) the figure follows its strongest reflections (up to three, at least 20 % of the strongest in the scanned range; the one detected in most scans is kept for the whole series). In every scan the peaks are detected on the chosen data version (prominence 2 %, minimum distance 0.2 °, counting-statistics test k = 3), the ones within ±window/2 of a calculated 2θ are fitted with a pseudo-Voigt, and the fitted area (with its 1σ as error bar) is the amount of that phase. A reflection with no peak that passed the counting test is **not detected**: area 0, drawn as a hollow marker, never a negative or noise-derived area. If a reflection of another phase lies within one FWHM of the fitted peak, the point is **overlapped with &lt;phase&gt;**: no area is assigned (a cross at 0, the line is broken). Each phase is normalised to its largest positive area (0–1; or to its first detection, or left in counts · °). Points are joined in the order of measurement (acquisition time when every scan has one, else the order chosen), the horizontal axis is the potential (or time / scan index), ▲ / ▼ mark charge / discharge legs inferred from the potentials, and Miller indices are written `{hkl}`.

**Difference (Compare, consolidation run).** One stacked pair per scan: the scan and the reference overlaid (both on the same scale: a shared normalisation, else each divided by its maximum) above their difference with a zero line; all overlays share one y range and all differences one symmetric range. Optional 2θ alignment shifts the scan by the cross-correlation with the reference (search limit ±1 °, the shift is written in the label); optional Savitzky–Golay smoothing of the difference only. A reference from another experiment / sample than the scan gets a warning.

**Measured references.** A measured reference (a scan used like a phase) is read from the data version chosen for that scan in the comparison (a saved processed pattern, or the counts as measured) when it is one of the compared scans, else from its active processing; peaks use the Peaks tab starting settings (2 %, 0.2 °, k = 3), because peak settings are not stored per scan. "vs state of charge" honours the sticks / pattern toggle like the cascade.

**Known limitations and items still to verify (XRD).** Not yet verified against real data: Mo `.raw` files, the STOE header fields beyond those read in the samples at hand, the `0.3062` float, a real operando series (scans taken during cycling, with clocks of the two instruments agreeing), and CIF intensities beyond Si (the intensity model has no anomalous dispersion, preferred orientation or absorption: good for ranking, not for refinement). Peak detection settings are not persisted per scan. The leg of a scan (charge / discharge) is inferred from the potentials only for scans measured during cycling; for ex-situ scans it is the state the user sets (Compare → Phase evolution → "Scan state"), otherwise unknown. Potential axes can be shown against each experiment's reference electrode or all against Li+/Li (header toggle; offsets known: Li-In = +0.62 V; a reference without a known offset is not converted); the reference is set per experiment or as a batch default. Cycling comparisons of experiments with different references are not converted (the title stays "Voltage (V)"). Overlap detection looks at calculated positions of the other phases' reflections (at least 10 % of their strongest), so a phase absent from the library cannot be flagged.

### 11.2 Plot behavior
- Axes auto-scale to the selected data; the user can zoom, pan and toggle traces in the legend.
- Performance rule: **compute with full resolution, draw with what the screen needs.** Use `Scattergl` and downsample for display (e.g. LTTB) when a trace exceeds ~5,000 points. Calculations never use downsampled data.
- One consistent visual theme across all plots: clean white background, readable fonts, inward ticks, no gridlines by default (toggleable).
- Export: PNG (300 dpi) and SVG, with user-set width/height.

### 11.3 Import dialog
- Lists the selected files with detected instrument, technique, confidence, mass found (yes/no) and warnings. Shows proposed experiment auto-linkings for review/confirmation or manual reassignment.
- The user can correct the technique, assign a sample, review experiment links, and enter mass/area before confirming.

### 11.4 Field status in metadata editors
Applies to all metadata editors (import dialog and dataset metadata panel):
- **RED border + red label:** field is missing and required by at least one analysis.
- **AMBER border:** value read from file but not confirmed by the user.
- **Normal:** confirmed or entered by the user.
- **Catalog list indicator:** show a ⚠ icon next to any dataset with at least one RED field. Hovering the icon shows a tooltip listing the missing fields.
- **Accessibility:** colors must also be distinguishable without color alone (icon + text label).

### 11.5 Visual design system ("Clean laboratory")
Philosophy: neutral, minimalist, light mode. Plots on screen look exactly like publication figures (white background).

1. **UI palette (light only for MVP):**
   - Canvas & background: warm neutral whites and greys (`#fbfbfc`, `#f4f4f5`).
   - Surfaces: pure white (`#ffffff`).
   - Borders: subtle warm grey (`#e4e4e7`, 1px solid, 6px radius).
   - Restrained accent: single ink blue (`#1f3a5f`, hover `#152740`) for active tabs, primary buttons, and highlights.
   - Status colors: red (`#dc2626` = missing required), amber (`#d97706` = unconfirmed), green (`#16a34a` = confirmed). Status colors are used **ONLY** for status badges and banners, never for data series.
2. **Typography:**
   - UI text: **IBM Plex Sans** (Google Fonts with system fallback: Inter, -apple-system, sans-serif).
   - Numeric data: **IBM Plex Mono** (Google Fonts with system fallback: "SF Mono", Menlo, Consolas, monospace) for all numeric values (masses, capacities, voltages, C-rates, IDs, hashes).
3. **Components:**
   - Cards: flat cards with 1px borders (`#e4e4e7`), small radius (6px), generous whitespace, no drop shadows.
   - Tables: right-aligned monospace numeric data, sticky headers, subtle zebra striping.
   - Banners: left accent border (4px solid), clean light background, accessible icon + text.
4. **Plot style (publication standard on screen AND on export):**
   - Background: white (`#ffffff`).
   - Spines & axes: black axes with a full box (mirrored axes enclosing the plot area).
   - Ticks: inward ticks with minor ticks enabled, zero outward tick overhang.
   - Gridlines: none by default (toggle available).
   - Fonts: Arial / Helvetica in plots; axis labels 12 pt, tick labels 10 pt, legends 9 pt.
   - Line width: ~1.5 pt.
   - Single dataset, multiple cycles: sequential colormap (`viridis`) by cycle number with a colorbar. Charge and discharge of the same cycle share the **SAME color** (literature convention); optional dashed line for discharge. **Never use red/green to distinguish charge and discharge.**
   - Multiple datasets: Okabe-Ito colorblind-safe palette (`#0072B2`, `#D55E00`, `#009E73`, `#E69F00`, `#56B4E9`, `#CC79A7`, `#F0E442`, `#000000`).
   - Export: SVG and PNG at 600 DPI, always white background.

### 11.6 Figure Styles & Figure Composer (Phase 8d)

#### 11.6.1 Figure Styles (Color and Look Themes)
> **Decision 2026-11-07 (see `docs/phase_8d_figures_design.md`, section 4.4):** no journal names. The built-in presets are exactly
> **`Single column (8.5 cm)`** (today's look, the default), **`Double column (17.5 cm)`** (same look), **`Slide 16:9`** and **`Origin-like`**
> (the "Origin classic" values below); users create their own. The list below is the earlier sketch, kept for its values.

Figure styles define the visual look applied to all plots across the app:
1. **Origin classic** (now the `Origin-like` preset):
   - Palette: Standard Origin ordered colors (`#000000` black, `#FF0000` red, `#0000FF` blue, `#008000` green, `#FF00FF` magenta, `#808000` dark yellow/olive, `#00FFFF` cyan, `#800080` purple).
   - Typography: Arial.
   - Frame style: Full enclosing box (mirrored axes).
   - Ticks: Inward ticks.
   - Line width: ~1.8 pt, marker size: 6 pt.
2. **Okabe-Ito** (default):
   - Palette: Colorblind-safe palette (`#0072B2`, `#D55E00`, `#009E73`, `#E69F00`, `#56B4E9`, `#CC79A7`, `#F0E442`, `#000000`).
   - Typography: Arial / Helvetica.
   - Frame style: Full enclosing box (mirrored axes).
   - Ticks: Inward ticks.
   - Line width: ~1.8 pt, marker size: 6 pt.
3. **Sequential (viridis, truncated)**:
   - Palette: Truncated viridis ramp for sequential cycle shading.
   - Frame style: Full box, inward ticks.
4. **Group style**:
   - Placeholder style (to be defined from figures provided by the user).
   - Clean modern lab preset with placeholder colors.
5. **Custom styles**:
   - User-defined styles created and edited in the Style Editor.

Each style configuration defines:
- `ordered_colors`: list of hex color strings.
- `line_width_pt`: float (default 1.8 pt).
- `marker_size_pt`: float (default 6.0 pt).
- `font_family`: string ("Arial", "Helvetica", "Times New Roman", "sans-serif").
- `font_sizes`: axis labels (12 pt), tick labels (10 pt), legend (9 pt), title (13 pt).
- `frame_style`: `"box"` (enclosed mirrored axes) or `"axes"` (left-bottom axes only).
- `tick_direction`: `"inside"` (inward) or `"outside"` (outward).
- `show_grid`: boolean (default false).

#### 11.6.2 Style Storage and Active Style
- Styles (now "style templates") are stored in the project database (`.batdb`) in the `figure_templates` table (schema v16); built-in presets are code. Templates move between projects as `.json` files (export / import). There is no per-user template folder (decision 2026-11-09).
- One template is the project default (starred in the list; `Kabal (screen)` until another is chosen). It restyles the Experiment, Compare and Dashboard plots (step F2).
- Style Editor allows modifying colors (hex text + color picker), line width, marker size, font, frame style, and saving as a new named custom style.
- **Where the editor lives (review 2026-11-10):** there is no `Figures` top-level view. The template editor (template list, editor, preview with "Use my data" and the colour-vision preview) opens from the **Style** panel ("Edit templates…") as a large overlay over the current view; ✕ or Esc closes it and returns to the same view. The figure composer (step F4) will open from the Dashboard ("Compose figure").

#### 11.6.3 Generic Export Dimensions & Studio Layout
- Based on `design/mockup_3_create_figure.html` (with "1 · Figure style"):
  - **Sizes**: `Single column (8.5 cm)`, `Double column (17.5 cm)`, `Slide 16:9`, `Custom` (user-specified width in cm).
  - **Shapes**: `4:3` (default), `3:2`, `1:1`, `16:9`.
  - **Export engine** (decision 2026-11-07): Plotly figures exported server-side through `kaleido` (pinned; headless Chrome / Edge) for SVG, PDF and 600 DPI PNG; browser-side `Plotly.downloadImage` kept as fallback. Verified on Windows in step F0.
  - **Readout**: Real-time display of physical and pixel dimensions at 600 DPI (e.g. `8.5 × 6.4 cm · 2008 × 1512 px`).
  - No journal-specific claims anywhere in the UI or codebase.

---

## 12. Non-functional requirements

- Import a 1,000,000-row cycling file in under 15 s on a typical laptop.
- Plot updates after a parameter change in under 1 s for typical selections.
- No network access at runtime.
- No silent failures: every caught exception becomes a user-visible message plus a log entry (`logs/` folder, excluded from git).
- Code: type hints, docstrings, `ruff` clean, English identifiers and comments.

---

## 13. Testing and validation

### 13.1 Unit tests
- Each parser against the sample files in `tests/data/`: column mapping, units, sign convention, mass extraction, encoding/decimal handling.
- Segmentation: half-cycle and cycle detection for both charge-first and discharge-first cells (use synthetic data too).
- Analysis on **synthetic data with known answers**, e.g. constant-current half-cycles where capacity = I·t exactly; a synthetic voltage curve with a known plateau to verify the dQ/dV peak position.

### 13.2 Validation against instruments
There are no reference scripts yet, so validation works like this:
- For each sample file, compare recomputed `capacity_Ah` against the instrument's own capacity column. **They must agree within 0.5 %** per half-cycle, or the test fails and the discrepancy is reported.
- Generate a **validation report** (Markdown) per sample file: per-cycle table of Q_charge, Q_discharge, CE, plus the detected mass and cycle direction. Ronal checks this report against EC-Lab/MacTest software values and approves it.
- Once approved, the values in the report become regression tests.

---

## 14. Development phases

Each phase ends with passing tests and Ronal's review.

| Phase | Deliverable | Acceptance criteria |
|---|---|---|
| 0 — Skeleton | Repo structure, `pyproject.toml`, `uv run kabal` opens an empty Panel app, start scripts, ruff + pytest configured | App launches; empty test suite runs |
| 1a — BioLogic parsers | BioLogic parsers (`.mpt`, `.mpr`, headerless `.txt`) → canonical model; segmentation; technique detection | Validation reports for BioLogic samples; 0.5 % capacity cross-check passes |
| 1b — Maccor parser | Maccor `.txt` parser → canonical model; content-based format detection | Validation report for the Maccor sample; 0.5 % capacity cross-check passes; every `.txt` sample in `tests/data/` classified as the correct instrument |
| 1c — Experiment linking | Experiment linking and merging logic (`core/linking.py`) | Complementary half-cycles linked and merged; time-gap and continuous-time tests pass |
| 3 — Storage | DuckDB project file, schema (including experiments and experiment_members tables, samples, batches, datasets, timeseries, raw_files), catalog CRUD, raw file storage, reprocess, duplicates | Create → import → close → reopen restores everything |
| 4 — UI shell | Catalog sidebar, import dialog, experiment link confirmation/editing UI in import dialog and catalog, metadata editing, requirements banners | Full import flow works with sample files; experiment linking review and manual link/unlink work |
| 5 — Profiles | Profiles tab with all options from 9.1 | Correct plots for single and multiple datasets |
| 6 — dQ/dV | dQ/dV tab with all options from 9.2 | Synthetic plateau test passes; UI controls update the plot live |
| 7 — Efficiency | Summary table, CE/EE/retention plots | Matches the approved validation reports |
| 8 — Generic importer | CSV/TXT sniffing + column mapper logic + mapping profiles (deferred from Phase 2) | Tests with synthetic CSVs in several locales |
| 9 — Polish | Plot export, CSV export, theme, performance tuning, README | Non-functional targets in Section 12 met |
| 11 — XRD | STOE WinXPOW `.raw` (validated point by point against ASCII exports), ASCII and `.xrdml` readers; scans with or without electrochemistry; wavelength rule; Kα2 removal, holder background, baselines, smoothing, normalisation; peak fitting; Scherrer (only with the user's K and instrumental FWHM); CIF / peak-list phase library with candidate matching (optional `gemmi` extra, licence MPL-2.0, used unmodified as a library); XRD as a technique of the experiment (Phase 11b: unified import, Library tags and Technique filter, XRD card and workspace, Compare plot types, dashboard panels with Edit; Phase 11c: Processing tab with an active-processing line, Raw / Processed data, Compare without processing tools, difference and reflection tracking, signed potentials in file names; Phase 11d: Experiment cards follow the current experiment's data, re-read file-name metadata, plot buttons and XRD view selector in Compare, one pattern row per experiment, saved processed patterns, CIF picker, phase evolution, holder background only from scans tagged as background, ⓘ recipe on XRD dashboard panels), CSV exports | See `docs/phase_11_xrd_design.md` and `docs/xrd_run_report.md` |
| 14 — XPS | PHI MultiPak `.spe` / `.pro` (layout decoded and validated by byte accounting and physics, no vendor export), XPS as a technique of an experiment / sample; 14a: reader, import, XPS file-name convention (`035V` = 0.35 V), region plots with a selectable calibration reference; 14b–14f: backgrounds, fitting, component % / RSF quantification, depth profiles, Compare / Dashboard | See `docs/phase_14_xps_design.md` |

---

## 15. Open items for Ronal

- [ ] XRD, still unverified: Mo `.raw` files, STOE header fields beyond the samples seen, the `0.3062` float, a real operando series, CIF intensities beyond Si (see 11.1.2).
- [ ] Provide sample files in `tests/data/` (at least one `.mpt`, one `.mpr`, one Maccor `.txt`; ideally one charge-first and one discharge-first cell).
- [ ] Confirm the current sign convention (6.1) and cycle definition (6.3).
- [x] Confirm whether EC-Lab mass fields in the lab typically hold composite or active mass. *(Resolved: added `mass_type` selector ["active" or "composite"] in Section 6.2; if composite, active mass is derived using `active_fraction`).*
- [ ] Confirm the default reference cycle for retention (9.3).
- [x] Confirm the plot theme preferences (fonts, sizes) for publication figures. *(Resolved: "Clean laboratory" design system in Section 11.5).*
