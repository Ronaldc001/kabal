# Phase 12 — Rate capability

Status: design written and reviewed 2026-11-04; **steps 12a and 12b implemented** (sections 15 and 16); 12e and schema v15 in section 21. Numbers in this document were either computed in
this session from the sample files (marked *measured*) or are written "to be computed" (GEMINI.md rule 14). Sections 0–14 are the
original design; where the review or the real data changed it, section 15 says so and wins.

---

## 15. Review answers and step 12a as built (2026-11-04)

### 15.1 Answers to the open questions (section 14)

| Q | Answer | Effect on the design |
|---|---|---|
| 1 mass for 1C | 1C uses the **same mass and theoretical-capacity basis as the specific capacity and the utilization**; C-rate, mAh/g and utilization must stay consistent | 12a labels steps with `theoretical_capacity_mAh_g × active_mass_g` (`core.analysis.rate.one_c_capacity_Ah`). **Conflict found:** the experiment header and the `c_rate` column still use the file's battery capacity first (`catalog.get_experiment_timeseries`, `parse_biologic_mpr`); for the real cell this prints `0.84C` next to the start date (screenshot `test-artifacts/rate_capacity_page.png`). Fixing that basis is part of 12d. |
| 2 precedence | experiment manual value > composition dictionary > file value, source shown | 12d |
| 3 formation | auto-detected as an amber suggestion, user confirms | 12a suggests `formation` only when step 2 repeats step 1's programmed current (see 15.4); confirmation UI in 12e |
| 4 composition ratio | **molar** (1-1M = 1:1 molar; the later of your two answers). The formula helper converts the molar ratio to mass fractions with the molar masses, computes `Q = nF/(3.6·M)` per component (n entered by you) and shows the mass fractions and the resulting mAh/g | 12d |
| 5 schema | Phase 12 first: **v14**; Phase 8d moves to **v15** | 12a needed **no schema change** (protocol in `header_extra_json`, steps derived on read). v14 stays reserved for the 12d tables. GEMINI.md and PRD 8.2 updated. |
| 6 gitignore | raw data in `tests/data` subfolders is never committed | `.gitignore`: `tests/data/*/`. Files already tracked in `tests/data/mpr_settings/` (approved samples) stay tracked. |

### 15.2 Facts read from the real files (`tests/data/rate_bcd/`, 2026-11-04)

The folder holds 25 files: five `…_2p0mgLFP_{01,03,05,07,09}_BCD.mpr` with their `.txt`, `_LOOP.txt` and `.mpl`, the shared
`…_2p0mgLFP.mps`, and `…_PEISFINAL.{mpr,mps,mpl,txt}`. Read in this session:

- **Even techniques are Loops, not rests.** The `.mps` (EC-Lab v11.43, Latin-1, `.` decimals; the older ZQ6 `.mps` uses `,`) has 10
  linked techniques: odd = *Battery Capacity Determination* (`Set I/C = I`, `Is1` / `Is2` in µA), even = *Loop* (`goto Ne` = the BCD
  before it, `nt times`). Programmed currents: 01 = 2 µA (nt 6), 03 = 5 µA (nt 5), 05 = 10 µA, 07 = 20 µA, 09 = 1 µA (nt 5 each).
- `nt times N` → the technique runs **N + 1** times: the `_LOOP.txt` files list 8 / 7 / 7 / 7 / 7 row indices (start rows + end), and the
  imported files have 7 / 6 / 6 / 6 / 6 cycles (*measured*).
- **One time axis:** each `.mpr` starts where the previous ends (01: 0 … 38884 s, 03: 38884 … 43332 s, …, 09: 43793 … 148145 s,
  *measured*), and all five carry the same start stamp `2026-07-12T10:59:36.717` (the protocol start; the `01_BCD.mpl` shows the same time — the other logs were not read).
- The file names have **no channel** (`_01_BCD`, not `_01_BCD_C07`): Kabal's suffix rule required `_Cnn`, so no technique, step or root
  was read → six single-file experiments. The `.mpl` says `Run on channel : 7`.
- `parse_datetime_flexible` rejected ISO times with fractions (`…T10:59:36.717000`) → `start_date = None` → *Date: No date*.
- `…_PEISFINAL.mpr` has a `freq/Hz` column but was tagged *cycling* (nothing in its name matched).
- The `.txt` files are **partial exports**: `cycle number` + `Q discharge/mA.h` (BCD), `Re(Z)/Ohm` `-Im(Z)/Ohm` `freq/Hz` (PEIS).
- `07_BCD` (20 µA) has 36 rows: every half-cycle hits 4.0 V or 2.5 V within 1–3 points (*measured*), so its capacity is about zero.
  Kabal keeps it as a step (it is real data); see open question 15.6-c.
- The 1 µA step (09) is **lower** than the first step (2 µA), not a return to it.
- The `.mps` header says `Characteristic mass : 0.001 g` (a placeholder); the mass comes from the file name `2p0mgLFP`.

### 15.3 Step 12a — what was built

| Item | Where |
|---|---|
| **One technique table** (BCD, GCPL, GCPL2–7, MB, CP, CYC, CA → cycling; PEIS/GEIS/EIS; OCV/WAIT; CV) used by the .mpr parser, `detect.py`, linking, the import service, the catalog queries and the Experiment view (seven copies of `('cycling','mb','gcpl','cyc')` and the parser / linking tag lists are replaced; the frozen v5→v6 migration in `schema.py` keeps its own) | `core/techniques.py` |
| EC-Lab suffix **with or without channel** (`_01_BCD`, `__03_MB_C04`; without channel only a known tag counts) and `_PEISFINAL` (impedance tags only; `_OCV` stays the XRD pristine state) | `core/filename_tokens.split_ec_lab_suffix` |
| **Series root** = everything before `_NN_TECH`; members ordered by NN; a member whose clock restarted at 0 is chained after the previous step (interleaved MB splits are never moved) | `core/linking` (`sequential_time_offsets`, `merge_experiment_cycling`), `catalog.get_experiment_timeseries` |
| Content first: a `freq/Hz` column makes an `.mpr` impedance | `parsers/biologic_mpr.py` |
| ISO start times with fractions | `linking.parse_datetime_flexible` |
| **DDMMYYYY** dates (`26062026` → 2026-06-26): valid calendar date in 2000–2099; an 8-digit token valid both ways is ambiguous → none. Used as start date only when no header has one (source `filename`, amber); a file-name date after the acquisition start is reported, not used. A header date replaces a filename-only date unless confirmed. | `filename_tokens.parse_filename_date`, `linking`, `service` |
| **Mass token** `2p0mgLFP` → active mass 1.7 mg + material LFP (amber; 0.01–5000 mg). The material becomes the composition when no other is read. A bare `5p00mg` is not read (Q 15.6-d). Without batch and cell, the rest of the name is the description and names the experiment | `filename_tokens.parse_mass_token`, `linking` |
| **`.mps` parser**: techniques, BCD `Set I/C`, `Is1/Is2` with units (A, mA, µA, nA), Loop `goto Ne` / `nt times`; attached to every data file of the same root by NN (`header_extra["ec_lab_protocol"]`, with the file's time range) | `parsers/biologic_mps.py` |
| `.mpl` logs and partial `.txt` exports next to their `.mpr` are **helper files** (reported, not failed, not datasets) | `detect.py`, `service`, import dialog |
| **Current-step detection** (median \|I\| per half-cycle, log clustering ±5 %, charge and discharge separately, programmed current labels, > 5 % measured-vs-programmed warning, recovery / formation suggestions, C-rate from theoretical capacity × mass) | `core/analysis/rate.py` |
| **Capacity card**: dotted separator between steps, the step's rate above it, *recovery* written under the last step; same on Retention; Experiment, Compare, Dashboard and the legacy view | `ui/plot_style.py`, `ui/cycling_render.rate_blocks_for` |
| **Confirm dialog**: the proposed experiment card gets a *Rate series* block (step, programmed, measured, cycles / programmed executions, ✓ or "differs x %") and *Assemble these N files into one experiment* (untick → one experiment per file) | `ui/import_dialog.py`, `service.import_files(split_series=…)` |

### 15.4 Rules that differ from sections 3–8

- **A technique boundary forces a new step only when both techniques program an explicit current** (BCD `Set I/C = I`). Found on the
  T02 golden snapshot: its linked MB techniques are `C / N` (no current in A), and splitting at every technique drew false rate bands
  on a constant-current cell.
- **Recovery** = a step after the highest-current step whose current is at or below the lowest current used before it (so 1 µA after
  2 µA … 20 µA is recovery). **Formation** = the first step when the next step repeats its current.
- Steps never drop short half-cycles (the 20 µA step has 1–3 points per half-cycle); min_points of section 3.1 is not applied.
- CV-hold detection (3.4) is **not** in 12a.

### 15.5 Verified

Golden `tests/test_rate_bcd_golden.py` (real files): one experiment with the five BCD files in NN order and the final PEIS as EIS; cycles
1 … 31 continuous; five steps with technique indices 1, 3, 5, 7, 9, step cycle counts equal to `nt times + 1` and programmed currents
equal to the `.mps` values (read in the test), measured within 5 %; last step recovery. Dialog: `tests/test_rate_series_dialog.py`.
Visual: `tests/test_visual_rate_capacity.py` → `test-artifacts/rate_capacity_card.png`.

### 15.6 Open questions of 12a — answered 2026-11-04

| Q | Answer (yours) | Where it went |
|---|---|---|
| a recovery rule | **Recovery only if a later step returns to the FIRST step's current (±5 %).** Otherwise a step after the highest current is **post-rate cycling** (your `_09_` file at 1 µA starts the long-term cycling; it is not a recovery). Label it `post-rate · 1 µA · C/290`, show it separately in the summary, never use it for recovery or rate retention. This series has no recovery step; none is invented. Later a separate long-cycling file of the same cell may be appended to the series. | 12b (§16) |
| b C-rate basis | **Fix now:** 1C = theoretical capacity of the COMPOSITION × active mass (LFP 170 mAh/g × 1.7 mg ≈ 0.289 mA). Never use the file's battery-capacity field for C-rates (in your files it is an EC-Lab default you never set); show it only as file information. Step labels show both, e.g. `2 µA · C/145` (`C/n` below 1C, `nC` at or above). | 12b (§16) |
| c no-capacity steps | Plot as measured, **hollow markers** and the note *"no usable capacity (voltage limit reached)"*; keep them in the capacity-vs-rate summary, marked the same way. | 12b (§16) |
| d `5p00mg-Composite` | Read as **composite mass** (a separate field, amber until confirmed); the active mass is not changed. | **not built yet** (needs the field: schema v14 with 12d) |
| e active material | No separate active-material field: 1C comes from the composition's theoretical capacity in the composition dictionary (LFP = 170 mAh/g; composites computed with the molar-ratio helper). | 12b: capacities in the dictionary; helper in 12d |
| f `CA` | CA counts as cycling **only as a hold step inside a series** (the CV part of CCCV). A standalone CA file (e.g. DC polarization of an electrolyte) gets its own technique tag and an I–t plot, not cycling. | **not built yet** (12c/12f: needs the hold-step detection of §3.4 and an I–t plot) |

**New request (same message): a Current selector** in the Experiment cards, the Analyze view and Compare, like Direction: multi-select
chips `[All] [2 µA · C/145] [5 µA …] … [1 µA · recovery]`, *Colour by: Cycle / Current*, *Cycles per step: All / First / Last / Pick…*;
applies to voltage profiles, dQ/dV, capacity, retention and CE; in Compare the chips list the union of the currents of the selected
cells; the selection is stored in the PlotSpec so ☆ panels render as saved; hidden with only one step. Built in 12b (§16).

---

## 16. Step 12b as built (2026-11-04)

### 16.1 What changed

| Item | Where |
|---|---|
| **1C basis** = theoretical capacity × active mass: the experiment's own typed value, else the composition's capacity from the **composition dictionary**; a value with source `file` (EC-Lab battery capacity ÷ mass) is never used. The `.mpr` parser no longer derives a theoretical capacity or a C-rate basis from the file's battery capacity (kept as `nominal_capacity_mAh`, source `file`). The `c_rate` column (single datasets and merged experiments) uses the same basis. | `core/analysis/rate.resolve_one_c`, `catalog.one_c_basis`, `catalog.get_timeseries` / `get_experiment_timeseries`, `parsers/biologic_mpr.py` |
| **Composition capacities**: Project ▾ Composition dictionary has a second field *Theoretical capacities (composition = mAh/g, one per line)*, e.g. `LFP = 170`; stored in `app_meta["composition_capacities"]` keyed by `composition_key` (no schema change; the compositions table and the formula helper stay in 12d). Saving clears the time-series cache, so C-rates follow at once. | `catalog.composition_capacities` / `set_composition_capacities`, `ui/app.py`, `rate.parse_capacity_lines` |
| Experiment header: *Theor. capacity* shows the resolved value (+ "LFP · dictionary") and, when the file has one, "file: x mAh (not used)"; a rate series shows "5 rate steps" instead of one C-rate (the `0.84C` of 12a is gone). | `ui/experiment_view.py` |
| **Labels**: `2 µA · C/145` (current first; `C/n` with n = 1/rate rounded half up below 1C, `nC` with 3 significant figures at or above). Role words: `2 µA · C/145 · recovery`, `post-rate · 1 µA · C/289`, `… · formation`. | `rate.format_c_rate`, `step_label`, `step_display_label` |
| **Roles**: formation (unchanged); **recovery** = the first step after the highest current that returns to the first step's current ±5 %; **post-rate** = every other step after the highest current; a protocol that starts at its highest current (descending) gets neither. | `rate._assign_roles` |
| **No usable capacity**: a step whose median half-cycle charge (trapezoid of \|I\| over time) is below 2 % of the largest step's. Capacity & CE and Retention draw its points hollow and write the note under its label; the summary draws it hollow with the note; the step table repeats the note. | `rate._flag_no_capacity`, `plot_style.build_efficiency_figure`, `build_rate_summary_figure` |
| **Current section** (Experiment control bar, the Analyze side panel, Compare side panel): chips (All + one per step; Compare: union over the selected experiments with ≥ 2 steps, matched by role and current ±5 %; a chip shows the C-rate only when every cell agrees on it), *Colour by* (Experiment profile / dQ/dV only), *Cycles per step* (All / First / Last / Pick… = positions inside each step, e.g. `1, last`). The selection is intersected with the Cycles control for profile / dQ/dV and narrows Capacity & CE, Retention and the rate bands; hidden with fewer than two steps. | `ui/rate_controls.py`, `ui/expanded_panel.CyclingControls`, `ui/experiment_view.py`, `ui/compare_view.py`, `ui/cycling_render.apply_rate_selection` |
| **Colour by: Current**: one colour per distinct current (truncated viridis by increasing current), one legend line per step, no cycle colour bar. | `plot_style.rate_step_colors`, `cycle_colors_by_step`, `build_profile_figure` / `build_dqdv_figure(step_colors=…)` |
| **PlotSpec**: `analysis.rate = {steps: [step keys], cycles_per_step, pick}` on the four cycling kinds; `display.color_by` gains `current`. A spec saved before 12b gets the defaults (= all steps), so it renders as before; no version bump. Step key = `role:current` (A, 3 significant figures), e.g. `rate:2e-06`, `post_rate:1e-06`. Experiment ☆ / Compare ☆ store it; dashboard panels and *Edit* restore it. | `core/plotspec.py`, `ui/spec_capture.py`, `ui/panel_render.py` |
| **Rate capability card** (Experiment view, new row under Capacity / Retention, only with ≥ 2 steps): capacity vs rate, log x (C-rate when 1C is known, else current; tick labels = the steps' own labels), mean ± sample sd (n − 1) per step as error bars, rate steps joined by increasing current, recovery = open diamond, post-rate = open square (never joined, never in retention), retention vs the lowest-current rate step on the right axis (dotted). Next to it a *Rate steps* table (step, current, C-rate, cycles, mean ± sd, retention). Analyze opens it with Direction, Current and Units. No ☆ yet (needs a dashboard kind: 12e). | `plot_style.build_rate_summary_figure`, `rate.rate_summary`, `ui/experiment_view.py` |

### 16.2 Verified (this session)

- Synthetic, known answers: `tests/test_rate_12b.py` (C/n formatting incl. 2 µA / 0.289 mA = C/145, 1C precedence and the file value
  ignored, labels and roles, no-capacity flag, selection / cycles per step / union chips, summary mean ± sd and retention, capacity lines,
  PlotSpec round trip and old specs, figure markers / notes / ticks); `tests/test_rate_steps.py` updated (post-rate, descending protocol).
- Your files (`tests/test_rate_bcd_golden.py`, `tests/test_rate_views.py`): with `LFP = 170` in the dictionary the labels equal
  `format_current(programmed) · format_c_rate(programmed / (170 mAh/g × 1.7 mg))` for the five `.mps` currents (`2 µA · C/145` …
  `1 µA · C/289`); the last step is post-rate, there is no recovery; the 20 µA step is flagged; the `c_rate` column of cycle 1 equals
  2 µA / 1C; summary retention = 100 % for 2 µA and none for the post-rate step; Experiment chips, chip selection (5 µA + post-rate, last
  cycle → cycles 13 and 31 in profile and capacity), colour by current (5 legend lines), the saved capacity panel of 10 µA (cycles 14–19),
  and Compare chips.
- Visual: `tests/test_visual_rate_12b.py` → `test-artifacts/rate_current_section.png`, `rate_profile_by_current.png`,
  `rate_summary_card.png`, `rate_summary_row.png`, `rate_current_analyze.png`; `tests/test_visual_rate_capacity.py` updated (last label
  *post-rate*, the 20 µA note).
- Golden 9d.1 snapshots (T02, XCL08, ZQ6, Compare) were rewritten: the only differences were C-rate values / labels (`C/20`, `C/40` →
  `—`): those C-rates came from the battery capacity in the files, which is no longer used. Old snapshots: `docs/golden_snapshots_pre12b/` (round 2).

### 16.3 Not done in 12b / open questions

a. **1 µA label**: your example says `C/290`; 1 µA / 0.289 mA = 1/289, so Kabal writes `C/289` (n rounded to the integer). Round n to
   2 significant figures instead (`C/290`, `C/140` for 2 µA)?
b. **No-capacity threshold**: 2 % of the largest step's median half-cycle charge (your 20 µA step: about 0.2 %; 10 µA: about 6 %, not
   flagged). Is 2 % right, or should it also require "the half-cycle ended at a voltage limit within N points"?
c. **Colour by: Current** uses a sequential palette by current; 1 µA and 2 µA get neighbouring dark colours (see
   `rate_profile_by_current.png`). Keep sequential, or use the categorical Okabe-Ito colours per step?
d. **Compare matching** is by role + current (±5 %). Cells with different masses at the same C-rate run different currents, so they do
   not share a chip; should Compare match by C-rate when every selected cell has 1C?
e. **Descending protocols** (highest current first): no recovery / post-rate is assigned. OK?
f. Composite mass (`5p00mg-Composite`, answer d) and standalone CA (answer f) are not built yet (they need schema v14 / hold-step
   detection); the Rate capability card has no ☆ yet (12e).

**Answers (2026-11-04, second review):** 1) labels with 2 significant figures (`C/150`, `C/58`, `C/29`, `C/14`, `C/290`), exact n in
the tooltip and the table; 2) *no usable capacity* needs BOTH a median capacity < 2 % of the largest step AND the voltage limit reached
within ≤ 5 points; the first condition alone is *low capacity*; 3) distinct ordered colours per step, post-rate grey and dashed;
4) Compare matches by C-rate by default when every cell has 1C, with a toggle *Match by: C-rate | Current*, the basis in the legend title;
5) OK; 6) OK.

---

## 17. Step 12b, review round 2 (2026-11-04)

### 17.1 What changed

| Item | Where |
|---|---|
| **C-rate labels, 2 significant figures**: n = 1 / rate rounded to an integer, then to 2 s.f. halves up (2 µA / 0.289 mA: 144.5 → 145 → `C/150`; 1 µA: 289 → `C/290`); `nC` with 2 s.f. at or above 1C. The exact value (`C/144.5`) is in the chip tooltip, the summary hover and under the label in the step table. | `rate.format_c_rate`, `format_c_rate_exact`, `step_tooltip` |
| **No usable capacity = both conditions**: median half-cycle charge < 2 % of the largest step's AND most of its half-cycles stop at a voltage limit within ≤ 5 points (≤ 5 points under current, ending within 20 mV of the experiment's highest charge / lowest discharge end voltage). Only the first: **low capacity** (note "low capacity", normal markers). On your files only 20 µA is flagged (no usable capacity); none is "low". | `rate._limit_share`, `_flag_no_capacity`, `RateStep.low_capacity`, `CRateBlock.low_capacity` |
| **Colour by: Current**: distinct colours in a fixed order (by increasing current: blue, green, orange, vermillion, …), post-rate grey `#8a8f98` and dashed (charge dashed, discharge dotted; legend line dashed). | `plot_style.RATE_STEP_PALETTE`, `rate_step_colors`, `step_dash` |
| **Compare: Match by C-rate \| Current** (default C-rate; falls back to current with a note when a cell has no 1C). C-rate keys are `role:c=<rate>`; the chip shows the current only when every cell runs the same one. A comparison narrowed to some steps has the legend title *Steps matched by C-rate / current*. Stored in `analysis.rate.match_by`. | `rate.match_basis`, `step_options(match=…)`, `rate_controls` (*Match by*), `cycling_render.build_cycling_figure`, `compare_view._rate_basis` |
| **Bug a (fixed)**: the Cycles choice never thins Capacity & CE or Retention: they show every cycle of the selected currents, with a band label for every selected step. First / Last / One / Pick affect profiles and dQ/dV only. | `cycling_render.apply_rate_selection` (separate profile / capacity cycles), `experiment_view._rerender_active_plots` |
| **One Cycles control**: `All \| First \| Last \| One \| Pick…` (Experiment bar, Analyze side panel, Compare). With 2 or more steps it applies within each selected current (One = the n-th cycle of each step, the stepper says "Cycle k of N in each step", N = the longest step; Pick… = positions such as `1, last`); otherwise First / Last are each experiment's own first / last cycle. "Cycles per step" is gone. PlotSpec `cycles.mode` gains `first` / `last`; a spec saved in the first 12b round with `analysis.rate.cycles_per_step` is drawn with that value as its cycle mode. | `rate.cycles_in`, `selection_cycles`, `plotspec.CYCLE_MODES`, `panel_render.effective_cycle_mode`, `spec_capture._apply_rate` |
| **Chip current = the programmed one** from the `.mps`, rounded; without a protocol the measured median is rounded to 2 s.f.; the measured value is in the tooltip. The import (service and dialog) now also reads the series' `.mps` from the folder of the selected data files when it was not selected (listed as a helper file "found next to the data files"). | `rate.step_current_text`, `parsers/biologic_mps.sibling_settings_files`, `service.import_files`, `import_dialog` |
| **One control style**: chips = the multi-select variant of the segmented control (selected filled navy with ✓, unselected outline, 31 px like the segmented groups, wrap by chip; Button chips so they carry a tooltip); *Colour by* and *Match by* use the segmented style; every bar group label is `rate_controls.group_label` (one 31 px line box). `docs/ui_style.md` has the variant and the one exception (five narrow segments in the side panel). | `ui/rate_controls.py`, `ui/experiment_view.py`, `ui/expanded_panel.py`, `docs/ui_style.md` |
| **Legend names**: the experiment's display name in full, wrapped onto a second line at a separator instead of cut at 32 characters; the hover has the full name. (This cell has no batch / cell, so its display name is the long file-name description + date; setting *Display Name* in *Edit experiment info* shortens it.) | `plot_style.format_plot_legend_name` |
| Flaky `test_visual_smoke` toggling test: fixed sleeps replaced by real conditions (`visual_wait.idle`, the checkbox checked, `visual_wait.open_experiments` instead of a blind toggle click that closed an already open row) and 30 s for the first page of a cold server; 10 runs in a row passed. | `tests/test_visual_smoke.py` |
| The 9d.1 golden snapshots from before 12b (rewritten in the first 12b round) are kept in `docs/golden_snapshots_pre12b/` (hashes of the plotted arrays, labels and layout; no measured values). | `docs/golden_snapshots_pre12b/` |

### 17.2 Not reproduced

The chip text "5.01 µA" of your review: on these files the 5 µA step's measured median is 5 µA to 3 significant figures, with or without
the `.mps` (checked by importing the five `.mpr` files alone). The chips now always show the programmed current (or the measured one
rounded to 2 s.f.), so a value like 5.01 µA can appear only in the tooltip.

---

## 18. One theoretical capacity (2026-11-05)

### 18.1 Your rule

1C = **750.63 mAh/g × CAM mass** for the V2S3-based cells (your group's spreadsheet), CAM = V2S3 + Li2S (the active mixture without solid
electrolyte or additives) = Kabal's active mass; a composite mass (CAM + SE + additives) goes in the composite-mass field, never in active
mass. Checks (tested, `tests/test_one_c_source.py`): 2 mg V2S3 → 1.501 mAh; 1:1 molar V2S3-Li2S, 2 mg + 0.464 mg Li2S (from the atomic
weights) → 1.849 mAh. Precedence: experiment typed value > composition dictionary; nothing else.

### 18.2 Where B11's 82.4 % came from (read in your projects, read-only)

`BAT5.batdb` EXP-0001 and `bat2.batdb` EXP-0004 (B11 · RC02): `theoretical_capacity_mAh_g = 811.75`, source **`file`** = the EC-Lab
battery capacity in the `.mpr` (3.247 mAh) ÷ active mass (4.000 mg): EC-Lab was set up with the V2S3 capacity for 6 electrons
(6 F / (3.6 · 198.06 g/mol) ≈ 812 mAh/g). The header's utilization before Phase 12b divided by that stored value: 2.6743 mAh / 4 mg /
811.75 = 82.4 % (recomputed from the data). In `bat2` the value was also marked *confirmed* (the header's bulk Confirm sets the flag and
keeps source `file`); the editor's ✓ Confirm would have turned it into a typed (`user`) value.

### 18.3 Built

| Item | Where |
|---|---|
| **One resolver** `resolve_one_c`; the catalog puts its result on every experiment (`effective_theoretical_capacity_mAh_g` / `_source` / `_basis` / `_detail`). The utilization (header), the C-rate column and step labels, the "exceeds the theoretical capacity" warning, the field status and the editor read it. A `file` value is never used, confirmed or not. | `core/analysis/rate.py`, `storage/catalog.get_experiment`, `core/requirements.effective_theoretical_capacity`, `ui/experiment_view.py`, `ui/metadata_editor.py` |
| Dictionary entries carry **basis** (default `CAM`) and **source**: `V2S3 only = 750.63 \| CAM \| group spreadsheet`; the header shows "V2S3 only · dictionary · group spreadsheet · per g CAM". | `rate.parse_capacity_table`, `format_capacity_table`, `catalog.composition_capacities`, `ui/app.py` |
| Editor: the theoretical-capacity field holds only a typed value; empty, the dictionary value is its placeholder; a file value is shown as information ("not used") and cannot be confirmed into a typed value. The header's bulk Confirm no longer touches the theoretical capacity. | `ui/metadata_editor.py`, `core/requirements.get_field_status`, `ui/experiment_view.py` |
| **Composite mass**: `5p00mg-Composite` in a file name fills the existing composite-mass field (amber), never the active mass; the editor and the header say "not the active mass". | `core/filename_tokens.parse_composite_mass_token`, `core/linking.py`, `ui/metadata_editor.py` |
| Your projects: `BAT5.batdb` and `bat2.batdb` got the entries `V2S3 only`, `1-1M V2S3-Li2S`, `1-3M V2S3-Li2S`, `1-8M V2S3-Li2S` = 750.63 mAh/g, CAM, group spreadsheet (other spellings such as `V2S3-LI2S-1-3M` share the key). Backups next to them: `*.pre-v2s3-dictionary_20261105.bak.batdb`. `capcity`, `LFP`, `TIS2` have no V2S3 cell and were not changed. | — |
| **Molar-ratio helper**: not built yet (12d). The rule is recorded: it will show reference values only and never write a dictionary value. | — |

---

## 19. bat2 compositions, formulation (schema v14), 12c/12d (2026-11-05)

### 19.1 bat2: composition re-read (composition only, amber)

Backup first: `bat2.pre-reread-composition_20261105.bak.batdb` (byte-identical before the run). `reread_experiment_name_tokens(…,
composition_only=True)` on every bat2 experiment: 5 changed, all `composition_source = filename`, unconfirmed; the file-name C-rate
token was left as it was. Values computed from the data before and after the run (first discharge ÷ active mass ÷ 750.63 mAh/g; C-rate =
mean |I| of the first half-cycle ÷ 1C):

| Cell | Composition (new) | Active mass | Utilization old → new | C-rate old → new |
|---|---|---|---|---|
| B11 · RC02 | `V2S3 only` | 4.000 mg | — → 89.1 % | — → C/20 (1C 3.0025 mAh) |
| B21 · T01 | `1-1M V2S3-Li2S` | 2.460 mg (as you expected) | — → **118.7 %** (above-theoretical note) | — → C/20 (1C 1.8465 mAh) |
| B22 · ZQ6 | `V2S3-LI2S-1-3M` | 3.390 mg | — → 90.7 % | — → C/20 (1C 2.5446 mAh) |
| B23 · ZQ5 | `1-8M V2S3-Li2S` | none | — → — (no mass) | — → — |
| B21 (EXP-0006, the `_03_MB_C10_1.txt` export, no cell) | `1-1M V2S3-Li2S` | none | — | — |
| B22 · MP1 | `V2S3-LI2S-1-3M` (typed earlier, unchanged) | none | — | — |

"Old" is the state after commit 7e171e0 (no composition → no theoretical capacity). Before Phase 12b these cells showed 82.4 % / 118.5 % /
90.7 % with the EC-Lab file values (section 18). ZQ6 got the spelling `V2S3-LI2S-1-3M`: the re-read reuses the spelling already in the
project (MP1's confirmed one); it is the same dictionary key as `1-3M V2S3-Li2S`.

### 19.2 Built

| Item | Where |
|---|---|
| **Utilization > 100 %**: an information note next to the value, not an error: "Above theoretical: possible extra capacity from electrolyte decomposition (SE + carbon), or check the mass basis". | `ui/experiment_view.UTIL_ABOVE_NOTE` |
| **Electrode formulation (schema v14)**: wt% of CAM, conductive additive (+ name), solid electrolyte (+ name). Batch default (`batches.formulation_json`), per-experiment override (`experiments.formulation_json`, empty = inherit). Editor: *Electrode formulation (wt%)* under *Composite mass*, with *Use for the whole batch* and *Back to the batch default*; a warning when the parts do not add to 100 %. | `core/formulation.py`, `storage/schema.migrate_v13_to_v14`, `catalog.batch_formulation` / `set_batch_formulation` / `set_experiment_formulation`, `ui/metadata_editor._build_formulation_section` |
| **Masses from the formulation**: composite = CAM / CAM fraction, or CAM = composite × CAM fraction, shown in the header and editor as *derived, not stored* (a derived CAM mass is not used in calculations until typed). Both stored and > 2 % apart → amber flag in the header. | `formulation.check_masses`, `catalog.get_experiment` (`formulation_mass_check`), header |
| **Header**: the formulation line (`CAM 30 % · CNF 10 % · LPSCl 60 % (batch)`). **Library**: *Group by → Formulation* and a *Formulation* filter (own or batch formulation; "No formulation"). | `ui/experiment_view.py`, `ui/catalog_sidebar.py`, `catalog.formulation_labels` |
| **Molar-ratio helper (12d, reference only)**: in Project ▾ Composition dictionary…: composition (`1-1M V2S3-Li2S`, `V2S3-LI2S-1-3M`, `V2S3 only`) + electrons per formula unit → molar masses, wt% of CAM, q = nF/(3.6 M) per component, mixture mAh/g per g CAM, and the dictionary value in use beside it. It has no write path; a test checks the dictionary is unchanged. | `core/composition_capacity.py`, `ui/molar_helper.py`, `ui/app.py` |
| **Hold detection (12c, design 3.4)**: a potentiostatic hold (CV part of CC-CV, or a CA step inside a series) = voltage within ±5 mV, current below 95 % of the CC current and decaying ≥ 1.5×. A hold step that follows a CC step of the same direction at the same voltage (± 20 mV) stays in that half-cycle (no extra cycle). Hold points are `cv_charge` / `cv_discharge` on import; older imports are detected on read. The step current is the CC current; each step has `hold_share_charge` / `_discharge`, and > 20 % adds the note "x % of the charge capacity comes from the CV hold" (⚠ in the step table). | `core/segmentation.detect_holds`, `is_hold_segment`, `compute_half_cycles(voltage_V=…)`, `classify_step_types(half_cycles=…)`, `core/analysis/rate.hold_mask`, `half_cycle_currents` (`q_hold_Ah`) |

On your five projects (read-only copies) no cycling experiment has a hold, except LFP EXP-0003: a `…_02_PEIS.mpr` stored as
`cycling` whose 95 points are potential-held (EIS DC part). Its one half-cycle is now labelled a hold on read; nothing shown changes.

### 19.3 Your numbers checked

- B21 · T01 active mass stored = 2.460 mg (the value you expected, not changed).
- 2.46 mg / 0.30 = **8.20 mg**, not 8.21 mg; 8.21 mg composite would correspond to 2.463 mg CAM (0.1 % apart, well inside 2 %).

### 19.4 Verified

Unit tests `tests/test_formulation_v14.py` (migration v13 → v14, batch / override, labels, derived masses, 2 % flag, Library group and
filter, composition-only re-read, header note / formulation / mismatch) and `tests/test_molar_helper_and_holds.py` (molar masses and
q from the atomic weights, the 0.464 mg Li2S check, ratio parsing of your spellings, the helper never writes, synthetic CC-CV with the
hold in the same step and as a separate step, a flat-plateau CC step and a lower CC step that are not holds).

### 19.5 Open questions

a. A derived CAM mass (composite × CAM %) is shown but not used. Should it become an amber suggestion that calculations use, like a mass
   read from a file?
b. `active_fraction` (an older per-experiment field, "mass fraction of active material") now overlaps with CAM %. Remove it, or fill it
   from the formulation?
c. Schema: v14 is now the formulation. The rate settings of 12e (overrides, formation confirmation) need another migration: v15, moving
   Phase 8d to v16?

### 19.6 What remains for 12e

1. Formation confirmation UI and per-experiment rate overrides (tolerance, role, merge / split steps, excluded cycles): `rate_settings_json`
   (schema, see c).
2. Retention modes (reference step) and "exclude the first cycle of each step" in the summary.
3. Asymmetric protocols: labels with both directions (`C/10 ch · 1C dis`) and the varying-direction switch.
4. Standalone CA: its own technique tag and an I–t plot (CA is still stored as cycling; inside a series it is now a hold).
5. Hold capacity as a column of the step table; dQ/dV of older imports ignoring holds detected on read (new imports already label them).
6. Section 9 warnings: step currents spread > (1+tol)², file-name C-rate vs computed, assembled-series order not from timestamps.
7. Rate capability card ☆ / Dashboard, the PlotSpec v3 version bump, Library split of an assembled series.
8. (12f) Maccor multi-step with a real file.

## 20. Universal formulation: components with roles, templates (still v14, 2026-11-05)

The three fixed fields of section 19 (CAM %, one additive, one solid electrolyte) tied the formulation to a sulfide composite. It is
now a **list of components**, each with a name, a role and a wt%:

| Item | Where |
|---|---|
| Roles: `CAM`, `conductive additive`, `binder`, `solid electrolyte`, `other`. Any number of components and roles (liquid cell `CAM (LFP) 90 % · carbon black 5 % · PVDF 5 %`, two additives, two CAMs). | `core/formulation.py` (`Component`, `Formulation.of`, `ROLES`) |
| The percentages must add up to 100 % (± 0.5): otherwise an amber warning in the editor and the header (`kabal-formulation-problem`). No CAM component, or a component without %, is also a warning. | `Formulation.problems` |
| **CAM mass for 1C = the sum of every CAM-role component**: `cam_fraction = Σ CAM % / 100` derives composite ↔ CAM masses and the 2 % mismatch flag. The stored active mass stays the only mass used in calculations. | `Formulation.cam_fraction`, `check_masses` |
| **Templates** (project-level, `app_meta.formulation_templates`, no schema change): save the current components under a name, apply to this experiment or to its batch. A batch or experiment remembers the template name (header tooltip, editor hint); deleting a template leaves what was applied. | `catalog.formulation_templates` / `save_formulation_template` / `delete_formulation_template` / `apply_formulation_template` |
| **Amber until confirmed**: a formulation Kabal applies for you is stored `confirmed: false` (header line amber, `kabal-formulation-unconfirmed`; editor *Confirm formulation*). Typing or applying a template yourself is confirmed. | `catalog.confirm_batch_formulation` / `confirm_experiment_formulation` |
| Editor: template selector (*Apply to this experiment* / *Apply to batch*), one row per component (name · role · wt% · ×), *+ Component*, *Save as template*. | `ui/metadata_editor._build_formulation_section` |
| **Migration within v14**: the stored JSON is `{"components": [{"name", "role", "pct"}], "template", "confirmed"}`. Rows written by the first v14 build (`cam_pct`, `additive_*`, `electrolyte_*`) are read as components and rewritten on every writable open (lossless, idempotent; no backup since the schema version does not change). | `formulation.from_dict` / `is_legacy`, `storage/schema.normalise_formulation_json`, `ProjectDatabase.open` |

**Your projects** (read through Kabal after writing; each backed up first as `*.pre-formulation-template_20261105.bak.batdb`; both
were still v13, so opening them also migrated them to v14 with Kabal's own `*.v13_20261105_*.bak.batdb`): template
`V2S3 composite 30/10/60` = `CAM (V2S3-based) 30 % · CNF 10 % · LPSCl 60 %` created in each, applied at batch level, unconfirmed.

| Project | Batch | Experiment | Active mass (CAM) | Derived composite (not stored) |
|---|---|---|---|---|
| bat2 | B21 | EXP-0005 T01 | 2.46 mg | 8.20 mg |
| bat2 | B21 | EXP-0006 (no cell) | — | — |
| bat2 | B22 | EXP-0003 ZQ6 | 3.39 mg | 11.30 mg |
| bat2 | B22 | EXP-0001 MP1 | — | — |
| bat2 | B23 | EXP-0002 ZQ5 | — | — |
| bat2 | B11 | EXP-0004 RC02 | 4.00 mg | 13.33 mg |
| BAT5 | B11 | EXP-0001 RC02 | 4.00 mg | 13.33 mg |

No composite mass is stored in either project, so no mismatch check applies yet. BAT5 EXP-0002…0007 have no batch and no formulation.

---

## 21. Dialog focus, formulation closed (v15), flaky layout tests, 12e (2026-11-06)

### 21.1 File dialogs give the focus back to Kabal

The dialog subprocess is owned by the Kabal window (found by its title `Kabal — Straight to the insight`, else the foreground window)
and, on OK or Cancel, hands the foreground back to it **while it still has the foreground** (AttachThreadInput + AllowSetForegroundWindow
+ SetForegroundWindow), before its hidden root window is destroyed; the app process retries once when the dialog process reports it
could not. Round-4 protections kept: topmost dialog in front, one dialog at a time. `kabal/win_focus.py`, `ui/dialogs.py`.

Tests: `tests/test_dialog_focus.py`. Unit (default run): title match, owner sent to the dialog process, retry, one-dialog lock.
`desktop` marker (new, excluded by default, `uv run pytest -m desktop`): real tk dialogs for Open / New / Save Copy / Import files /
Import folder over a stand-in "Kabal" window and a second "other program" window, cancelled by a message. With the desktop free: 5/5
passed; with the fix disabled the "other program" came to the front (bug reproduced). With the screen locked they skip; with a
program holding the focus (a full-screen game) they fail and are not meaningful.

### 21.2 Formulation closed

| Answer | Built |
|---|---|
| (a) derived CAM mass is used, amber; a stored mass wins | `catalog._apply_formulation`: without a stored active mass, composite × CAM share is the experiment's active mass (`active_mass_source = "formulation"`, unconfirmed, never written). 1C, specific values and the lists use it. Header: amber `x mg (from formulation)`; editor field amber, ✓ Confirm stores it. |
| (b) remove Active fraction | Schema **v15**: `experiments.active_fraction` and `samples.active_fraction` dropped. A value ≠ 1.0 becomes the experiment's own formulation `CAM x % · rest (old active fraction) (100−x) %`, unconfirmed — unless the formulation in use already has that CAM share, or the experiment has its own (kept). Every old value and what was done with it: `app_meta.migrated_active_fraction_v15`. Editor field removed. Dashboard metadata stamps saved before v15 still match. |
| (c) 12e = v15, 8d = v16 | v15 also adds `experiments.rate_settings_json`. GEMINI.md and PRD 8.2 updated. |

### 21.3 The experiment-layout tests

`tests/test_visual_experiment_layout.py` five times in a row: 40/40 passed (2:12–2:18 per run). Run again while a non-visual chunk ran
in parallel: once 8/8, once **2 failed** with `Page.goto: Timeout 10000ms exceeded` (one `clicked`, one `restored` case): the first
page of a fresh server builds the whole app and took more than 10 s on the loaded machine. The earlier "4 failed once" output was not
available in this session, so it cannot be confirmed to be the same failure; it fits (load from a parallel run, one or more fresh servers).
Fixes, test side only: first navigation 30 s (`test_visual_xrd._open_app`, shared), the server is waited for until it accepts
connections instead of a fixed 1 s, and the `restored` start now waits for the app to be idle before measuring (it never did). After the
fixes, under the same parallel load: 8/8.

### 21.4 12e

| Item | Where |
|---|---|
| **☆ on the Rate capability card**; Dashboard panel kind `rate_summary` (PlotSpec **v3**; v2 specs migrate unchanged). Stored: direction, units, `analysis.retention_mode`, `display.show_retention/show_grid`. The panel draws every step; excluded cycles and the formation decision belong to the experiment (a change shows the "metadata changed" badge). Edit opens the card's Analyze view. | `core/plotspec.py`, `ui/spec_capture._rate_summary_spec`, `ui/panel_render._render_rate_summary`, `ui/app.py` |
| **Exclude cycles from the per-step mean**: typed list (`7, 13-14`) and *first cycle of each step*, stored per experiment; the table shows "excluded n" under the cycles; the panel footer names them. A typo is shown and nothing is saved. | `rate.RateSettings`, `parse_cycle_list`, `excluded_summary_cycles`, `catalog.rate_settings`, `ui/experiment_view._build_rate_controls` |
| **Formation**: an amber `formation?` in the table and *Confirm formation* / *Not formation* (then *Undo*). Rejected: step 1 is a rate step and becomes the retention reference. On your BCD series no formation is suggested (step 2 does not repeat step 1's current), so the buttons stay hidden there; tested on synthetic data. | `rate.apply_rate_settings`, `cycling_render.rate_steps_for` |
| **Retention**: *vs first step* (step mean ÷ mean of the first rate step in time order; for an ascending series the same step as before) and *vs each step's first cycle* (last ÷ first included cycle of each step; every step with usable capacity, post-rate too). Legend moved below the plot: inside, it hid retention points near 100 %. | `rate.rate_summary(retention_mode=…)`, `plot_style.build_rate_summary_figure` |

Screenshots (`test-artifacts/`): `rate_12e_card.png`, `rate_12e_card_within.png`, `rate_12e_dashboard_panel.png`; values read in the
browser: `rate_12e_values.txt`.

### 21.5 Open questions

a. *vs each step's first cycle* is computed as last ÷ first included cycle per step (one value per step). Did you mean the Retention
   card vs cycle (every cycle ÷ its step's first cycle) instead, or as well?
b. *vs first step* uses the first rate step in time order; for a descending protocol that is the highest current (before: lowest
   current). OK?
c. Rejecting formation changes step 1's key (`formation:…` → `rate:…`): a panel saved with the formation chip selected loses that step.

---

## 0. Read first: what was and was not verified

| Item | Status |
|---|---|
| Real BCD files in `tests/data/rate_bcd/` | **Not available.** That folder does not exist. A folder `tests/data/rateb_bcd/` (note the extra `b`) exists but is **empty** (listed 2026-11-04). Nothing in this document about BCD files is verified against real data: every BCD statement comes from reading Kabal's code, and the BCD golden tests (section 11) wait for the files. |
| EC-Lab MB `.mpr` import | **Verified** with the two MB files in `tests/data/` (`…XCL08__03_MB_C04.mpr`, `…XCL08__05_MB_C04.mpr`), galvani 0.5.0 and `parse_biologic_mpr` (section 4.1). Both are single-rate files, so they test import, not rate splitting. |
| Maccor multi-step file | **No sample.** The only Maccor file (`2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt`) is the minimal 4-column export (PRD 7.4): no `Step`/`State`/`Cycle` columns. Maccor is designed here (section 3.3) but cannot be verified. |
| EC-Lab `.mps` settings | Read (`tests/data/mpr_settings/…ZQ6_.mps`, lines 86–104 and 278–300): MB sequences show `ctrl_type`, `Apply I/C` (`C / N`), `ctrl1_val` with unit, `N`, `charge/discharge`. Kabal does **not** parse `.mps` files today (only `.mpt` headers carry `current_mode`). |

**Action for you:** copy the BCD files (one file per current, same cell) into `tests/data/rate_bcd/` (or tell me to use `rateb_bcd/`).
Note: the current `.gitignore` rules (`tests/data/*.mpr`, …) match only the top level of `tests/data/`, so the subfolder needs its
own rule before the files are copied (section 11.4).

---

## 1. Goal and scope

Rate capability = the same cell cycled at a sequence of currents (e.g. C/20 → C/10 → C/5 → C/2 → 1C → back to C/20), reported as
capacity per rate, retention vs the lowest rate, and voltage profiles per rate.

**Principles**

1. **Rate steps come from the data**, never from the technique name or the file name: |current| per half-cycle, clustered.
2. **A rate step is a dimension of every cycling analysis**, not a separate island. A rate series is one experiment with global cycle
   numbering plus a derived `rate_step` per cycle, so profiles, dQ/dV, capacity & CE, retention and Compare work on it unchanged.
3. **Technique-agnostic:** BCD, MB, GCPL (single or linked), CP and Maccor all end up as the same canonical time series.
4. The filename C-rate (`0p05C`) is a **hint** only (PRD 6.1, GEMINI.md rule 18): it can label or cross-check, never compute.
5. 1C is **the user's definition** (theoretical capacity of the composition × mass); the **measured current** is always shown next to
   the C-rate so a wrong 1C is visible.

**Out of scope for Phase 12:** GITT / pulse techniques, Peukert or diffusion fits (b-value, Dunn), power–energy (Ragone) plots,
automatic control-cell subtraction (PRD 3, future), parsing `.mps` files (proposed as optional 12f, section 13).

---

## 2. Concepts and vocabulary

| Term | Definition |
|---|---|
| **Half-cycle current** `I_hc` | Median of |I| over the constant-current points of a half-cycle (rest excluded, CV-hold tail excluded, section 3.4). Stored per half-cycle in the derived cycle table, in A. |
| **Current cluster** | A group of half-cycles of the **same direction** whose `I_hc` agree within the tolerance (default ±5 %, relative). Charge and discharge are clustered **separately**. |
| **Rate step** | A maximal run of consecutive cycles with the same (charge cluster, discharge cluster) pair. Numbered 1…S in time order. Two steps can share a cluster (formation and recovery at C/20 are different steps with the same current). |
| **Step role** | `formation`, `rate`, `recovery`, or `other`. Auto-suggested (amber), user-editable (section 3.5). |
| **Step rate** | `I_cluster / I_1C`, where `I_1C = Q_1C / 1 h` (section 5). Label from the existing `format_c_rate_label` (`C/20`, `1C`, …). NaN when 1C is unknown; the step is then labelled by its current (`I mA`). |
| **Rate series** | An experiment whose cycles contain ≥ 2 rate steps with different clusters. Built either from several files (case a) or from one file (case b). |
| **Varying direction** | The direction whose cluster changes between steps (`discharge`, `charge` or `both`). Decides which rate labels a step in asymmetric protocols. |

The **existing** pieces this builds on (read in this session):

- `core/segmentation.py`: half-cycles from current sign + `Ns` changes + time gaps; cycles per `first_half_cycle` (PRD 6.3); C-rate per
  half-cycle = mean |I| / basis (`compute_c_rates`). `classify_step_types` labels every non-rest point `cc_*`; CV holds are **not**
  detected (`TODO` in the code).
- `core/analysis/efficiency.py`: `CycleSummaryRow` with `c_rate_label`/`c_rate_numeric`, and `detect_c_rate_blocks` (contiguous cycles
  with the same **label**). `ui/efficiency_view.py` already draws shaded rate bands from these blocks (`show_rate_bands`, PlotSpec
  `capacity_ce.display.show_rate_bands`, default true).
- Limitation of today's bands: they depend on the C-rate label, so with no basis every cycle is `—` and there is one band; they do not
  separate charge and discharge rates; a recovery step at C/20 is just another `C/20` block; tolerance is the label rounding (8 %).
  Phase 12 replaces the block source by the current-cluster steps and keeps the drawing code.

---

## 3. Detection

### 3.1 Pipeline (pure, `core/analysis/rate.py`, no Panel/DuckDB)

```
canonical time series (one experiment, global cycles)
  │ 1. per half-cycle: direction, I_hc (CC part), CV-hold flag + hold capacity, n points, duration
  │ 2. cluster I_hc per direction (log scale, single linkage, tolerance ±tol)
  │ 3. per cycle: (charge cluster, discharge cluster); transition cycles flagged
  │ 4. steps = runs of equal pairs; varying direction; roles suggested
  │ 5. apply the user's overrides (merge / split / role / excluded cycles / tolerance)
  ▼
RateProtocol { steps[], cycle→step map, clusters[], warnings[] }   (+ per-cycle `rate_step` column in the cycle table)
```

`RateProtocol` is derived on read and memoised (like the cycle summary, `compute_cycle_summary_cached`), never stored as data. Only the
user's overrides are stored (section 10).

**Clustering details**

- Work on `log(I_hc)`; sort; start a new cluster when the gap to the previous value exceeds `log(1 + tol)`. Cluster value = median of
  members. Single linkage on sorted 1-D data is deterministic and O(n log n).
- A chain of small drifts could merge two real rates; guard: if a cluster's max/min ratio exceeds `(1 + tol)²`, split it at its largest
  internal gap and warn.
- Half-cycles with fewer than `min_points` (default 10) CC points or shorter than 30 s are not clustered (shown as "too short", e.g. the
  first seconds before a cut-off); their cycle takes the step of its other half.
- EC-Lab current-range switches (`I Range` column present in the MB files, see 4.1) only change noise; the median absorbs them.
- Tolerance default ±5 % (your proposal), editable 1–20 % per experiment.

**Step boundaries inside a cycle.** With `first_half_cycle = discharge`, a protocol that changes the current between the discharge and
the charge of the same cycle gives a cycle with pair (new charge cluster, old discharge cluster). Rule: the step of a cycle is decided by
its half in the **varying direction**; a cycle whose other half disagrees with both neighbouring steps is a **transition cycle**: kept
in the step, flagged, and excluded from "mean ± sd" by default (option).

### 3.2 Case (a): one file per rate (your BCD data) — assembling a rate series

Today these files would **not** become one experiment (from reading `core/linking.py`):

1. `group_datasets_into_experiments` only unions files with the **same `base_name`** (the user stem before the EC-Lab suffix) and the
   **same description**. Files that differ by the C-rate token (`…_0p05C_ZQ6…` vs `…_0p1C_ZQ6…`) have different base names, so each
   becomes its own experiment.
2. A file whose EC-Lab suffix says `BCD` gets `technique = "bcd"` (the parser maps only `MB, GCPL, CYC, CYCLING, CA, CP` to cycling;
   linking only `MB, GCPL, CYC, CYCLING`), and `normalize_technique("bcd")` returns `None`. Consequences: no GCPL tag in the Library,
   and `merge_experiment_cycling` (which keeps only `technique == "cycling"`) would drop it. *Code reading; to be confirmed with a real
   BCD file.*
3. Ordering by time is fragile: for the MB `.mpr` samples, `header_extra["started"]` is a **date only** (`2026-09-22`, *measured*; the
   files have only the `VMP Set` and `VMP data` modules, no log module). `merge_experiment_cycling` adds `(member date − first date)`
   to members whose time restarts near 0, so two files of the **same day** get offset 0 and their points would interleave after the
   sort. Separate BCD runs most likely restart at t = 0 (to be verified).

**Design (finishes DESIGN_BACKLOG item 11 "group by EC-Lab filename root")**

*Series root.* Root = user stem (EC-Lab `_NN_TECH_Cnn` suffix removed; if the name contains `__`, the root ends there — the backlog
convention) **with the C-rate token removed** (the `0p05C` token found by `filename_tokens.parse_c_rate`). Only for grouping; nothing
is parsed into metadata beyond what Phase 11g already reads (rule 18).

*Candidate rate series* = cycling files (after the technique fix, 4.3) that share, all of:

| Cue | Rule |
|---|---|
| batch + cell ID | equal (both required; from the filename suggestion or confirmed values) |
| series root | equal, **or** the user merges manually (different description, typo: backlog item 3 "manual merge") |
| composition | equal after `composition_key` (rule 18: same cell, different electrolyte = different experiment) |
| channel | equal when both known (a different channel → not proposed, can be merged by hand) |
| mass, area | agree within 0.1 % (existing "Members disagree on active mass" warning otherwise; never block) |
| time | do not overlap; total span ≤ gap threshold (48 h default, existing) **between consecutive files**, not first-to-last (a rate test can last weeks) |
| current | each file's dominant current differs from the others (else it is a repeat at the same rate: still allowed, e.g. recovery) |

*Order* (first available, shown in the dialog with its source):
1. absolute start date **and time** from the header (`.mpt` "Acquisition started on", galvani log module when present);
2. EC-Lab sequence index `__NN_` when all files carry one (linked GCPL sequences);
3. the filename C-rate hint, ascending, **with recovery** placed after the highest rate when a rate repeats (a guess: always amber);
4. user order (drag / ↑↓ in the dialog).

*Time axis.* Each member gets `experiment_members.time_offset_s` (column exists): if the order came from real timestamps, offset =
start − series start; otherwise offset = previous member's end + one median Δt, and the gap is marked "unknown pause" (the Time
axis shows a break, no fake rest time is inserted: PRD 6.5.3).

*Result.* One experiment (`series_kind = "rate_series"`), members in `experiment_members` with `sequence_order`, merged by the
existing `merge_experiment_cycling` (fixed to honour `sequence_order` and the stored offsets instead of re-deriving offsets from dates)
and segmented once → **global cycle numbering**; the rate step of each cycle is then detected from the currents (3.1), and, for an
assembled series, each member file is at least one step boundary (a step never spans two files with different clusters; one file may
hold several steps).

*User confirmation (import dialog).* The proposed series is shown as one group (sketch 8.4) with its order, per-file dominant
current, cycles, filename hint, and conflicts; buttons: *Confirm series*, *Split* (back to separate experiments), *Move ↑/↓*,
*Add file…* / *Remove*. A series is never assembled silently when any cue is ambiguous (PRD 6.5.4); a fully consistent series (all
cues pass, real timestamps) is assembled and announced with the non-modal banner. Assembly can also be done later from the Library
(select experiments → *Assemble rate series…*) and undone (*Split series*).

### 3.3 Case (b): one file with all steps (MB, GCPL with loops, Maccor)

Nothing to assemble: the experiment already has global cycles; detection (3.1) splits by current. Specific notes:

- **EC-Lab MB:** each MB sequence (`Ns`) has its own current; `Ns` changes are already half-cycle boundaries. The current, not `Ns`, decides
  the step (one rate often uses two `Ns`: discharge and charge).
- **EC-Lab GCPL with loops:** one current per GCPL technique, so a rate test is usually several *linked* GCPL techniques = several files
  with the same root and `__NN_` (already grouped by today's linking) → behaves like case (b) after merge.
- **Maccor (designed now, implemented in 12e or later):** a full export with `Cycle`, `Step`, `State`, `Amps` provides sign and steps; a
  multi-step procedure changes `Amps` between steps → same detection. The minimal 4-column export (the only sample) has no State: sign is
  inferred from voltage (existing warning) and the step boundaries are less reliable; detection still runs, with that warning
  attached. Maccor's header `C Rate` is the instrument basis (PRD 7.4) and is shown as a cross-check against the composition 1C, not used
  as 1C unless you decide so (open question Q7). **No multi-step Maccor sample exists**; a synthetic one is used in tests until you
  provide one.

### 3.4 CC-CV holds and asymmetric protocols

- **CV hold detection (new, in `segmentation.classify_step_types`):** inside a half-cycle, after the CC part, points where |dV/dt| is below
  a threshold (default 0.1 mV/min over a 60 s window) **and** |I| has fallen below `(1 − tol) · I_cc` are `cv_charge` / `cv_discharge`.
  `I_hc` uses only the CC points; the hold capacity is reported separately (`Q_cv`, and `Q_cv / Q_total` in the step table). dQ/dV
  already excludes CV points (PRD 9.2) once they are labelled.
- **Asymmetric:** a protocol "charge always C/10, discharge C/10 … 2C" has one charge cluster and several discharge clusters: varying
  direction = discharge, the steps are labelled by the discharge rate, and the band label shows both (`C/10 ch · 1C dis`) in the step
  table and tooltip. If both directions vary, the label is the pair.
- Rate retention and the summary use the **varying direction's** capacity by default (discharge for the common protocol), switchable.

### 3.5 Formation, recovery, variable cycles per step

- **Variable cycles per step:** any count ≥ 1 is a step. Steps with one cycle are allowed (warning "single cycle: no sd").
- **Recovery (auto-suggested):** a step whose varying-direction cluster equals that of an **earlier** step and comes after a step at a
  higher current → role `recovery`, labelled `C/20 (recovery)`, drawn with a distinct marker in the summary (section 6.2), excluded from
  the retention reference.
- **Formation (needs your rule, Q3):** proposed default — the leading step(s) before the first rate increase are `formation` **only if** a
  later step returns to the same cluster (so a plain C/20 → C/10 → … series keeps C/20 as the first rate step). The user can mark any
  step as formation. Formation steps are excluded from the summary by default and drawn greyed in the capacity plot.
- **Exclude first cycle of each step:** a summary option (default on? Q4) because the first cycle after a current change often differs.
- Overrides per experiment: tolerance, step role, merge two adjacent steps, split a step at a cycle, exclude cycles. Stored (section 10),
  amber/confirmed like other suggestions.

---

## 4. Import coverage

### 4.1 Verified in this session (MB `.mpr`)

`uv run python <scratch probe>` on the two XCL08 MB files (galvani 0.5.0 + `parse_biologic_mpr`):

| File | galvani | Kabal | Notes (*measured*) |
|---|---|---|---|
| `…XCL08__03_MB_C04.mpr` | OK, 8711 rows | OK, technique `cycling` | columns: `flags, Ns, I Range, time/s, control/mA, Ewe/V, Ece/V, I/mA, dq/mA.h, (Q-Qo)/mA.h, Q charge/discharge/mA.h, half cycle, Energy charge/W.h, Energy discharge/W.h, Energy ce charge/W.h, Energy ce discharge/W.h, Capacitance charge/µF, Capacitance discharge/µF, step time/s`; `Ns` ∈ {0,1,2}; 4 half-cycles, all discharge (linked-technique split, PRD 6.5); `started = 2026-09-22` (date only) |
| `…XCL08__05_MB_C04.mpr` | OK, 6353 rows | OK, technique `cycling` | same columns; 3 half-cycles, all charge |

Per half-cycle median |I| agreed within the 5–95 % spread of 0.1 % (*measured*), i.e. the ±5 % default tolerance is wide for this
instrument's noise; the default stays 5 % because protocol currents in a rate test differ by ≥ 2×.

### 4.2 EC-Lab techniques (status from code reading unless marked)

| EC-Lab technique (file suffix) | Today | Rate-capability case | Needed |
|---|---|---|---|
| **MB** (Modulo Bat) | cycling (filename tag); **verified** import (4.1) | (b), also split linked files (PRD 6.5) | none for import |
| **GCPL** | cycling (filename tag); no GCPL sample in `tests/data` | (b) via linked GCPL files | verify with a sample |
| **GCPL2 … GCPL7** | **not mapped**: tag `GCPL2` → technique `gcpl2` → not cycling | (b) | add to the alias table |
| **BCD** | **not mapped**: technique `bcd` → not cycling, dropped from merge (3.2) | (a) | alias + verify columns with your files |
| **CP** (chronopotentiometry) | cycling in the parser's list, **not** in linking's list (falls back to the parser's `cycling`: consistent today but by accident) | (b) if steps alternate | one shared alias table |
| **CA** | mapped to cycling in the parser (a potentiostatic technique: questionable) | n/a | review (Q8) |
| **CCCV** / CC-CV in MB | no separate tag known; CV holds not detected (3.4) | (b) | CV-hold detection; confirm the suffix EC-Lab writes (Q8) |
| **CV, PEIS, GEIS, OCV** | cv / eis / ocv | n/a | none |
| Files **without** an EC-Lab suffix | content: any non-zero current → cycling | (a) or (b) | none |

`galvani` does not report the technique name; Kabal reads it from the filename suffix only, and the PRD forbids reverse-engineering the
binary settings (PRD 7.3). This is fine for Phase 12 because detection uses the currents.

### 4.3 Changes (implementation, not this round)

- One alias table in `core/techniques.py` used by the parser, `detect.py` and `linking.py` (today three separate lists):
  `BCD, GCPL, GCPL2-7, MB, CP, CYC, CYCLING → cycling`; keep the original tag in `header_extra["ec_lab_technique"]` and show it in the
  Library tag tooltip (`GCPL · BCD`).
- `detect.py` header keywords for `.mpt`: add `battery capacity determination` (exact EC-Lab wording **to verify** with a BCD `.mpt`).
- A one-off migration re-tags already-imported datasets whose technique is an alias (section 10).
- If galvani fails on a BCD column ID, the existing "export as .mpt" message appears; we then register the column like
  `EXTRA_VMP_COLUMN_TYPES` **only** after checking the `.mpt` export of the same file (rule 4).

---

## 5. C-rate definition (1C)

**Definition (yours):** `Q_1C [mAh] = q_theo(composition) [mAh/g] × m [g]`, `I_1C = Q_1C / 1 h`, step rate = `I_step / I_1C`.

The mass `m`: you wrote "mAh/g **of composite** × **active** mass". These only multiply consistently if the composition's mass is the
mass the capacity refers to (e.g. the V₂S₃–Li₂S composite *is* the active material and its mass is what EC-Lab's "mass of active
material" holds). Proposal: each composition entry says which mass it refers to (`active` or `composite`, default `active`), and the
experiment's matching mass is used (`active_mass_g`, or `composite_mass_g`). **Q1** confirms.

**Storage.** Today the "Composition dictionary" (Project ▾) is a list of parser terms in `app_meta["composition_terms"]` (LFP, LPSCl,
…), not per-composition data. Phase 12 adds a **compositions table** (section 10) shown as a second section of the same dialog:

```
Composition dictionary
 ┌ Known terms (parser) ─────────┐   ┌ Compositions ─────────────────────────────────────────────────────┐
 │ LFP                           │   │ Composition       q_theo (mAh/g)  per      source   used by      │
 │ LPSCl  …                      │   │ V2S3-Li2S 1-1M    [ q1 ]          active ▾ user     N experiments│
 └───────────────────────────────┘   │ TiS2              [ q2 ]          active ▾ helper   N experiments│
                                     │                          [Compute from formula…]  [+ Add]      │
                                     └────────────────────────────────────────────────────────────────────┘
```
(values above are placeholders, not computed.)

**Precedence for an experiment's 1C** (proposal, **Q2**): experiment value typed by the user > composition dictionary > file
(`nominal_capacity_mAh` or EC-Lab C/N basis, amber). Today `parse_biologic_mpr` derives `theoretical_capacity_mAh_g` from the file's
battery capacity ÷ active mass (`theoretical_capacity_source = "file"`); that stays as the last fallback. The experiment's
`theoretical_capacity_*` fields keep their role; a new source value `composition` marks an inherited value. Changing the dictionary
updates every experiment that inherits it (with a banner "1C changed for N experiments").

**Formula helper (optional).** Per component i: `q_i = n_i · F / (3.6 · M_i)` mAh/g (F = 96485.33212 C/mol, M from the formula with a
standard atomic-weight table in `core/`, no new dependency), `n_i` entered by the user (never guessed); composite
`q = Σ w_i q_i` with mass fractions `w_i`. If the composition gives a ratio (`1-1M`), the dialog asks whether it is molar or mass (Q5)
and converts molar → mass with `M_i`. The helper shows each `M_i`, `q_i`, `w_i` and the result, and writes `source = helper` plus the
inputs (so it can be re-opened).

**Always visible:** every place that shows a step's C-rate also shows its measured current (`C/10 · I mA` style, I = the
cluster median), and the step table shows `I_step / I_1C` next to the filename hint; a hint that differs from the computed rate by
> 10 % gets an amber "filename says 0.05C, current gives C/x" note. When 1C is unknown: steps are labelled by current, the C-rate x-axis
is BLOCKED with *"1C undefined: set the theoretical capacity of {composition}. [Set 1C]"*.

---

## 6. Rate-specific plots

### 6.1 Capacity vs cycle with rate bands (extends `capacity_ce`)

Specific (or nominal / areal) capacity vs **global** cycle, CE (%) on the secondary axis (existing figure). New:
- bands from the detected steps (not from C-rate labels), alternating light greys (status colours are never used for data, PRD 11.5);
  label at the top of each band: `C/20` (two lines when space allows: `C/20` / `I mA`); recovery band labelled `C/20 ↺`; formation
  greyed with `formation`;
- transition cycles drawn hollow; excluded cycles drawn as `×`.

### 6.2 Rate summary (new kind `rate_summary`)

- x: rate (log axis; or current density / specific current, section 7), y: mean ± sd of the chosen capacity per step (error bars),
  secondary y or separate panel: retention % vs the **lowest-rate rate step** (default; or the first rate step);
- recovery step a separate marker (open symbol) at its rate, not joined to the line; formation excluded by default;
- options: exclude first cycle of each step; exclude transition cycles; direction (discharge / charge / varying); statistic mean ± sd
  (sd = sample sd, n − 1; n = 1 → no bar);
- multi-experiment (Compare): one line per experiment, Okabe-Ito colours.

### 6.3 Voltage profiles per step

One representative cycle per step, overlaid, coloured by rate (sequential colormap, low rate light → high rate dark, colorbar labelled in
the chosen rate unit); legend `0.05C (cycle 3)`. This is **not a new kind**: it is the profile kind with the cycle selector in *By rate*
mode (section 8), so dQ/dV gets it for free.

---

## 7. X-axis options (summary plot, band labels, tooltips)

| Option | Value | Requires | If missing |
|---|---|---|---|
| C-rate | `I / I_1C` | 1C (section 5) | BLOCKED, *[Set 1C]* |
| Current density | `I / A` in mA/cm² | `area_cm2` | BLOCKED: *"Electrode area unknown. [Enter area]"* (existing message, PRD 10) |
| Specific current | `I / m` in mA/g | the mass of 5 (active or composite) | BLOCKED: *"Active mass not found… [Enter mass]"* |

`area_cm2` **already exists** in the metadata (experiment column `area_cm2` + `area_source` / `area_confirmed`, and the `.mpr` VMP
settings provide it: `0.785 cm²` read from the XCL08 MB files in this session), so no new field is needed. Unconfirmed mass/area →
WARNING banner as today.

---

## 8. Integration with all cycling analyses (the central part)

### 8.1 Data model

- A rate series is **one experiment** (`EXP-xxxx`) with global cycles 1…N. The derived cycle table (`CycleSummaryRow`) gains
  `rate_step: int | None`, `step_role`, `i_charge_A`, `i_discharge_A`, `is_transition`; the time series gets a derived `rate_step` column
  through the cycle → step map (cheap join on `cycle`, computed on read like `capacity_Ah`).
- Experiments without a second cluster have one step: the selector's *By rate* entry is hidden for them (no change for today's users).
- Applies to any technique and to Maccor once imported, because it reads only the canonical columns.

### 8.2 Cycle selector: `All | One | Pick… | By rate`

*By rate* shows, for the current experiment:
- a step checklist (all ticked by default; formation unticked): `☑ C/20 · I1 · cycles a–b`, …, `☑ C/20 ↺ · cycles x–y`;
- *Representative cycle*: `last` (default, **Q6**) | `second` | `first` | `cycle # in step [n]`; if a step has fewer cycles than n, its last
  cycle is used and the legend says so;
- colour by rate (sequential), legend `0.05C (cycle 3)`, colorbar or legend (legend when ≤ 8 steps).

Direction (Both/Charge/Discharge) and every other control keep working; dQ/dV uses the same cycles; the EIS card follows the chosen
cycles as it does for *Pick…* (spectra after those cycles).

### 8.3 Retention

Retention gains `Reference: Cycle n (today) | Series first cycle | First cycle of each step`. With *each step*, every cycle is divided
by the first (non-excluded) cycle of its own step: within-step fade per rate. *Series first cycle* = cycle 1 of the series (formation
included or not: follows the formation toggle).

### 8.4 UI sketches

Experiment view, side panel of the expanded profile plot (By rate):

```
┌ Voltage profile ─────────────────────────────────────────────── ☆  ⤢ ┐
│ Cycles  [All][One][Pick…][By rate]          │   V                     │
│ Steps                                        │   │╲ C/20 (cycle c1)    │
│  ☐ formation  C/20 · I1 · cycles …           │   │ ╲╲ C/10 (cycle c2)  │
│  ☑ C/20  · I1 · cycles …                     │   │  ╲╲╲ C/5 (…)         │
│  ☑ C/10  · I2 · cycles …                     │   │   ╲╲╲╲ 1C (cycle c5) │
│  ☐ C/5   · I3 · cycles …                     │   └────────────── Q     │
│  ☑ 1C    · I5 · cycles …                     │   colour = C-rate ▮▮▮▮  │
│  ☑ C/20↺ · I1 · cycles …                     │                         │
│ Representative  [last ▾]                     │                         │
│ Direction [Both][Charge][Discharge]          │                         │
│ 1C = [Q] mAh (V2S3-Li2S, dictionary) [edit]  │                         │
└──────────────────────────────────────────────┴─────────────────────────┘
```
(I1…I5, Q and the cycle numbers are placeholders, not data.)

Import dialog, proposed rate series:

```
Rate series  B22 · ZQ6 · V2S3-Li2S 1-3M     order: from header times ✓        [Confirm series] [Split]
 #  file (hypothetical names)              I (measured)  hint   cycles  start
 1  …_0p05C_ZQ6_01_BCD_C13.mpr             I1            0.05C  n1      date time  ↑↓  ✕
 2  …_0p1C_ZQ6_01_BCD_C13.mpr              I2            0.1C   n2      date time  ↑↓  ✕
 …
 ⚠ order of files 3 and 4 inferred from the filename C-rate (no time of day in .mpr): check
```

Compare, side panel:

```
Plot  [Profile][dQ/dV][Capacity & CE][Retention][Rate summary]
Cycles [All][One][Pick…][By rate]
  Match steps across experiments by:  (•) rate (±tol)  ( ) step number
  Rates:  ☑ 0.05C  ☐ 0.1C  ☐ 0.2C  ☑ 1C   ☐ recovery
  Representative [last ▾]
```
→ e.g. dQ/dV at 0.1C of cell A vs B: tick only `0.1C`; one curve per experiment (colour by experiment, Okabe-Ito), legend
`B22 · ZQ6 · 0.1C (cycle 8)`. An experiment without that rate is listed as excluded with the reason (PRD 10, partial plotting).
Matching by rate uses each experiment's own 1C; when 1C is unknown for one of them, matching falls back to current and says so.

### 8.5 Experiment card, "Analyze" view, Compare, Dashboard

- **Experiment view card** "Rate capability" (only when the experiment has ≥ 2 rate steps): the summary plot (6.2) + a compact step table
  (step, role, rate, measured I ch/dis, cycles, mean Q ± sd, retention %, CV-hold share). It takes the right half of the EIS row, or a new
  row if that half is reserved for CV (**Q9**). The Capacity & CE card shows the new bands automatically.
- **Analyze (expanded) view** of the rate card (Expand, like every card): tabs *Steps* (editable table: role, merge with next, split at
  cycle, exclude cycles, tolerance; amber until confirmed, *Confirm steps*), *Summary*, *Capacity vs cycle*, *Profiles by rate*,
  plus CSV export of the step table. (I read "Analyze view" as this expanded view; **Q10** if you meant something else.)
- **Compare:** new plot type *Rate summary*; *By rate* in the cycle selector of Profile / dQ/dV; Capacity & CE and Retention with bands
  per experiment (bands drawn only when one experiment is shown, otherwise markers per step to avoid overlapping bands).
- **Dashboard ☆:** every one of these plots goes through the existing *Add to dashboard* dialog; the PlotSpec carries the fields below.

### 8.6 PlotSpec changes (spec v2 → v3)

| Where | Field | Values / default |
|---|---|---|
| `KINDS` | new kind `rate_summary` | — |
| `CycleSelection.mode` | add `by_rate` | `CYCLE_MODES = ("all","one","pick","by_rate")` |
| `CycleSelection` | `rate_steps: tuple[str,…]` | step keys (below); empty = all rate + recovery steps |
| `CycleSelection` | `representative: str` | `last` \| `second` \| `first` \| `nth` (default `last`) |
| `CycleSelection` | `representative_n: int` | 1 |
| `CycleSelection` | `match_by: str` | `rate` \| `step` (Compare; default `rate`) |
| `analysis` (all cycling kinds + rate_summary) | `rate` group | `tolerance_pct` (5.0), `include_formation` (false), `exclude_first_cycle` (Q4), `exclude_transition` (true), `direction` (`varying`\|`charge`\|`discharge`) |
| `analysis.retention` | `reference_mode` | `cycle` (today) \| `series_first` \| `step_first` |
| `analysis.rate_summary` | `x_axis` | `c_rate` \| `current_density` \| `specific_current` |
| `analysis.rate_summary` | `retention_ref` | `lowest_rate` \| `first_step` |
| `display.capacity_ce` | `show_rate_bands` (exists), `band_labels` | `rate` \| `current` \| `both` |
| `display.rate_summary` | `show_retention`, `show_recovery`, `log_x` (true), grid, legend | — |
| `provenance` | `rate_detect_version`, `one_c_basis` per experiment (value + source) | badge "1C changed since saved" when it differs |

*Step key* = `"{role}:{rate rounded to 3 significant figures}"` (e.g. `rate:0.05`, `recovery:0.05`), so a saved panel survives
re-detection and matches across experiments; when 1C is unknown the key uses the current (`rate:I=<current in A, 3 s.f.>`). Migration v2→v3: pure
`setdefault`s (no behaviour change for existing panels). Unknown future fields are already preserved (`extra`).

---

## 9. Requirements and warnings (additions to PRD 10)

| Situation | Level | Message |
|---|---|---|
| By rate / rate summary with 1 detected step | BLOCKED | *"Only one current found in this experiment (± 5 %). Rate steps need at least two."* |
| C-rate axis, 1C unknown | BLOCKED | *"1C undefined: set the theoretical capacity of {composition}. [Set 1C]"* |
| 1C from file, unconfirmed | WARNING | *"1C taken from the file ({x} mAh) — confirm or set it per composition. [Confirm] [Set]"* |
| Filename hint ≠ computed rate (> 10 %) | INFO per step | *"File name says 0.05C; the current gives C/x with 1C = {Q} mAh."* |
| Cluster wider than (1+tol)² | WARNING | *"Currents of step n vary by x %: check the protocol or the tolerance."* |
| Assembled series, order not from timestamps | WARNING (until confirmed) | *"File order inferred from {source}; confirm in the series editor."* |
| CV hold > 20 % of half-cycle capacity | INFO | *"Step n: x % of the charge capacity comes from the CV hold."* |

---

## 10. Schema changes

GEMINI.md: v13 is the current schema (`CURRENT_SCHEMA_VERSION = 13`, read in `storage/schema.py`) and **v14 is reserved for Phase 8d**
(`figure_styles`). Phase 12 therefore takes **v15** if 8d lands first, or v14 if you want Phase 12 before 8d (**Q11**). Real migration
with the automatic backup (like v12).

| Change | Detail |
|---|---|
| new table `compositions` | `composition_key VARCHAR PK` (the `composition_key()` form), `display VARCHAR`, `theoretical_capacity_mAh_g DOUBLE`, `mass_basis VARCHAR DEFAULT 'active'`, `source VARCHAR` (`user` \| `helper`), `helper_json VARCHAR` (components, n, M, fractions, ratio kind), `notes VARCHAR`, `updated_at VARCHAR` |
| `experiments` | `series_kind VARCHAR DEFAULT 'single'` (`single` \| `linked` \| `rate_series`); `rate_settings_json VARCHAR` (tolerance, overrides: roles, merges, splits, excluded cycles, confirmed flag); `theoretical_capacity_source` gains the value `composition` (no DDL change) |
| `experiment_members` | `order_source VARCHAR DEFAULT 'time'` (`time` \| `sequence` \| `hint` \| `user`); existing `sequence_order`, `time_offset_s`, `cycle_offset` are reused |
| `datasets` | no DDL change; migration rewrites `technique` of alias tags (`bcd`, `gcpl2`…) to `cycling` and stores the original in `header_extra_json.ec_lab_technique`, then marks affected experiments for re-merge |
| `timeseries` | **no change**: `rate_step` is derived on read |
| `app_meta` | `rate_tolerance_default_pct` (project default) |

`dashboard_panels` keep their JSON; the PlotSpec migration (v2→v3) runs in memory on open (existing mechanism).

---

## 11. Test plan

### 11.1 Synthetic (committed, known answers)

A generator `tests/rate_synth.py` builds canonical time series with exact CC segments (capacity = I·t):
1. symmetric C/20, C/10, C/5, C/2, 1C, 2C, C/20 with 5 cycles each → 7 steps, roles (rate ×6, recovery), cycle ranges exact;
2. variable cycles per step (1, 3, 10) and a single-cycle step (sd = NaN, warning);
3. asymmetric (charge fixed, discharge varies) → steps by discharge, labels with both;
4. CC-CV charge: CV tail with exponential current decay → `I_hc` equals the CC current, hold capacity equals the integral of the tail;
5. formation (2 × C/20) + rate + recovery → formation suggested only when the series returns to C/20;
6. noise ±0.5 % and current-range switches → same steps; drift that chains two rates → split + warning;
7. step change between the two halves of a cycle → transition cycle flagged;
8. tolerance edges: currents 4.9 % and 5.1 % apart;
9. assembly (case a): 5 single-rate frames restarting at t = 0, date-only stamps on the same day → order from sequence/hint/user, offsets
   monotonic, no interleaving (regression test for the date-only offset issue, 3.2);
10. 1C helper: `q = nF/(3.6 M)` for a one-component formula and a two-component mass-weighted mix against hand-computed values (computed in
    the test from the formula, not typed in);
11. PlotSpec v2 → v3 migration and round-trip; step keys stable after re-detection;
12. Maccor full export (synthetic `Cycle/Step/State/Amps`) with three current steps.

### 11.2 Real MB files (existing, local)

The two XCL08 MB files: one cluster per direction, a single step, *By rate* hidden — guards against false steps from noise.

### 11.3 Golden tests with your BCD files (when they are in `tests/data/rate_bcd/`)

Following the Phase 9d.1 pattern (`tests/_golden_local/`, never committed; tests skip with a clear reason when the files are absent):
1. **Import:** each file imports through galvani + Kabal; report columns, rows, technique tag (`BCD` → `cycling`), mass, area, start
   stamp (date only or date + time). If galvani fails: stop and report (rule 4).
2. **Assembly:** the files of one cell form one proposed series; order and its source; global cycles contiguous; no time overlap.
3. **Steps:** per step the measured current, cycles and role; cross-check each file's dominant current against the filename hint × 1C
   (only as a report, not an assertion, until you approve the 1C).
4. **Capacity:** recomputed capacity vs the instrument's `Q charge/discharge` column within 0.5 % per half-cycle (PRD 13.2).
5. **Validation report** `docs/validation_rate_bcd.md`: per step mean ± sd capacity, retention, CE — for you to check against EC-Lab.
   After your approval the values become regression assertions (PRD 13.2), stored in `tests/_golden_local/rate_bcd.json`.
6. Visual tests (marked `visual`, 60 s): By rate legend text read from the figure; bands present; summary plot markers count.

### 11.4 Data hygiene

Add `tests/data/rate_bcd/` (and `tests/data/rateb_bcd/`) to `.gitignore` before the files are copied: the current rules
(`tests/data/*.mpr` …) match only the top level of `tests/data/`.

---

## 12. Module plan (where code would go)

| Module | Change |
|---|---|
| `core/analysis/rate.py` (new) | half-cycle currents, clustering, steps, roles, overrides, `RateProtocol`, summary statistics |
| `core/composition_capacity.py` (new) | atomic weights, `q = nF/(3.6M)`, mass-weighted mix |
| `core/segmentation.py` | CV-hold classification |
| `core/techniques.py` | one alias table used everywhere |
| `core/linking.py` | series root, rate-series candidates, merge honouring `sequence_order` / offsets |
| `core/analysis/efficiency.py` | `rate_step` fields in rows; bands from steps; retention reference modes |
| `core/plotspec.py` | v3 fields and kind |
| `core/requirements.py` | section 9 checks |
| `storage/schema.py`, `catalog.py` | migration, compositions CRUD, rate settings |
| `ui/…` | selector *By rate*, rate card + expanded view, import-dialog series group, composition dialog section, Compare plot type |

`core/` stays free of Panel/DuckDB (rule 3).

## 13. Proposed sub-phases (each ends with tests, ruff and your review)

- **12a** Import coverage: alias table, BCD/GCPLn tagging, migration, BCD files verified (needs the files).
- **12b** Detection core (`rate.py`, CV holds) + synthetic tests + validation report on your BCD data.
- **12c** Assembly of multi-file series (linking + import dialog + Library assemble/split).
- **12d** 1C: compositions table, dictionary dialog, formula helper, precedence.
- **12e** Plots and integration: bands, rate summary, *By rate* selector, retention modes, rate card, Compare, PlotSpec v3, Dashboard.
- **12f** (optional) Maccor multi-step verification with a real file; `.mps` reading as a cross-check of programmed currents.

---

## 14. Open questions for you

1. **Mass for 1C:** "mAh/g of composite × active mass" — is the composition's capacity per gram of the mass EC-Lab stores as "active
   material" (so `m = active_mass_g`), or per gram of composite (`m = composite_mass_g`)? Should each composition carry this choice?
2. **1C precedence:** experiment value > composition dictionary > file value — agreed? Should the file's battery capacity / C-N basis
   ever be used as 1C, or only shown as a cross-check?
3. **Formation rule:** default "leading steps are formation only when the series later returns to that current" — or should formation be
   only what you mark by hand? How many formation cycles do you usually run, and at which rate?
4. **Exclude the first cycle of each step** in the summary: on or off by default?
5. **Composition ratio** (`1-1M`, `1-3M`, `1-8M`): molar ratio, mass ratio, or something else (the `M`)? Needed for the formula helper's
   mass fractions — or would you rather type the mass fractions?
6. **Representative cycle** for *By rate*: last cycle of the step by default, or the second?
7. **Maccor `C Rate` header:** use as 1C when no composition value exists, or only as a cross-check?
8. **EC-Lab techniques:** which ones do you actually use besides MB and BCD (GCPL, GCPL2–7, CP, a CC-CV technique)? What suffix does EC-Lab
   write for your CC-CV runs? Should `CA` (potentiostatic) stay mapped to cycling?
9. **Rate card placement:** right half of the EIS row (reserved for the future CV card, `DESIGN_BACKLOG.md` §9) or a new row?
10. **"Analyze view":** did you mean the expanded card view (my reading), or a new top-level view?
11. **Schema order:** Phase 8d (v14) first and Phase 12 at v15, or Phase 12 first?
12. **BCD files:** please copy them into `tests/data/rate_bcd/` (the folder does not exist; `tests/data/rateb_bcd/` is empty). Are they
    `.mpr` only, or do you also have `.mpt` exports (these carry the start **time**, which fixes the ordering problem of 3.2)?
13. **Separate BCD runs:** does each BCD file restart time at 0, and are the files of one series run back-to-back on the same channel
    (or could a cell be moved between channels mid-series)?
14. **Recovery:** is a return to the lowest rate always the last step, or can there be several recoveries (e.g. after 1C and after 2C)?

## 22. Retention reference cycle per experiment (2026-11-17, unattended run)

User's request: a partial first cycle made retention read 3000 %. Built:

* **Rule** (`ui/retention_reference.py`, core `core/analysis/retention_ref.py`), per experiment, in this order: the plot's fixed
  cycle (Retention box: untick "Each experiment's own reference cycle" and type one cycle for every experiment) → the cycle a
  dashboard panel saved for that experiment → the experiment's stored reference → the suggestion.
* **Suggestion**: cycle 1 is *partial* when its capacity (on the retention basis) is below **50 %** of the median capacity of the
  experiment's cycles (proposal, `PARTIAL_FRACTION`); then the first cycle that is not partial ("first full cycle"). Amber until
  confirmed; nothing is stored silently. Otherwise cycle 1, not amber.
* **Warning**: retention above **110 %** (`HIGH_RETENTION_PCT`) adds "Retention reaches … % (> 110 %): check the reference cycle".
* **Stored per experiment** in `experiments.rate_settings_json` (`RateSettings.retention_ref_cycle`, `retention_ref_confirmed`;
  no schema change). The Experiment view's Analyze ▸ Retention box shows the experiment's reference, a cycle box, "✓ Confirm" and
  "Use the suggestion" (forget the stored cycle).
* **PlotSpec** (v4): `analysis.reference_cycle` 0 = each experiment's own; `analysis.reference_cycles` = `{experiment id: {"cycle"}}`
  saved with a panel when the plot uses each experiment's own reference, so the panel keeps its look.
* **Where**: the Experiment card (footer: one line per experiment, amber while suggested / unconfirmed or > 110 %), Compare (the same
  lines under the Retention plot), the Dashboard (the lines as footnotes, the amber ones also as notes).
* **Bug found on the way**: the Experiment card computed its retention against cycle 1 whatever the Reference cycle box said (the
  rows were computed with the default and the figure only plots `retention_pct`); the reference now goes into the rows.
* The card title "Retention vs cycle 1" became "Retention" (the footer names each experiment's reference).

**Decisions taken unattended.** 50 % of the median as "partial" and 110 % as the warning are proposals. The views' default is now
"each experiment's own reference" (was: cycle 1 for every experiment); a dashboard panel saved before keeps its fixed cycle
(`reference_cycle` stays as stored). Retention is the only relative cycling plot (the rate card's retention has its own
`retention_mode`, unchanged). The legacy Properties ▸ Efficiency tab keeps its own reference box (not changed).

**Screenshots at 1280 px** (`test_visual_retention_reference.py`, synthetic cell: cycle 1 = 3 % of a full discharge, cycles 2–6 fading
1 % per cycle; read in this session): `retention_ref_1280_card.png` — the Retention card from cycle 2 at 100 % down to 96 % at cycle 6,
footer in amber "B22 · ZQ6: retention vs cycle 2 (first full cycle, suggested): cycle 1 is partial (3 % of the median capacity): first
full cycle 2", then "Active: discharge" and "Current: 1 mA". `retention_ref_1280_analyze.png` — the Analyze view with the Retention box:
"Each experiment's own reference cycle" ticked, the same amber line, "This experiment's reference cycle [2]", "✓ Confirm".
`retention_ref_1280_confirmed.png` — after ✓ Confirm the line reads "retention vs cycle 2 (chosen)".

### 22.1 The thresholds are editable (2026-11-17)

The user accepted 50 % (a first cycle below it is "partial") and 110 % (the warning) and asked to make them editable. They are
**project settings** (`app_meta` keys `retention_partial_pct`, `retention_high_pct`; no schema change; `get_thresholds` /
`set_thresholds` in `core/analysis/retention_ref.py`; defaults 50 and 110, invalid or out-of-range stored values give the defaults).
The Retention box (Experiment, Analyze and Compare) has two fields, "Partial cycle below (% of the median capacity)" (1–99) and
"Warn when retention exceeds (%)" (100–1000); a change is stored and the plot is drawn again, so the suggested cycle and the amber
warning follow. The warning text quotes the threshold in force.

## 23. Cycle numbering and the reference-cycle controls (2026-11-17, second unattended run)

**Treat cycle N as cycle 1** (`core/analysis/cycle_origin.py`, `ui/cycle_numbering.py`). Per experiment, N = 1 is the file's numbering.
* **Stored** in `rate_settings_json` (`RateSettings.first_cycle`, `first_cycle_confirmed`; no schema change). **PlotSpec**:
  `analysis.cycle_origins` = `{experiment id: {"cycle": N}}` on profile, dQ/dV, capacity & CE, retention and the rate card (only the
  renumbered ones), so a ☆ panel keeps its numbering; the panel's value replaces the experiment's own (applied to the file's cycles).
* **Where it acts**: at the catalog. `get_timeseries` / `get_experiment_timeseries` return the frame renumbered (`cycle = original −
  (N − 1)`, rows of earlier cycles dropped, rests with `cycle ≤ 0` kept, the file's number in `cycle_original`), so every cycling plot,
  the rate steps and the retention follow with no change of their own. **XRD and EIS read the file's own numbering and every row**
  (`apply_origin=False`): scan potentials are interpolated from the cycling rows by time. Storage operations (merge, dedup) are raw too.
* **Tooltips and exports**: the hover of a renumbered experiment's curves says "File cycle = cycle + k" (`add_file_cycle_hint`,
  idempotent on cached figures); the figure carries `meta.file_cycle_shifts` and the source CSV header names the shift.
* **Controls**: a "Cycle numbering" box in the Cycles section of Analyze and Compare, one row per plotted experiment: "Treat cycle […]
  as cycle 1"; amber suggestion when cycle 1 is partial (below the project's partial threshold of the median capacity, computed on the
  file's own cycles), "Use cycle N", "✓ Confirm" (unconfirmed stays amber), "Reset to the file's numbering".
* **Not built:** the **greyed earlier cycles option** (earlier cycles are hidden only). Rate settings keyed by cycle (excluded cycles,
  the stored retention reference) count the cycles as numbered now: changing N moves them.

**The reference-cycle controls were hard to find** (the old Retention box showed a checkbox and a number box only when unticked). The
Retention options now start with **"Reference cycle [Auto (each experiment) ▾ / 1 … N]"** and **"☐ Skip partial first cycle"**
(`retention_skip_partial`, PlotSpec `analysis.skip_partial_first`, default on = the suggestion of §22; off = the first cycle with a
capacity, with the > 110 % warning). They drive the older widgets (kept, hidden). Capacity & CE and the Rate card have no reference
cycle; their options carry the Cycle numbering box (it sits in the Cycles section shown for every cycling plot).
