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
- Technique detection (GCPL/cycling, CV, EIS). Only **cycling** gets analyses in the MVP.
- Local catalog in a single project file.
- Analyses: charge/discharge profiles (nominal, specific, areal), dQ/dV, coulombic and energy efficiency, capacity retention.
- Requirements-and-warnings system for all plots.
- Figure export (PNG, SVG) and data export (CSV).

### Out of scope (MVP) — do not build
- EIS analysis (Nyquist, fitting, DRT), CV analysis (peaks, b-value, Dunn), GITT.
- Cloud sync, multi-user, authentication.
- Native binary formats other than `.mpr` (Maccor `.raw`, Neware `.nda`, Arbin `.res`).
- Web/Pyodide build and `.exe` packaging (future phases; see Section 4.3).

EIS and CV files **must still import** into the catalog (labeled by technique), showing the message: *"Analysis for this technique is not available yet."*

---

## 4. Technology stack (fixed)

| Purpose | Choice |
|---|---|
| Language | Python 3.12 |
| Environment and dependencies | `uv` (`pyproject.toml` + `uv.lock`) |
| UI | Panel (HoloViz), served locally and opened in the browser |
| Plotting | Plotly, using `Scattergl` for large series |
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
│  │  │  ├─ maccor_txt.py
│  │  │  └─ generic_table.py
│  │  ├─ segmentation.py   # half-cycles, cycles, step types
│  │  ├─ analysis/
│  │  │  ├─ profiles.py
│  │  │  ├─ dqdv.py
│  │  │  └─ efficiency.py
│  │  └─ requirements.py   # readiness checks and warnings
│  ├─ storage/
│  │  ├─ db.py             # DuckDB project file, schema, migrations
│  │  └─ catalog.py        # CRUD operations
│  └─ ui/
│     ├─ app.py
│     ├─ catalog_view.py
│     ├─ import_dialog.py
│     ├─ plots.py          # shared plot styling
│     └─ tabs/ (profiles.py, dqdv.py, efficiency.py, data.py)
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
| `c_rate` | float | – | Derived per half-cycle: `|mean current| / nominal capacity` (from `nominal_capacity_mAh`, or `theoretical_capacity_mAh_g × active_mass_g`). If neither is available, `c_rate` is NaN. Displayed in the UI as the nearest common fraction label (e.g. "C/20", "C/10", "C/5", "1C", "2C"). |
| `temperature_C` | float | °C | Optional |

Capacity and energy are **always recomputed** from `current_A` and `time_s`. The instrument's own capacity column, if present, is kept as `instrument_capacity_Ah` for cross-checking only (see 13.2).

### 6.2 Dataset metadata

| Field | Notes |
|---|---|
| `dataset_id` | UUID |
| `name` | Editable display name (default: filename stem) |
| `sample_id` | Links to a sample record (optional) |
| `technique` | `cycling`, `cv`, `eis`, `unknown` |
| `instrument` | `biologic`, `maccor`, `generic` |
| `source_filename`, `file_hash` (SHA-256), `import_date` | |
| `mass_type` | `"active"` or `"composite"` (user-selectable; the EC-Lab mass field may hold either). If `"composite"`, `active_mass_g = composite_mass_g × active_fraction` |
| `composite_mass_g` | Mass of the composite electrode, if known |
| `active_fraction` | 0–1, fraction of active material in the composite **[ASSUMPTION]** |
| `active_mass_g` | Either read directly or `composite_mass_g × active_fraction` |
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
Samples group datasets (e.g. several cells of the same composition). Fields: `sample_id`, `name`, `composite_mass_g`, `active_fraction`, `area_cm2`, `tags`, `notes`. Datasets without their own mass **inherit** it from their sample.

---

## 7. Input formats and detection

### 7.1 Detection pipeline (`detect.py`)
1. By extension and signature: `.mpr` → BioLogic binary; `.mpt` or text starting with the EC-Lab header marker → BioLogic text; text with Maccor-style header/columns → Maccor; anything else tabular → generic.
2. By content (technique):
   - Frequency column present → `eis`.
   - Linear potential sweep with direction reversals and no constant-current steps → `cv`.
   - Constant-current segments with alternating sign → `cycling`.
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
- Tab-delimited export with metadata header lines before the column header row. Detect where the table starts.
- Typical columns: record number, cycle, step, test time, step time, Amp-hr, Watt-hr, Amps, Volts, State. Names vary by export template; match flexibly.
- Numbers may contain **thousands separators**.
- Current is usually a positive magnitude plus a **State** column (charge/discharge/rest); convert to the signed convention in 6.1.
- Test time may be in a `d hh:mm:ss`-style format; parse to seconds.
- Mass is usually absent → `mass_source = none`.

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

### 8.2 Tables
- `samples`, `datasets` (metadata), `timeseries` (keyed by `dataset_id`), `raw_files` (original file bytes as a blob, for reprocessing), `mapping_profiles`, `app_meta`.

### 8.3 Catalog operations
- Batch import via multi-file picker and drag & drop, with a progress bar. Processing must not freeze the UI.
- Duplicate detection by `file_hash`: warn and offer *skip* or *import anyway*.
- Rename, delete (with confirmation), edit metadata, assign to a sample, add tags.
- **Reprocess**: re-run the parser on the stored raw file (useful after parser fixes).
- Search and filter by name, tag, technique, sample, instrument.
- Export a dataset's canonical time series and derived tables to CSV.

---

## 9. Analyses

All analysis functions live in `core/analysis/`, are pure functions, and are unit-tested.

### 9.1 Charge/discharge profiles
- **Nominal:** voltage (V) vs capacity (mAh).
- **Specific:** voltage vs mAh/g (requires active mass).
- **Areal:** voltage vs mAh/cm² (requires area).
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

Additional rules:
- When several datasets are selected and only some meet the requirements, plot those and list the excluded ones with the reason.
- The mass value and its source are always visible next to any specific plot.
- Once the user enters or confirms a missing value, affected plots update immediately.

---

## 11. User interface (English)

### 11.1 Layout
- **Left sidebar — Catalog:** search box, filters (technique, tag, sample), dataset list with checkboxes for selection (datasets with missing required fields show a ⚠ icon with hover tooltip), import button, project menu.
- **Main area — Tabs:** `Profiles` · `dQ/dV` · `Efficiency` · `Data` (raw table preview + summary table).
- **Right panel — Parameters:** context-sensitive controls for the active tab (cycle selector, units, smoothing, ΔV, reference cycle, charge/discharge toggles).
- **Warning banners** appear above the plot area.

### 11.2 Plot behavior
- Axes auto-scale to the selected data; the user can zoom, pan and toggle traces in the legend.
- Performance rule: **compute with full resolution, draw with what the screen needs.** Use `Scattergl` and downsample for display (e.g. LTTB) when a trace exceeds ~5,000 points. Calculations never use downsampled data.
- One consistent visual theme across all plots: clean white background, readable fonts, inward ticks, no gridlines by default (toggleable).
- Export: PNG (300 dpi) and SVG, with user-set width/height.

### 11.3 Import dialog
- Lists the selected files with detected instrument, technique, confidence, mass found (yes/no) and warnings.
- The user can correct the technique, assign a sample and enter mass/area before confirming.

### 11.4 Field status in metadata editors
Applies to all metadata editors (import dialog and dataset metadata panel):
- **RED border + red label:** field is missing and required by at least one analysis.
- **AMBER border:** value read from file but not confirmed by the user.
- **Normal:** confirmed or entered by the user.
- **Catalog list indicator:** show a ⚠ icon next to any dataset with at least one RED field. Hovering the icon shows a tooltip listing the missing fields.
- **Accessibility:** colors must also be distinguishable without color alone (icon + text label).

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
| 1 — Parsers | `.mpt`, `.mpr`, Maccor `.txt` parsers → canonical model; segmentation; detection | All sample files parse; validation reports generated; 0.5 % capacity cross-check passes |
| 2 — Generic importer | CSV/TXT sniffing + column mapper logic + mapping profiles (core only) | Tests with synthetic CSVs in several locales |
| 3 — Storage | DuckDB project file, schema, catalog CRUD, raw file storage, reprocess, duplicates | Create → import → close → reopen restores everything |
| 4 — UI shell | Catalog sidebar, import dialog (incl. column mapper UI), metadata editing, requirements banners | Full import flow works with sample files |
| 5 — Profiles | Profiles tab with all options from 9.1 | Correct plots for single and multiple datasets |
| 6 — dQ/dV | dQ/dV tab with all options from 9.2 | Synthetic plateau test passes; UI controls update the plot live |
| 7 — Efficiency | Summary table, CE/EE/retention plots | Matches the approved validation reports |
| 8 — Polish | Plot export, CSV export, theme, performance tuning, README | Non-functional targets in Section 12 met |

---

## 15. Open items for Ronal

- [ ] Provide sample files in `tests/data/` (at least one `.mpt`, one `.mpr`, one Maccor `.txt`; ideally one charge-first and one discharge-first cell).
- [ ] Confirm the current sign convention (6.1) and cycle definition (6.3).
- [x] Confirm whether EC-Lab mass fields in the lab typically hold composite or active mass. *(Resolved: added `mass_type` selector ["active" or "composite"] in Section 6.2; if composite, active mass is derived using `active_fraction`).*
- [ ] Confirm the default reference cycle for retention (9.3).
- [ ] Confirm the plot theme preferences (fonts, sizes) for publication figures.
