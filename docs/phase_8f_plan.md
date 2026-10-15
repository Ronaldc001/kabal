# Phase 8f: Folder Import with Automatic Triage (Plan Only)

Based on the empirical inventory of real EC-Lab experiment directories (from `tests/data/local_mpr/` and `tests/data/mpr_settings/`), this document specifies the architecture, triage rules, duplicate handling, metadata extraction, and UI review workflow for importing entire folders.

---

## 1. File Classification & Content-Based Triage Rules

Folder scans must be recursive (traversing root and subfolders such as `export/`). Rather than relying solely on file extensions or naming suffixes, file classification uses **content inspection** (initial lines and magic bytes) as the primary authority:

| Format / Extension | Content Inspection Criterion | Triage Role | Default Action |
|:---|:---|:---|:---|
| `.mpr` | Magic bytes `BIO-LOGIC...` + VMP Set module | Raw instrument binary | **Will import** (Canonical source) |
| `.mpr` (empty) | Module present, but parsed data points $N = 0$ | Pre-measurement placeholder | **Will skip: no data** (overrideable) |
| `.mpt` | Header line `EC-LAB SETTING FILE` / tabular columns | Instrument text export | **Will import** (if no twin `.mpr`; or backup) |
| `.mps` | First line `EC-LAB SETTING FILE` with parameter lines | Settings / parameter source | **Use as metadata source** (mass, area, capacity) |
| `.txt` (Loop) | First line equals `VMP EXPERIMENT LOOP INDEXES` | Loop index helper | **Use as helper** (attached to matching technique) |
| `.txt` (Export) | First line starts with tabular headers (e.g. `Ewe/V\ttime/s\t...`) | Raw text tabular data | **Will import** (if `.mpr`/`.mpt` absent) |
| `.txt` (Sub-step) | Suffix `_1.txt`, `_2.txt` with sub-step data | Sub-step export slice | **Will skip: sub-step slice** (covered by full technique) |
| `.mgr`, `.mpl`, `.rve`, `.sta` | Binary graph / layout / log artifacts | Instrument proprietary junk | **Ignore** (filtered silently from candidate list) |
| Any file with $N = 0$ pts | Parsed point count is 0 or unreadable | Empty file | **Will skip: no data** (user can override) |

---

## 2. Multi-Folder Deduplication (Content & Hash Authority)

Users frequently keep identical files or exports in both the experiment root and an `export/` subfolder (as confirmed by identical SHA-256 checksums on `03_MB` and `05_MB` files):

1. **SHA-256 Deduplication across subfolders**:
   - When recursive folder scanning encounters identical SHA-256 hashes across different directories, collapse to **one single candidate** (preferring root path over subfolder).
2. **Format Hierarchy per Technique Step**:
   - Within each technique sequence step (e.g. `__01_OCV`, `__03_MB`):
     $$\text{Priority: } .mpr > .mpt > \text{export } .txt$$
   - The highest priority format is selected for import; lower formats for the same step are triaged into the "Will skip (alternate format)" list.
3. **Value-Based Verification**:
   - Value-based duplicate comparison (`check_is_duplicate`) remains the final authority if filenames differ.

---

## 3. Metadata Extraction from `.mps` Settings Files

When importing headerless or minimal `.txt` exports where `.mpr`/`.mpt` files are missing:
1. Scan the experiment folder for an `.mps` settings file sharing the base experiment name prefix.
2. Extract cell parameters directly:
   - `Mass of active material` $\rightarrow$ `active_mass_g` (AMBER, from file)
   - `Characteristic mass` $\rightarrow$ `characteristic_mass_g` (AMBER, from file)
   - `Electrode surface area` $\rightarrow$ `area_cm2` (AMBER, from file)
   - `Battery capacity` $\rightarrow$ `nominal_capacity_mAh` (AMBER, from file)
3. If both active and characteristic mass are present and differ by $>0.1\%$, trigger the AMBER warning modal with one-click selection.

---

## 4. In-Progress Experiments & Recent Measurement Indicator

### 4.1. "Same Measurement, Extended" Detection & Auto-Update
- When copying active EC-Lab folders, running techniques are often captured in-progress.
- **Detection**: If a newly imported file starts at the same absolute time as an existing stored dataset, and its first $N$ points match the stored dataset ($N = \text{stored length}$):
  - Mark as `"Updated file: +X points / +Y cycles"`.
  - Default Action: `"Update existing"` (replaces timeseries, updates raw blob, keeps all experiment metadata and user edits).
  - Alternative Action: `"Skip"`.
  - **Constraint**: Never create a second overlapping dataset.

### 4.2. "In Progress" Badge in Library (Plan Only)
- In the experiment library view:
  - If an experiment's latest timestamp is recent (e.g. within 24–48 hours of today, or active instrument running flag):
  - Render a small neutral badge next to the cell ID / status:
    `[In progress]` (neutral grey `#6b7280`, 11 px, border `#cbd5e1`).
  - Hover tooltip: *"Last data point is recent; measurement may still be running in the laboratory."*

---

## 5. Import Review Screen Architecture

The UI presents two distinct, collapsible review lists:
1. **"Will import" list**:
   - Grouped by proposed experiment with composite confidence scores.
   - Shows candidate files, format badge, extracted mass/area status, and technique step.
2. **"Will skip" list (with specific reasons)**:
   - "Duplicate format (higher-fidelity .mpr exists)"
   - "Identical file in export/ subfolder"
   - "Loop index helper (attached to technique X)"
   - "No data points recorded (0 points)"
   - "Sub-step partial export"
3. **Interactive User Overrides**:
   - One-click buttons to move any file between "Will import" and "Will skip".
   - Dropdown actions for extended runs ("Update existing" vs "Skip") and duplicate upgrades ("Use this file as source" vs "Skip").
