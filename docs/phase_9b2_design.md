# Phase 9b.2 — DRT evolution inside the DRT tab (Step 0: design only)

Status 2026-10-23: **design for approval; no app code written.** The tracking rule was run on the local ZQ6 and T02 data with a scratch script (not committed, not app code); results are in section 6.

The DRT tab of the EIS workspace gets a view selector `[ Overlay | Cascade | Heatmap | Peak tracking ]`. *Overlay* is today's plot, unchanged. All four views show the spectra selected by the workspace (All / One / Pick…; one source of truth, `ExperimentView`), use the same labels (`ui/eis_labels.py`) and the same DRT results (`drt_results` cache, `EISAnalysisService.drt`).

Common rules:
- **No physical meaning is attached** to any peak or track (as in 9b.1). Track names are the user's.
- Spectra are grouped by the label prefix: `After discharge N` (discharge panel), `After charge N` (charge panel). `Before cycling` is a reference (see 6.4 and open question 3).
- Order is always by time (`time_s`), which is cycle order.
- A view that needs more spectra than selected says so in the plot area (message figure, as the DRT overlay does when nothing is computed); it never silently falls back.

---

## 1. Cascade

Stacked DRT curves, one per spectrum, vertical offset `k · step`, `k = 0, 1, …` in time order (earliest at the bottom).

- **Offset:** `step` defaults to 0.6 × the largest peak height of the shown curves (auto), with an "Offset" number input (Ω) to override. The y axis shows no absolute ticks (offsets make them meaningless); a **scale bar** of 1 γ-unit (Ω, value printed) is drawn at the left. x = log10 τ with the f_c axis on top (same as Overlay).
- **Labels:** the physical spectrum label (`After discharge 3 · -0.52 V`) at the right end of each curve, in the curve colour. No legend.
- **Colour:** two hues, discharge and charge (the Okabe-Ito pair used elsewhere), lightness darker with later cycle. `Before cycling` in grey.
- **Same λ:** recommended (curves are compared) and ON by default as in Overlay, but not required; with different λ each label gets ` · λ=1e-7` appended.
- **Peaks / sensitivity:** Peaks checkbox marks robust peaks on each curve (small markers). Sensitivity is disabled (it exists for one spectrum only).
- One spectrum shown → message "Cascade needs at least 2 spectra".

## 2. Heatmap

x = spectrum (selector **Cycle | E_dc | Time**), y = log10 τ with f_c on a second axis (right), colour = γ (Ω). Discharge and charge are **two stacked panels** (discharge on top) sharing y and the colour scale.

- **Same λ is required.** Colour differences between columns must come from the sample, not from different regularisation. In the DRT section the "Same λ for all spectra" checkbox is forced ON and disabled while Heatmap is the view, with the note *"Heatmap needs the same λ for every spectrum, otherwise colour differences would mix sample changes with regularisation changes."* If cached results use different λ, the heatmap recomputes with the common λ (cache is keyed by λ, so repeated use is cheap). The λ used is printed under the plot, with the "not found" note when relevant.
- **Discrete columns, no interpolation between spectra.** One column per spectrum, drawn as a rectangle (Plotly `Heatmap`, `zsmooth=False`, small `xgap`). x positions are *ordinal* (equal-width columns in time order); tick labels show the selected quantity (cycle N / E_dc / time in h), and hover shows all three. A permanent note under the plot says *"Each column is one measured spectrum; nothing is interpolated between spectra. Column spacing is by order, not by value."* If ≥ 12 spectra per panel the user may switch on **"True x spacing"**: columns are placed at their real x (cycle, E_dc or time) with widths from the neighbours, still no smoothing; the same note is shown.
- **Common τ grid:** the stored dense γ of each spectrum covers that spectrum's own τ range (it depends on the measured frequency range). Each column is resampled by linear interpolation in log τ onto a common 400-point grid spanning the union of the ranges; outside a spectrum's own range the cell is **blank (NaN)**, not extrapolated. This is the only interpolation, and it is along τ inside one spectrum.
- **Colour:** sequential, perceptually uniform, not a rainbow; one shared scale for both panels, from 0 to the maximum γ shown; option "Colour scale: linear | sqrt" (default linear). Colour bar titled `γ (Ω)`.
- Peaks checkbox: robust peaks as small markers at the column centre.
- One spectrum per panel is allowed (one column); zero spectra in a panel → that panel shows "No spectra".

## 3. Peak tracking

Links robust peaks across spectra into tracks, then plots τ (or f_c) and R against cycle per track, discharge and charge separated.

### 3.1 The rule (proposed; tested in section 6)

Applied separately to the discharge series and to the charge series, spectra in time order, all spectra computed with the **same λ** (as Heatmap).

1. **Candidates:** *all* detected peaks of each spectrum (`derive_peaks`), each with its `robust` flag. (Linking only robust peaks was tried first and splits one physical peak into several one-spectrum tracks whenever its flag flips between spectra; see 6.2.)
2. **Link** peaks of spectrum *i* to tracks that were last seen in spectrum *i−1* or, with the gap tolerance, *i−2*, by **optimal one-to-one assignment** (Hungarian, `scipy.optimize.linear_sum_assignment`) on the cost `|log10(τ_peak / τ_last_seen)|`, allowed only if the cost ≤ **0.25 decade** (the threshold is measured against the track's *last* position, so slow drift is followed).
3. **Appearing:** an unmatched peak starts a new track. **Disappearing:** a track not matched in spectrum *i* stays open for **one** more spectrum (gap tolerance 1, drawn dashed over the gap); after that it is closed, and a later peak at the same τ starts a *new* track.
4. **Splitting / merging:** one-to-one assignment means that when two peaks fall inside the gate of one track only the closer continues it; the other starts a new track. Nothing is merged.
5. **Keep a track** when ≥ 50 % of its peaks are robust. Others are listed in the table as "not robust" (hidden in the plot by default, "Show non-robust tracks" checkbox). Robust peaks are drawn as filled markers, non-robust members of kept tracks as hollow markers.
6. **Tracks present in a single spectrum** are shown as an isolated marker (no line) and flagged "1 spectrum" in the table.
7. Parameters (advanced, collapsed): link gate (0.25 decade), gap tolerance (1), minimum robust share (50 %). Defaults are fixed by the evidence in section 6; the values used are written in every export.

The gate equals the existing robustness window (±0.25 decade, §8.9 of `phase_9b_design.md`): one rule of thumb for "the same peak".

### 3.2 Plots

For each direction (columns: discharge | charge):
- top row: **τ (or f_c) vs cycle**, one line per track (log y; selector τ | f_c);
- bottom row: **R_peak vs cycle**, same tracks and colours.
Colours cycle through the Okabe-Ito palette (8), then dash styles. `near_limit` peaks (within half a decade of the measured frequency limits) are drawn with a "!" marker, as in the Overlay table. x = cycle number (selector Cycle | E_dc | Time like the Heatmap; ordinal by default).
Below the plots, the **track table**: colour swatch, **Name** (editable), spectra present (k/n), τ range, R first → last (Ω, ΔR %), robust share, flags.

### 3.3 Renaming

The Name cell is a text input; empty = shown as `T1`, `T2`… (ordered by increasing median τ in that direction). Names are stored per experiment (section 5.1). A track gets a stored name when its median log10 τ lies within 0.25 decade of exactly one stored name band of that experiment (direction-agnostic by default, so "SE bulk" named on the discharge track also names the matching charge track; a name can be restricted to one direction in the table's overflow menu). This keeps names stable when spectra are added, removed or re-selected. A "Reset names" button clears them for the experiment.

## 4. Compare (several experiments)

All views use **one λ for all shown spectra of all experiments** (the Compare DRT overlay already does this).

- **Cascade:** one panel per experiment (small multiples side by side, shared τ axis, shared offset step, experiment name + Okabe-Ito colour in the panel title). Overlaying cascades would make the offsets unreadable.
- **Heatmap:** a grid, rows = discharge / charge, columns = experiments, one shared colour scale (default) so that experiments are comparable; option "Per-panel colour scale". Max 4 experiment columns visible; more scroll horizontally.
- **Peak tracking:** two modes, selector *Match by name | Per experiment*:
  - *Match by name* (default when at least one name exists): one panel per **track name** (τ and R rows), x = cycle, **one line per experiment** in the experiment's Okabe-Ito colour, discharge solid / charge dashed or separate columns by the Direction selector of Compare. Matching is by case-insensitive trimmed name. Unnamed tracks are not shown; a note says *"N unnamed tracks hidden — name them in the Experiment view"*. An autocomplete list offers names already used in the other experiments.
  - *Per experiment*: the Experiment-view layout for each experiment, stacked, auto-named `T1…`; no cross-experiment matching.
- Tracks and names are computed per experiment; Compare reads them, it never edits another experiment's names.

## 5. Data model, exports, mockups

### 5.1 Stored vs derived

| Item | Stored / derived |
|---|---|
| γ(τ) dense curves, γ at λ/10 and λ×10, peaks inputs | **stored** (`drt_results`, schema v8, unchanged) |
| Cascade curves, offsets | derived on read |
| Heatmap grid (common τ grid, columns) | derived on read from the stored dense γ |
| Peaks (`derive_peaks`, `robust`) | derived on read (already the case) |
| **Tracks** (links, gaps, robust share) | **derived on read**: pure function `link_tracks(series, gate, max_gap)` in `core/analysis/drt_tracking.py` (UI-free, unit-tested with synthetic peaks: drift, appearing, disappearing, gap, split). Not cached: cost is negligible (milliseconds) and it follows any change of selection / λ / KK exclusion |
| **Track names** | **stored**: new table `drt_track_names(experiment_id, log10_tau_center, half_width_decade, direction NULL|'discharge'|'charge', name, updated_at)` in **schema v9** (migration v8 → v9, no data change otherwise). One row per named band |
| View, offset, colour scale, gate/gap/robust-share | session state in `ExperimentView` (like the other `eis_*` options); the tracking parameters are also written into exports |

Names are not tied to a spectrum or a run id (those change), only to the experiment and a τ band.

### 5.2 Exports

- **Tracks CSV (long format, one file):** header lines (experiment, direction handling, λ and criterion, `lambda_found_inside_search_range`, engine version, tracking rule + gate + gap + min robust share, KK threshold / exclusion), then one row per (track, spectrum): `track_id, track_name, direction, spectrum_label, cycle, time_s, E_dc_V, tau_s, f_c_Hz, R_peak_Ohm, robust, near_limit, gap_bridged`. Spectra where the track is absent are omitted (not zero-filled).
- **Per-track CSVs (zip):** one such file per track, named `<experiment>_<direction>_<track name or Tn>.csv`, same header.
- **Heatmap CSV:** matrix, rows = common τ grid (log10 τ, f_c), columns = spectra (label, cycle, time, E_dc in header rows), blank for NaN.
- Cascade uses the existing DRT spectrum export (DRTtools-format and CSV); figure export (SVG / PNG) as for the other plots.

### 5.3 Mockups (ASCII)

DRT tab, Peak tracking view (workspace side panel left, plot area right):

```
┌ EIS workspace ─────────────────────────────────────────────────────────────┐
│ [Nyquist][Bode][KK][DRT]                                                    │
│ ┌ side panel ───────┐ View: (Overlay)(Cascade)(Heatmap)(●Peak tracking)     │
│ │ Spectra: All▾ ‹ › │ ┌ Discharge ─────────────┐ ┌ Charge ────────────────┐ │
│ │ KK 1 %  ☐ excl.   │ │ τ(s)                    │ │ τ(s)                    │ │
│ │ ── DRT ──         │ │ 1e0 ·T9──●──●──●──●     │ │ 1e0 ·T5──●──●──●        │ │
│ │ Compute DRT       │ │ 1e-1·T8──●──●──●──●     │ │ 1e-1·T4──●──●──●        │ │
│ │ λ: GCV+tol  [1e-7]│ │ 1e-2·T7──●──●──●──●     │ │ 1e-2·T3──●──●──●        │ │
│ │ ☑ Same λ (locked) │ │ 1e-6·T1──●──●──●──●     │ │ 1e-6·T1  -  ●──●        │ │
│ │ x: Cycle▾  y: τ▾  │ │       1   2   3   4     │ │       1   2   3  cycle  │ │
│ │ ☑ Peaks           │ ├─────────────────────────┤ ├─────────────────────────┤ │
│ │ ▸ Tracking params │ │ R(Ω)  ●──●──●──● (T9)   │ │ R(Ω) ●──●──● (T5)       │ │
│ │ Export: tracks CSV│ │       ●──●──●──● (T8)   │ │      ●──●──● (T4)       │ │
│ │  per-track (.zip) │ └─────────────────────────┘ └─────────────────────────┘ │
│ └───────────────────┘ Track  Name         k/n  τ range        R first→last   │
│                       T9     [SE bulk   ]  4/4  0.40–0.42 s    23.7→28.6 Ω    │
│                       T8     [          ]  4/4  0.10–0.11 s    21.2→23.9 Ω    │
└─────────────────────────────────────────────────────────────────────────────┘
```

Heatmap view (discharge over charge, shared colour scale, f_c axis on the right):

```
 log10 τ │ f_c(Hz)          Discharge
   0.0 ─ │ ▒▒▓▓▓▓▓▓▓▓      ┌─────┬─────┬─────┬─────┐   ▇ γ (Ω)
  -1.0 ─ │ ▒▒▒▓▓▓▓▓▓▓      │ ░░▒ │ ░░▒ │ ░░▒ │ ░░▒ │   ▆
  -2.0 ─ │ ▒░░▒▒▒▒▒▒▒      │ ░▒░ │ ░▒░ │ ░▒░ │ ░▒░ │   ▃
  -6.0 ─ │ ░▒░░░░░░░░      └─────┴─────┴─────┴─────┘   ░
            cycle           1     2     3     4
                             Charge
                           ┌─────┬─────┬─────┐
                           │  1  │  2  │  3  │   (each column = one spectrum)
 Same λ = 1e-7 (required). Nothing is interpolated between spectra; column spacing is by order.
```

Cascade view:

```
 γ (offset)                                              f_c (Hz) ─ top axis
   │        ╱╲                     After charge 3 · 2.00 V
   │  ─────╯  ╲___╱╲___
   │        ╱╲                     After discharge 3 · -0.54 V
   │  ─────╯  ╲___╱╲___
   │  ▮ 5 Ω   …                    After discharge 1 · -0.54 V
   └────────────────────────── log10 τ (s)
```

---

## 6. Run of the rule on the local data (ZQ6 = `B22 · ZQ6`, T02 = `B23 · T02`)

Method: the 8 (ZQ6) and 11 (T02) spectra were imported into a temporary project, DRT computed with the 9b.1 defaults (GCV + 10 %, KK exclusion off, **same λ** for all spectra of the experiment); both experiments ended with **λ = 1e-7**. Peaks and `robust` flags from `DRTResult.peaks()`. Gap tolerance 1. All numbers below were computed by the scratch script; R is `r_peak_Ohm`. `*` = robust peak.

### 6.1 Spectra and peak counts (all peaks / robust peaks)

ZQ6: Before cycling 6/3; discharge 1…4: 11/7, 10/8, 7/6, 10/8; charge 1…3: 5/4, 7/4, 7/5.
T02: Before cycling 7/3; discharge 1…5: 10/8, 10/10, 10/5, 10/7, 8/5; charge 1…5: 10/6, 12/7, 11/5, 12/4, 8/7.

### 6.2 Why all peaks are linked, not only robust ones

Linking only robust peaks (first variant) gave, for ZQ6 discharge, tracks present in only 1/4, 2/4 and 2/4 spectra (T4, T5, T6); the peak at τ ≈ 8.1e-3 s is robust in discharge 1 and 2 but not in 3 and 4, so it was seen in 2/4 spectra only. Linking all peaks and then keeping tracks with ≥ 50 % robust members follows it through 4/4 (robust share 50 %). Likewise T02 charge had six tracks present in a single spectrum with the first variant (T3…T8, each 1/5). The second variant is the proposed rule.

### 6.3 Gate sensitivity (tracks linked → kept)

| Gate | ZQ6 dis. | ZQ6 chg. | T02 dis. | T02 chg. |
|---|---|---|---|---|
| 0.15 decade | 13 → 10 | 7 → 5 | 14 → 11 | 19 → 8 |
| **0.25 decade** | 12 → 9 | 7 → 5 | 11 → 9 | 12 → 6 |
| 0.35 decade | 12 → 9 | 7 → 5 | 11 → 9 | 12 → 6 |

0.15 splits real tracks (T02 charge: 19 linked); 0.25 and 0.35 give the same tracks on these data, so 0.25 (the existing robustness window) is kept.

### 6.4 Tracks found (gate 0.25, gap 1, kept = robust share ≥ 50 %)

**ZQ6, discharge (4 spectra: After discharge 1…4).** R in Ω per spectrum, `-` absent.

| Track | In | τ range (s) | f_c range (Hz) | R per spectrum |
|---|---|---|---|---|
| T1 | 4/4 | 5.30e-7 … 5.83e-7 | 2.73e5 … 3.00e5 | 1.6* 1.5* 1.6* 1.7* |
| T2 | 4/4 | 3.02e-6 … 3.64e-6 | 4.37e4 … 5.27e4 | 1.7* 1.7* 1.4* 1.2* |
| T3 | 4/4 | 9.78e-6 … 1.80e-5 | 8.83e3 … 1.63e4 | 1.5* 1.7* 1.5* 1.6* |
| T4 | 1/4 | 4.40e-5 | 3.62e3 | - - - 1.6* |
| T5 | 3/4 | 1.30e-4 … 1.80e-4 | 8.82e2 … 1.23e3 | 1.8 2.1* - 1.8* |
| T6 | 4/4 | 8.13e-3 … 9.36e-3 | 1.70e1 … 1.96e1 | 7.9* 7.4* 9.7 6.8 |
| T7 | 4/4 | 2.89e-2 … 3.18e-2 | 5.01 … 5.50 | 14.1* 13.7* 14.0* 14.0* |
| T8 | 4/4 | 1.03e-1 … 1.08e-1 | 1.48 … 1.55 | 21.2* 22.9* 23.3* 23.9* |
| T9 | 4/4 | 4.02e-1 … 4.22e-1 | 3.78e-1 … 3.96e-1 | 23.7* 26.0* 26.9* 28.6* |

12 tracks linked, 9 kept, 3 dropped (robust share < 50 %).

**ZQ6, charge (3 spectra: After charge 1…3).**

| Track | In | τ range (s) | f_c range (Hz) | R per spectrum |
|---|---|---|---|---|
| T1 | 2/3 | 5.56e-7 … 5.83e-7 | 2.73e5 … 2.86e5 | - 2.9* 3.0* |
| T2 | 3/3 | 7.75e-3 … 8.52e-3 | 1.87e1 … 2.05e1 | 30.0* 21.7 17.7* |
| T3 | 3/3 | 2.76e-2 … 3.03e-2 | 5.25 … 5.77 | 42.7* 31.8* 25.1* |
| T4 | 3/3 | 1.03e-1 … 1.18e-1 | 1.34 … 1.55 | 69.3* 50.6* 38.0* |
| T5 | 3/3 | 4.63e-1 … 5.09e-1 | 3.13e-1 … 3.44e-1 | 124.7* 89.2* 63.4* |

7 linked, 5 kept, 2 dropped. `Before cycling` robust peaks (not linked): τ 1.72e-2 s (R 14.4), 7.06e-2 s (R 18.2), 3.84e-1 s (R 39.0).

**T02, discharge (5 spectra: After discharge 1…5).**

| Track | In | τ range (s) | f_c range (Hz) | R per spectrum |
|---|---|---|---|---|
| T1 | 5/5 | 4.39e-7 … 4.83e-7 | 3.30e5 … 3.62e5 | 1.3* 1.1* 1.0* 1.0* 1.0* |
| T2 | 5/5 | 2.17e-6 … 2.50e-6 | 6.36e4 … 7.32e4 | 1.7* 2.0* 1.8* 1.7* 1.6* |
| T3 | 4/5 | 8.10e-6 … 9.78e-6 | 1.63e4 … 1.96e4 | 2.9 1.9* 1.8 2.1* - |
| T4 | 2/5 | 4.20e-5 … 7.38e-5 | 2.16e3 … 3.79e3 | 2.0* 1.7* - - - |
| T5 | 4/5 | 1.08e-4 … 2.89e-4 | 5.51e2 … 1.48e3 | 3.1* 2.3* 2.0 1.7 - |
| T6 | 5/5 | 6.42e-3 … 7.75e-3 | 2.05e1 … 2.48e1 | 8.9* 7.3* 6.3 6.0* 5.7 |
| T7 | 5/5 | 2.51e-2 … 2.63e-2 | 6.05 … 6.34 | 15.1* 12.8* 11.7* 11.6* 10.9* |
| T8 | 5/5 | 9.36e-2 | 1.70 | 24.7* 22.4* 21.9* 21.6* 21.4* |
| T9 | 5/5 | 3.66e-1 | 4.35e-1 | 26.3* 23.7* 24.2* 24.0* 24.0* |

11 linked, 9 kept, 2 dropped.

**T02, charge (5 spectra: After charge 1…5).**

| Track | In | τ range (s) | f_c range (Hz) | R per spectrum |
|---|---|---|---|---|
| T1 | 5/5 | 5.06e-7 … 5.30e-7 | 3.00e5 … 3.15e5 | 2.4* 2.4* 2.4* 2.3* 2.3* |
| T2 | 5/5 | 2.39e-6 … 2.62e-6 | 6.07e4 … 6.67e4 | 4.3* 3.4 4.3* 3.3 4.0* |
| T3 | 2/5 | 4.84e-4 … 6.73e-4 | 2.37e2 … 3.29e2 | - 12.8* - 12.8 - |
| T4 | 5/5 | 1.24e-1 … 1.57e-1 | 1.01 … 1.28 | 21.0* 20.0* 21.5* 23.4* 26.9* |
| T5 | 5/5 | 5.09e-1 … 5.86e-1 | 2.72e-1 … 3.13e-1 | 30.8* 29.1* 29.9* 32.2* 37.0* |
| T6 | 5/5 | 2.76 … 2.90 | 5.49e-2 … 5.76e-2 | 55.1* 50.1* 48.0* 57.3* 70.9* |

12 linked, 6 kept, 6 dropped. `Before cycling` robust peaks (not linked): τ 2.08e-2 s (R 25.9), 8.13e-2 s (R 32.0), 4.63e-1 s (R 73.6).

### 6.5 What the run shows and what it does not

- Tracks with τ from about 2.5e-2 s upward (ZQ6 discharge T7–T9, charge T3–T5; T02 discharge T7–T9, charge T4–T6) are present in every spectrum of their series and robust in all of them. The fastest tracks (τ < 1e-5 s) are present in most spectra (ZQ6 charge T1 in 2/3; T02 discharge T3 in 4/5).
- A few tracks drift: the largest τ span inside one kept track is ZQ6 discharge T3 (9.78e-6 … 1.80e-5 s, ≈ 0.27 decade end to end, each single link ≤ 0.25). The rule follows it because the gate is measured against the last position.
- Tracks with a robust share of exactly 50 % (ZQ6 discharge T6, T02 discharge T3 and T5) are the borderline cases; the share threshold decides whether they show.
- Tracks in a single spectrum (ZQ6 discharge T4) are isolated markers.
- Whether the edge tracks (T1 of both experiments at f_c ≈ 3e5 Hz, T02 charge T6 at τ ≈ 2.8 s) carry `near_limit` was not printed in this run; to be checked in the implementation (the flag is carried on each peak, so a track would show "!" when any member has it).
- Nothing here says what any track is physically.
- The run used `Before cycling` only as a reference and did not link it. Its robust peaks would fall inside the 0.25-decade gate of later tracks (computed from the values above: ZQ6 0.23 / 0.16 / 0.02 decade to discharge T7 / T8 / T9, T02 0.08 / 0.06 / 0.10 decade to discharge T7 / T8 / T9), but it is a different state (rest at about 1.6 V, not after a half-cycle), hence open question 3.

## 7. Implementation plan (for after approval)

1. `core/analysis/drt_tracking.py` + unit tests (synthetic series: drift within gate, drift beyond gate, appearing, disappearing, gap of 1 and 2, split into two peaks, merge; ordering; determinism).
2. Heatmap grid builder (common τ grid, NaN outside range) + tests (no interpolation across spectra, blank outside range).
3. Schema v9 + migration test + `drt_track_names` CRUD and band matching tests.
4. UI: view selector in the DRT section, Cascade, Heatmap, Peak tracking (+ table with rename), exports, Compare. Related tests during work; visual tests in groups at the end; PNG per view to `test-artifacts/`.
5. Docs: PRD 11.1.1 update, this file's implementation record.

## 8. Open questions

1. **Cascade order:** earliest at the bottom (proposed) or at the top?
2. **Track names direction-agnostic by default** (proposed) or per direction?
3. **`Before cycling`:** reference marker only (proposed) or linked as cycle 0 into both directions' tracks?
4. **Minimum robust share 50 %** and **show singleton tracks as markers**: confirm, or prefer hiding tracks present in a single spectrum by default.
5. **Heatmap x spacing:** ordinal columns by default with the optional "True x spacing" at ≥ 12 spectra (proposed), or always true spacing?
6. **Compare tracking default:** *Match by name* when names exist (proposed).
7. Schema v9 for the names table: confirm (a schema change needs your approval).

---

## 9. Implementation record (Phase 9b.2, 2026-10-23)

Approved with these decisions (user): (1) cascade earliest at the bottom; (2) track names direction-agnostic by default; (3) `Before cycling` is a reference by default plus the toggle "Include as cycle 0" in tracking; (4) single-spectrum tracks shown faded; (5) heatmap columns ordinal by default, "True x spacing" at any spectrum count; (6) Compare tracking matched by name, unnamed tracks not matched across experiments; (7) schema v9 (`drt_track_names`) with backup before migrating, canonical DDL, constraints kept after Compact. Also: tracks with a robust share at or below the threshold (the 50 % borderline ones included) are shown faded, never hidden; near-limit flag verified and shown.

### 9.1 Modules

- `core/analysis/drt_tracking.py` (UI-free): `classify_label`, `SeriesSpectrum`, `split_series`, `link_tracks` (Hungarian, gate 0.25 decade measured from the last position, gap tolerance 1), `Track` (`robust_share`, `near_limit`, `single`, `gaps`, `faded(fade_share)`), `track_series`, `TrackName` / `assign_names` / `display_name`, `heatmap_grid`, `EvoGroup`, `GroupTracks`.
- `storage/schema.py` v9: table `drt_track_names(experiment_id, direction, log10_tau_center, half_width_decade, name, updated_at)`, primary key `(experiment_id, direction, log10_tau_center)`; the table is in the canonical DDL (`SCHEMA_TABLE_STATEMENTS`) and in `CANONICAL_PRIMARY_KEYS`, so Compact and the open-time repair keep the constraint. Migration v8 -> v9 runs behind the existing automatic backup (`<name>.v8_<timestamp>.bak.batdb`). Catalog: `get_drt_track_names`, `set_drt_track_name(..., replaces=)`, `clear_drt_track_names`; deleting an experiment deletes its names.
- `storage/eis_export.py`: `tracks_csv`, `tracks_files`, `build_tracks_export` (combined csv per experiment, or one csv per track in a zip), `heatmap_csv`.
- `ui/drt_evolution_plots.py` (figures), `ui/drt_evolution.py` (`EvolutionControls`: widgets, figure dispatch, track list with rename, export buttons), wired into `DRTCard` (DRT tab of the EIS workspace) and `CompareDRTCard` (Compare One plot, DRT plot type; the Dashboard card keeps the plain overlay).

### 9.2 Deviations from sections 1-5 of this document (and why)

- **Direction sentinel:** `direction` is `'both'` (not NULL) so that it can be part of the primary key.
- **Fade rule:** a track is faded when it is present in one spectrum only or when its robust share is **up to** the threshold (default 50 %, user-settable as "Fade tracks with robust share up to (%)"), so the borderline 50 % cases are faded. Section 3.1 step 5 said "keep a track at >= 50 %"; the counts of section 6 are unchanged because they count tracks by robust share (>= 50 %), see 9.3.
- **Heatmap:** `Before cycling` is drawn as the first column of both panels (reference); true spacing falls back to order, with a note, for a panel whose x values repeat (for example identical E_dc); the colour bar is pinned to the right edge of the card.
- **Margins and axis titles of Cascade and Heatmap** are fixed (no automatic margins) and their x titles are annotations: with two panels Plotly pushed the bottom margin to about 364 px and placed the x title from a stale size when the card was resized after the first draw (both seen in the Compare screenshots). A visual test asserts that the plot areas take at least 25 % of the card.
- **Compare labels** inside a panel are the plain spectrum labels (the panel title names the experiment).
- **Heatmap CSV** (`heatmap_csv`) exists in the storage module and is tested; no button is wired to it yet.

### 9.3 Tracks on the real data (test `test_real_track_counts_match_the_design_doc`, computed)

Tracks linked / with robust share >= 50 % / not faded (robust share > 50 % and more than one spectrum):

| | linked | share >= 50 % | not faded |
|---|---|---|---|
| ZQ6 discharge (4 spectra) | 12 | 9 | 7 |
| ZQ6 charge (3) | 7 | 5 | 5 |
| T02 discharge (5) | 11 | 9 | 7 |
| T02 charge (5) | 12 | 6 | 5 |

The first two columns equal section 6.4. Near-limit flag (`near_limit`, a peak within half a decade of the measured frequency limits): only the slowest charge track of each experiment carries it (ZQ6 charge: tau 2.90-3.04 s; T02 charge: tau 2.76-2.90 s); none of the other 40 of the 42 tracks does. The fastest tracks (tau about 5e-7 s) are **not** flagged; section 6.5's guess that they might be was wrong.

### 9.4 Tests

Unit: `test_drt_tracking.py` (synthetic series with known moving peaks: drift inside and beyond the gate, appearing, disappearing, gap of 1 bridged and gap of 2 not, split, cycle 0, names, heatmap grid), `test_drt_evolution_plots.py` (figures and exports), `test_drt_track_names_storage.py` (schema v9, migration with backup, Compact, CRUD, experiment deletion), `test_drt_evolution_ui.py` (all views through the real `DRTCard`, rename, persistence), `test_compare_drt_evolution.py`, `test_drt_tracking_real.py` (ZQ6 / T02, skipped without local data). Visual (`test_visual_drt_evolution.py`, synthetic experiments from `tests/evolution_fixtures.py`): Cascade, Heatmap and Peak tracking at 1280x720 and 1903x960 with PNGs (`drt_cascade[_1280].png`, `drt_heatmap[_1280].png`, `drt_tracking[_1280].png`, `drt_tracking_exports[_1280].png`), "Before cycling as cycle 0", and Compare One plot (`drt_compare_cascade.png`, `drt_compare_heatmap.png`, `drt_compare_tracking.png`). The side-panel overlap assertion (`_no_overlap_in_side_panel`) came from a real bug: Panel gives every Column `max-height: 100%`, which capped the long DRT controls at the panel height and drew the export buttons over the next widget at 1280x720; the DRT and evolution columns now set `max-height: none`.

### 9.5 Limits

Track names are matched by tau band (+-0.25 decade of the median log10 tau of the track), so a track that drifts far or splits can lose its name; "Reset track names" clears them. The tracking parameters (gate, gap tolerance, fade share) are session state and are written into the exports. Compare does not edit names. The Peaks checkbox applies to Cascade and Heatmap; Sensitivity only to the Overlay of one spectrum.

## 10. Phase 9b.3 changes (display options and spectrum selection)

- **Spectrum filter** (`core/analysis/eis_select.py`, tests `test_eis_select.py`, `test_eis_filter_ui.py`): see PRD section 11.1.1. The filter (All | Before cycling | After discharge | After charge | Potential window) applies to every EIS tab including Cascade, Heatmap and Peak tracking; filter first, then All / One / Pick.
- **Compact EIS card** has no selector of its own; it follows Cycles and Direction (`card_spectra`, status line from `card_status_text`).
- **Cascade** (`core/analysis/drt_display.py`): the automatic offset (0.6 x the largest curve maximum) ignores the near-measurement-limit ends of the curves (same band as the `near_limit` flag of a peak: f_c within half a decade of the measured f_max / f_min), and so does the y range; "Normalize each curve" divides each curve by its own maximum in that valid band (offset 0.6); tau min / tau max crop the tau axis; curve labels stand right of the plot area in the colour of their curve (annotations at x = 1 of the plot domain, never over a curve). In the two-panel Compare figure the f_c ticks are thinned (every other tick, horizontal) and the panel spacing leaves room for the labels.
- **Heatmap colour scale:** one scale for all panels (and all experiments in Compare; the per-panel option was removed). Default `sqrt`; options `linear | sqrt | log` (log spans three decades below the limit). The upper limit is the 99th percentile of gamma outside the near-limit bands; larger values saturate and the figure says `▲ clipped above X Ω` (also kept in `layout.meta`). "Normalize per spectrum" divides each spectrum by its own robust maximum; tau min / tau max crop the y axes.
- Known limits: the near-limit band needs the measured frequency range of the spectrum (`f_min_hz`, `f_max_hz` of the DRT result); without it the whole curve counts. The percentile counts every grid cell with data, so a spectrum with a very wide tau range weighs more than one with a narrow range.
- **Follow-ups (Phase 9b.3):** the heatmap view has an "Export heatmap CSV" button (zip with one matrix per experiment and direction, raw gamma in Ohm, independent of the display scaling). In Compare the panel spacing of Cascade and Heatmap comes from the measured plot width (`PlotSizeProbe` on the One-plot wrapper; the figure is rebuilt alone when the width changes, a full One-plot redraw is not needed); multi-panel cascade labels show the cycling position only (`After discharge 2`), the E_dc stays in the hover. Frequency-marker preferences and the spectrum filter are loaded whenever a project is attached (`ui/eis_prefs.py`).
- **Measured on the real ZQ6 + T02 data** (test `test_visual_real_compare_timing.py`, local only, prints the steps with `-s`): computing the DRT of the 19 spectra cold takes about 33-37 s (engine alone: about 12 s for ZQ6 and 14 s for T02); with the results stored in the project, 0.4 s. Cascade, Heatmap and Peak tracking then take 2-3 s each to appear (cold and cached alike). Selecting both experiments in Compare takes 7-12 s (the Profile / dQ/dV figures of the whole selection, not the DRT).

