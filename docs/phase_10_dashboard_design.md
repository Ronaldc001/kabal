# Phase 10 — Dashboard: Step 0 design (no app code)

Status: design for review. Nothing in `src/` was changed for this document.
Rules 14 / 15 / 20 apply: every statement about the current code below was read in this session (file references are
given); anything not verified is marked **to verify** or **to be measured**. No timing is predicted: where a number is
needed, only measurements already taken (Phase 9d) are quoted, and the rest are *targets*, not results.

Contents: 1 Summary · 2 What the current code does · 3 PlotSpec · 4 Storage (schema v10) · 5 UI mockups ·
6 Performance plan · 7 Reuse in Phase 8d · 8 Migration of the Compare Dashboard · 9 Implementation steps ·
10 Open questions.

---

## 1. Summary of the proposal

* A **PlotSpec** is a small versioned JSON recipe (plot kind + experiment ids + selection + units + analysis parameters +
  display options + provenance stamps). It never contains computed data.
* A pure `core/plotspec.py` (no Panel, no DuckDB) defines the dataclasses, validation and spec migrations.
  Views produce a spec from their state (`to_plot_spec`) and can load one back (`apply_plot_spec`).
  A UI-side **renderer registry** turns `spec → inputs → existing builders → go.Figure`, reusing the figure cache.
* Storage: schema **v10** adds two tables, `dashboards` and `dashboard_panels` (spec kept as JSON text), registered like the
  previous migrations; the existing pre-migration backup and Compact already cover new tables (section 4.4).
* UI: third top-level view `[Experiment | Compare | Dashboard]`; a dashboard is a flow grid of panels
  (sizes 1×1, 2×1, 2×2 …), `☆ Add to dashboard` on every plot card, panel menu, picker for several dashboards per project.
* Panels recompute on open from the caches; badges say when the data, the metadata or an engine version changed since the
  spec was saved. **DRT panels never compute automatically** (cache only, with a Compute button), because a cold DRT run was
  measured at 33–37 s for 19 spectra (Phase 9d Step 0).
* The same spec + a figure style drives Phase 8d (section 7).
* The old Compare Dashboard stays until Dashboard v1 is accepted; its four figures become the first golden-equality test of
  the new renderers (section 8).

---

## 2. What the current code does (facts that shape the design)

| Fact | Where (read) |
|---|---|
| Top-level mode switch is `RadioButtonGroup` with options `["Experiment", "Compare"]`; `_on_mode_switched` swaps `_canvas_container.objects`; the session stores `"mode"` in `session_state.json`. | `ui/app.py` (`mode_switch`, `_on_mode_switched`, `_save_current_session`) |
| `ExperimentView` holds the cycling state as plain attributes: `capacity_mode` (`nominal/specific/areal`), `cycle_mode` (`All/One/Pick...`), `current_single_cycle`, `pick_cycle_spec`, `direction_mode` (default `Both`), `show_grid`, `show_dqdv_peaks`, `dqdv_peak_prominence`, `dqdv_max_peaks`. | `ui/experiment_view.py` (`__init__`) |
| EIS state in `ExperimentView`: `eis_tab`, `eis_spectrum_mode` (`All/One/Pick...`), `eis_current_single_idx`, `eis_pick_spec`, `eis_filter: SpectrumFilter(mode, target_V, tol_V)`, `eis_normalize_area`, `eis_freq_marker_mode`, `eis_freq_custom_list`, `eis_freq_label_on`, `eis_max_z_re`, `eis_equal_axes`, `eis_exclude_negative_z_re`; KK options in `KKOptionsPanel.opts: KKOptions(fit_type, c, c0_mode, threshold_pct, exclude_flagged, exclude_mode)`. The compact EIS card has no selector of its own: it follows Cycles / Direction. | `ui/experiment_view.py`, `ui/kk_panel.py`, `core/analysis/eis_select.py`, `storage/eis_analysis.py` |
| DRT options: `DRTOptions(lambda_mode, lam, same_lambda, method="tr_rbf")`, `LAMBDA_MODES = (gcv, gcvtol, mgcv, rgcv, lcurve, manual)`. DRT display state (view, cascade offset / normalise / τ range, heatmap x mode / colour scale / true spacing, tracking y / x mode / fade / gate / gap, include "before cycling") lives in **widgets** of `EvolutionControls`, with a `params()` method returning only the tracking parameters. | `storage/eis_analysis.py`, `ui/drt_evolution.py` |
| `CompareView` has the same cycling attributes (default direction `Discharge`), plus `smoothing_window_mv`, `savgol_order`, `delta_v_mv`, `peak_prominence`, `dqdv_max_peaks`, `ce_autoscale`, `ce_range_min/max`, `show_ce`, `show_incomplete_cycles`, `retention_basis`, `retention_ref_cycle`, `figure_shape`, `layout_mode` (`Dashboard`/`One plot`), `active_one_plot_type`, and EIS display flags. Colours follow the **order** of `selected_experiment_ids`. | `ui/compare_view.py` (`__init__`) |
| **Compare EIS selection is not the workspace filter**: `_eis_overlay_entries` picks spectra per experiment from the shared Cycles selection (falls back to the first spectrum when none match). A spec must therefore be able to express two selection mechanisms: "by cycles" and "by filter + All/One/Pick". | `ui/compare_view.py` (`_eis_overlay_entries`) |
| Builders: `build_profile_figure`, `build_dqdv_figure`, `build_efficiency_figure(view_type="capacity_ce"/"retention")`, `build_nyquist_figure`, `build_bode_figure` (`ui/plot_style.py`); `build_kk_figure`, `build_drt_figure` (`ui/eis_analysis_plots.py`); `build_cascade_figure`, `build_heatmap_figure`, `build_tracking_figure`, `build_tracking_by_name_figure` (`ui/drt_evolution_plots.py`). Most take `is_export`, `physical_width_cm`, `aspect_ratio`, `is_dashboard`, `legend_position`, `uirevision`. They consume **prepared** inputs (`ProfileTraceData`, `DQDVTraceData`, cycle-summary rows, spectra dicts, `EvoGroup`s) produced by `prepare_*` / `compute_cycle_summary` calls that today live inside the views. | signatures read in the three modules |
| Versions available for provenance: `engine.ENGINE_NAME = "native"`, `engine.ENGINE_VERSION = "1.3"`, `drt_tracking.TRACKING_VERSION = "1"`, `figure_cache.FIGURE_BUILDER_REVISION = "1"`, `eis_analysis.HASH_VERSION = 1`. DRT cache rows are keyed by `(spectrum_id, method, param_hash)` and the hash contains the engine version, so an engine change is a cache miss. | `core/analysis/engine.py`, `core/analysis/drt_tracking.py`, `ui/figure_cache.py`, `storage/eis_analysis.py` |
| Data identity: `datasets.file_hash`, `datasets.updated_at`, experiments have `updated_at`; `memo.frame_fingerprint` / `meta_fingerprint` already exist and the figure cache keys use data SHA + metadata SHA. `replace_dataset_file` keeps the experiment (and the user's metadata), so **experiment ids are stable across re-import**; `delete_experiment` removes the experiment, so a spec can point to a missing id. | `storage/schema.py`, `core/analysis/memo.py`, `storage/service.py`, `storage/catalog.py` |
| Schema: `CURRENT_SCHEMA_VERSION = 9`; migrations are registered with `@register_migration(from_version=N)`; `ProjectDatabase.open` copies the file to `<stem>.v<N>.bak` (timestamped variant exists) **before** migrating and restores it on failure; `compact()` rebuilds from `SCHEMA_TABLE_STATEMENTS` and then copies every source table through a generic branch (common columns), so new tables are copied without extra code; `CANONICAL_PRIMARY_KEYS` is used by the constraint repair check. No foreign keys are used anywhere; `delete_experiment` cascades in code inside a transaction. | `storage/schema.py`, `storage/database.py` |
| Busy controller: one task at a time, latest wins; since Phase 9d.1 it has `run_after_busy` (deferred, overlay-free follow-up task, `body.kabal-working`), `report_progress`, watchdog reset per progress report, cancel button. | `ui/busy.py` |
| Figure cache: key = kind + engine version + data SHA + metadata SHA + view options; returns **copies** (a Plotly pane writes browser relayout data into its figure). | `ui/figure_cache.py` |
| The current Compare Dashboard is the `layout_mode == "Dashboard"` branch of `CompareView`: four fixed plots (profile, dQ/dV, capacity & CE, retention) plus an EIS card, all driven by the shared controls bar. PRD 11.1 already says "The Dashboard is to be redesigned in Phase 10". | `ui/compare_view.py`, `PRD.md` section 11.1 |

---

## 3. PlotSpec (versioned JSON)

### 3.1 Envelope

```jsonc
{
  "spec_version": 2,                 // integer; bumped only for breaking changes (migrations, 3.5)
  "kind": "dqdv",                    // profile | dqdv | capacity_ce | retention | nyquist | bode | kk |
                                     // drt_overlay | drt_cascade | drt_heatmap | drt_tracking
  "title": null,                     // optional user title; null = generated from the spec at render time
  "experiments": [                   // ORDER MATTERS (colours follow it, as in Compare today)
    {"id": "EXP-0003", "name": "B23 · T02"}   // name = snapshot for display when the experiment is missing
  ],
  "cycles":   {"mode": "all", "one": 1, "pick": ""},          // cycling + EIS "by cycles"; mode: all | one | pick
  "direction": "both",               // both | charge | discharge
  "units":    {"capacity_mode": "nominal"},                    // nominal | specific | areal
  "spectra":  null,                  // EIS kinds only, see 3.3
  "analysis": {},                    // kind-specific parameters of the computation (3.2)
  "display":  {"show_grid": false, "legend_position": "auto"}, // options that do not change numbers
  "style_id": null,                  // reserved for Phase 8d (null = the project's active style)
  "potential_scale": "reference",    // spec v2: "reference" (each experiment's own) or "li" (vs Li+/Li); a v1 spec reads as "reference"
  "provenance": {                    // written when the spec is saved; compared on load (3.6)
    "app_version": "…", "engine": "native", "engine_version": "1.3", "tracking_version": "1",
    "figure_builder_revision": "1",
    "experiments": {"EXP-0003": {"data_stamp": "…", "meta_stamp": "…"}}
  }
}
```

Design rules:

* **Resolved, not symbolic.** The spec stores the values the view was using at capture time (for example
  `delta_v_mV: 2.0` even if that was the default), so changing a default later never silently changes a saved panel.
* **Enumerations are ASCII lowercase** (`"pick"`, not `"Pick…"`/`"Pick..."`): the views currently use `Pick...` and `Pick…`
  in different places; the spec normalises them in `to_plot_spec` / `apply_plot_spec` only.
* **Cycle selection is stored as the user's expression** (`"1, 5, 10-20"`), resolved against the data at render time.
* **Not captured in v1:** zoom / pan ranges, legend trace toggles, expanded state, panel pixel size. (Open question Q9.)
* Experiment-specific overrides are not in v1: one selection applies to every experiment of the spec (this is how Compare
  works today).

### 3.2 `analysis` and `display` per kind

| kind | `analysis` (changes the numbers) | `display` (does not) | Producer today (builder) |
|---|---|---|---|
| `profile` | — | `show_grid`, `legend_position` | `build_profile_figure` |
| `dqdv` | `delta_v_mV`, `smoothing_window_mV`, `savgol_order`, `peak_prominence`, `max_peaks` | `show_grid`, `show_peaks`, `legend_position` | `build_dqdv_figure` |
| `capacity_ce` | — | `show_ce`, `ce_autoscale`, `ce_range` `[min,max]`, `show_incomplete_cycles`, `show_rate_bands`, `show_grid`, `legend_position` | `build_efficiency_figure("capacity_ce")` |
| `retention` | `reference_cycle`, `retention_basis` | `show_incomplete_cycles`, `show_grid`, `legend_position` | `build_efficiency_figure("retention")` |
| `nyquist` | `kk` (3.3) | `normalize_area`, `equal_axes`, `exclude_negative_z_re`, `max_z_re`, `frequency_markers` `{mode, custom, label_on}`, `show_grid`, `legend_position` | `build_nyquist_figure` |
| `bode` | `kk` | `normalize_area`, `show_grid` | `build_bode_figure` |
| `kk` | `kk` | `show_grid`, `legend_position` | `build_kk_figure` |
| `drt_overlay` | `kk`, `drt` `{method, lambda_mode, lam, same_lambda}` | `show_sensitivity`, `show_peaks`, `show_grid`, `legend_position` | `build_drt_figure` |
| `drt_cascade` | `kk`, `drt` | `offset` (null = auto), `normalize`, `tau_min`, `tau_max`, `show_peaks`, `show_grid` | `build_cascade_figure` |
| `drt_heatmap` | `kk`, `drt` (same λ forced, as in the view) | `x_mode`, `true_spacing`, `color_scale`, `normalize_per_spectrum`, `tau_min`, `tau_max`, `include_before`, `show_peaks`, `show_grid` | `build_heatmap_figure` |
| `drt_tracking` | `kk`, `drt`, `tracking` `{gate_decades, max_gap, fade_share, include_before}` | `y_mode`, `x_mode`, `track_match` (`by_name` / `per_experiment`, Compare only), `show_grid` | `build_tracking_figure` / `build_tracking_by_name_figure` |

`kk` = `{"threshold_pct": 1.0, "exclude_flagged": false, "exclude_mode": "ends", "c0_mode": "auto", "c": <DEFAULT_C>, "fit_type": "complex"}`
(fields of `KKOptions`). It is part of `analysis` for every EIS kind because exclusion changes the plotted points and the
DRT input.

### 3.3 `spectra` (EIS kinds)

Two mechanisms exist today (section 2), so the spec has a discriminator:

```jsonc
// Compare-style and the compact Experiment card: spectra follow the cycles / direction of the spec
"spectra": {"by": "cycles"}                       // uses "cycles" and "direction" of the envelope

// EIS workspace style: filter first, then All / One / Pick from the filtered list (1-based positions)
"spectra": {"by": "filter",
            "filter": {"mode": "after_discharge", "target_V": null, "tol_V": 0.05},
            "select": {"mode": "all", "one": 1, "pick": ""}}
```
`filter.mode` ∈ `all | before_cycling | after_discharge | after_charge | potential_window` (the five values of
`eis_select.FILTERS`, normalised). Criteria are stored, not spectrum ids, so spectra added later by a re-import are included
(Open question Q7 asks whether the user wants frozen ids instead).

### 3.4 Examples (one per kind; JSON, abbreviated provenance)

Values are illustrative inputs (ids, thresholds), not results. `"provenance"` omitted below for brevity except in the first.

```jsonc
// 1 profile
{"spec_version":1,"kind":"profile","title":null,
 "experiments":[{"id":"EXP-0003","name":"B23 · T02"},{"id":"EXP-0005","name":"B22 · ZQ6"}],
 "cycles":{"mode":"pick","one":1,"pick":"1, 5, 10-20"},"direction":"both","units":{"capacity_mode":"specific"},
 "spectra":null,"analysis":{},"display":{"show_grid":false,"legend_position":"auto"},"style_id":null,
 "provenance":{"app_version":"0.1.0","engine":"native","engine_version":"1.3","tracking_version":"1",
   "figure_builder_revision":"1","experiments":{"EXP-0003":{"data_stamp":"…","meta_stamp":"…"},
   "EXP-0005":{"data_stamp":"…","meta_stamp":"…"}}}}

// 2 dqdv
{"spec_version":1,"kind":"dqdv","experiments":[{"id":"EXP-0005","name":"B22 · ZQ6"}],
 "cycles":{"mode":"one","one":2,"pick":""},"direction":"discharge","units":{"capacity_mode":"specific"},"spectra":null,
 "analysis":{"delta_v_mV":2.0,"smoothing_window_mV":10.0,"savgol_order":3,"peak_prominence":0.05,"max_peaks":3},
 "display":{"show_grid":false,"show_peaks":true,"legend_position":"auto"}}

// 3 capacity_ce
{"spec_version":1,"kind":"capacity_ce","experiments":[{"id":"EXP-0003","name":"B23 · T02"}],
 "cycles":{"mode":"all","one":1,"pick":""},"direction":"both","units":{"capacity_mode":"nominal"},"spectra":null,
 "analysis":{},"display":{"show_ce":true,"ce_autoscale":false,"ce_range":[80.0,102.0],
   "show_incomplete_cycles":false,"show_rate_bands":true,"show_grid":false,"legend_position":"auto"}}

// 4 retention
{"spec_version":1,"kind":"retention","experiments":[{"id":"EXP-0003","name":"B23 · T02"}],
 "cycles":{"mode":"all","one":1,"pick":""},"direction":"discharge","units":{"capacity_mode":"nominal"},"spectra":null,
 "analysis":{"reference_cycle":1,"retention_basis":"discharge"},
 "display":{"show_incomplete_cycles":false,"show_grid":false,"legend_position":"auto"}}

// 5 nyquist (workspace-style selection)
{"spec_version":1,"kind":"nyquist","experiments":[{"id":"EXP-0003","name":"B23 · T02"}],
 "cycles":{"mode":"all","one":1,"pick":""},"direction":"both","units":{"capacity_mode":"nominal"},
 "spectra":{"by":"filter","filter":{"mode":"potential_window","target_V":2.1,"tol_V":0.05},"select":{"mode":"all","one":1,"pick":""}},
 "analysis":{"kk":{"threshold_pct":1.0,"exclude_flagged":false,"exclude_mode":"ends","c0_mode":"auto","c":0.85,"fit_type":"complex"}},
 "display":{"normalize_area":false,"equal_axes":true,"exclude_negative_z_re":false,"max_z_re":null,
   "frequency_markers":{"mode":"none","custom":"1 MHz, 100 kHz, 1 kHz, 1 Hz, 0.1 Hz","label_on":"first_spectrum_only"},
   "show_grid":false,"legend_position":"auto"}}

// 6 bode (Compare-style: follows cycles)
{"spec_version":1,"kind":"bode","experiments":[{"id":"EXP-0003","name":"B23 · T02"},{"id":"EXP-0005","name":"B22 · ZQ6"}],
 "cycles":{"mode":"pick","one":1,"pick":"1, 10"},"direction":"discharge","units":{"capacity_mode":"nominal"},
 "spectra":{"by":"cycles"},"analysis":{"kk":{"threshold_pct":1.0,"exclude_flagged":true,"exclude_mode":"ends","c0_mode":"auto","c":0.85,"fit_type":"complex"}},
 "display":{"normalize_area":true,"show_grid":false}}

// 7 kk
{"spec_version":1,"kind":"kk","experiments":[{"id":"EXP-0005","name":"B22 · ZQ6"}],
 "cycles":{"mode":"all","one":1,"pick":""},"direction":"both","units":{"capacity_mode":"nominal"},
 "spectra":{"by":"filter","filter":{"mode":"after_discharge","target_V":null,"tol_V":0.05},"select":{"mode":"one","one":2,"pick":""}},
 "analysis":{"kk":{"threshold_pct":2.0,"exclude_flagged":false,"exclude_mode":"ends","c0_mode":"on","c":0.85,"fit_type":"complex"}},
 "display":{"show_grid":false,"legend_position":"auto"}}

// 8 drt_overlay
{"spec_version":1,"kind":"drt_overlay","experiments":[{"id":"EXP-0005","name":"B22 · ZQ6"}],
 "cycles":{"mode":"all","one":1,"pick":""},"direction":"both","units":{"capacity_mode":"nominal"},
 "spectra":{"by":"filter","filter":{"mode":"after_discharge","target_V":null,"tol_V":0.05},"select":{"mode":"all","one":1,"pick":""}},
 "analysis":{"kk":{"threshold_pct":1.0,"exclude_flagged":false,"exclude_mode":"ends","c0_mode":"auto","c":0.85,"fit_type":"complex"},
             "drt":{"method":"tr_rbf","lambda_mode":"gcvtol","lam":null,"same_lambda":true}},
 "display":{"show_sensitivity":false,"show_peaks":true,"show_grid":false,"legend_position":"auto"}}

// 9 drt_cascade
{"spec_version":1,"kind":"drt_cascade","experiments":[{"id":"EXP-0005","name":"B22 · ZQ6"}],
 "cycles":{"mode":"all","one":1,"pick":""},"direction":"both","units":{"capacity_mode":"nominal"},
 "spectra":{"by":"filter","filter":{"mode":"all","target_V":null,"tol_V":0.05},"select":{"mode":"all","one":1,"pick":""}},
 "analysis":{"kk":{"threshold_pct":1.0,"exclude_flagged":false,"exclude_mode":"ends","c0_mode":"auto","c":0.85,"fit_type":"complex"},
             "drt":{"method":"tr_rbf","lambda_mode":"gcvtol","lam":null,"same_lambda":true}},
 "display":{"offset":null,"normalize":false,"tau_min":null,"tau_max":null,"show_peaks":true,"show_grid":false}}

// 10 drt_heatmap
{"spec_version":1,"kind":"drt_heatmap","experiments":[{"id":"EXP-0005","name":"B22 · ZQ6"}],
 "cycles":{"mode":"all","one":1,"pick":""},"direction":"both","units":{"capacity_mode":"nominal"},
 "spectra":{"by":"filter","filter":{"mode":"all","target_V":null,"tol_V":0.05},"select":{"mode":"all","one":1,"pick":""}},
 "analysis":{"kk":{"threshold_pct":1.0,"exclude_flagged":false,"exclude_mode":"ends","c0_mode":"auto","c":0.85,"fit_type":"complex"},
             "drt":{"method":"tr_rbf","lambda_mode":"gcvtol","lam":null,"same_lambda":true}},
 "display":{"x_mode":"cycle","true_spacing":false,"color_scale":"sqrt","normalize_per_spectrum":false,
            "tau_min":null,"tau_max":null,"include_before":true,"show_peaks":false,"show_grid":false}}

// 11 drt_tracking (Compare, tracks matched by name)
{"spec_version":1,"kind":"drt_tracking","experiments":[{"id":"EXP-0003","name":"B23 · T02"},{"id":"EXP-0005","name":"B22 · ZQ6"}],
 "cycles":{"mode":"all","one":1,"pick":""},"direction":"both","units":{"capacity_mode":"nominal"},
 "spectra":{"by":"cycles"},
 "analysis":{"kk":{"threshold_pct":1.0,"exclude_flagged":false,"exclude_mode":"ends","c0_mode":"auto","c":0.85,"fit_type":"complex"},
             "drt":{"method":"tr_rbf","lambda_mode":"gcvtol","lam":null,"same_lambda":true},
             "tracking":{"gate_decades":0.25,"max_gap":1,"fade_share":0.5,"include_before":false}},
 "display":{"y_mode":"tau","x_mode":"cycle","track_match":"by_name","show_grid":false}}
```
(Track *names* are not part of the spec: they live in `drt_track_names` per experiment and are read at render time.
The example values are the constants read from the code: `LINK_GATE_DECADES = 0.25`, `MAX_GAP = 1`, `FADE_ROBUST_SHARE = 0.5`
(`core/analysis/drt_tracking.py`), `lin_kk.DEFAULT_C = 0.85`, `engine.DEFAULT_KK_THRESHOLD_PCT = 1.0`.)

### 3.5 How a spec is produced and loaded

* `ExperimentView.to_plot_spec(kind)` and `CompareView.to_plot_spec(kind)` read the attributes of section 2 and the
  widgets/panels (`KKOptionsPanel.opts`, `DRTCard.options()`, `EvolutionControls` widget values). Because the DRT display
  state lives only in widgets, Step 10.6 adds small read accessors (`EvolutionControls.display_state()`), no behaviour change.
* Capture is **synchronous and cheap** (state read + provenance lookup, no computation): the ☆ button never shows the busy overlay.
* `apply_plot_spec(spec)` is the inverse, used by "Open in Experiment / Compare with this spec": it sets the state with the
  existing `_updating_view_controls` / `_suspend` guards so that the view renders **once**, not once per widget.
  A multi-experiment spec only opens in Compare; a single-experiment spec opens in Experiment (cycling kinds, EIS workspace
  tabs) or in Compare One plot.
* A round-trip test per kind: `state → to_plot_spec → apply_plot_spec → to_plot_spec` is the identity (excluding provenance).

### 3.6 Validation on load, migration, badges

Pure functions in `core/plotspec.py`: `parse(text) -> (PlotSpec | None, list[Issue])`, `migrate(dict) -> dict`,
`validate(spec, catalog_view) -> list[Issue]` (the catalog is passed as a small protocol so `core` stays free of storage code).

| Situation | Behaviour |
|---|---|
| JSON invalid / not an object | Panel shows an error card with the message and a *Remove panel* action; logged; nothing else breaks. |
| `spec_version` older | Migrated in memory by the registered chain `migrate_spec_vN_to_vN+1` (same pattern as schema migrations); written back only on the next explicit save, so opening never writes. |
| `spec_version` newer than the app | Panel is read-only: "Created by a newer Kabal (spec v2)"; the stored JSON is preserved untouched. |
| Unknown `kind` | "Unsupported plot type 'x'" card; JSON preserved. |
| Unknown field | Preserved in an `extra` bag and written back unchanged; one-time info in the log (forward compatibility, never dropped). |
| Invalid enum / out-of-range value | Panel error card naming the field and value; *Reset this option* action (replaces by the default). |
| Experiment id not in the project | The experiment is skipped with a notice "EXP-0003 (B23 · T02) no longer exists"; if none is left the panel shows the placeholder with *Remove* and *Choose another experiment…* (the second is a Q-item). |
| Cycles beyond the data | Ignored as the views do today; note "cycles 40–50 not in data" in the panel footer. |
| Provenance differs | Badge (below). |

**Provenance and badges.** `data_stamp` = hash of the member datasets' `file_hash` values (and `updated_at` of the merged
dataset), a cheap catalog read; `meta_stamp` = `meta_fingerprint` of the experiment fields that feed the analyses
(the same set the figure-cache key already uses; exact list **to verify in Step 1**). On open the panel compares the stored
stamps with the current ones:

| Difference | Badge text |
|---|---|
| `data_stamp` | `data updated` (tooltip: which experiment, when the dataset was updated) |
| `meta_stamp` | `metadata changed` (mass, area, … ) |
| `engine_version` / `tracking_version` / `figure_builder_revision` | `recomputed with engine v1.3` (shows the new version) |
| `app_version` only | no badge (informational) |

A badge has *Accept* (rewrite the stamps in the stored spec) and *Details*. Nothing is rewritten automatically.

---

## 4. Storage — schema v10

### 4.1 Canonical DDL (to be added to `SCHEMA_TABLE_STATEMENTS` after `drt_track_names`)

```sql
CREATE TABLE IF NOT EXISTS dashboards (
    dashboard_id VARCHAR PRIMARY KEY,
    name         VARCHAR NOT NULL,
    description  VARCHAR DEFAULT '',
    columns      INTEGER NOT NULL DEFAULT 2,     -- grid columns (2 or 3)
    sort_order   INTEGER NOT NULL DEFAULT 0,     -- order in the picker
    created_at   VARCHAR NOT NULL,
    updated_at   VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS dashboard_panels (
    panel_id     VARCHAR PRIMARY KEY,
    dashboard_id VARCHAR NOT NULL,
    position     INTEGER NOT NULL,               -- 0-based order in the flow grid
    w            INTEGER NOT NULL DEFAULT 1,     -- width in cells (<= dashboards.columns)
    h            INTEGER NOT NULL DEFAULT 1,     -- height in cells (1 or 2)
    title        VARCHAR,                        -- optional user title (only here, not inside spec_json)
    kind         VARCHAR NOT NULL,               -- copy of spec.kind (listing and filtering without parsing JSON)
    spec_version INTEGER NOT NULL,               -- copy of spec.spec_version
    spec_json    VARCHAR NOT NULL,               -- the PlotSpec, canonical JSON (sorted keys, UTF-8)
    created_at   VARCHAR NOT NULL,
    updated_at   VARCHAR NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dashboard_panels_dashboard_id ON dashboard_panels(dashboard_id);
```
* Ids: `dashboard_id` / `panel_id` are short random hex strings (`secrets.token_hex(4)` with a collision check), not a
  sequence in `app_meta`, so a copied project never needs to renumber. (Experiments use `EXP-####` with
  `next_experiment_seq`; dashboards do not need human-readable ids.)
* `title` lives **only** in the column (single source of truth): the stored `spec_json` has no `title` key, and the in-memory
  `PlotSpec.title` shown in 3.1 is filled from the column on load. (Chosen so a rename never rewrites `spec_json`.)
* Name uniqueness per project (case-insensitive) is enforced by the catalog method, not by a unique index (the schema uses
  no secondary unique constraints; this keeps rename/duplicate simple).
* No foreign keys (consistent with the rest of the schema). `delete_dashboard` removes its panels in one transaction, like
  `delete_experiment` does for its members.
* Reordering updates `position` (a non-key column). **To verify in Step 2 with a test:** repeated updates of `position` /
  `spec_json` on a table with a primary key behave correctly in the DuckDB version pinned in `uv.lock`.
* `kind` / `spec_version` duplicate fields of the JSON on purpose (cheap listing, migration queries such as
  `WHERE spec_version < 2`); a catalog method keeps them in sync, and a unit test asserts it.

### 4.2 Registration

* `CURRENT_SCHEMA_VERSION = 10`.
* `@register_migration(from_version=9) def migrate_v9_to_v10(con)`: execute the two DDL strings and the index, `CHECKPOINT`
  (the exact pattern of `migrate_v8_to_v9`).
* `CANONICAL_PRIMARY_KEYS` gains `"dashboards": ["dashboard_id"]`, `"dashboard_panels": ["panel_id"]`.
* Test updates: commit `e9c713b` made the schema tests assert `CURRENT_SCHEMA_VERSION` (the constant, not a literal), so only
  the migration-chain tests need a v9→v10 case (to be confirmed when Step 10.2 starts).

### 4.3 Backup before migrating

Already provided by `ProjectDatabase.open`: a copy named `<stem>.v9.bak.batdb` (timestamped when that name exists) is made
before any migration, and restored if the migration raises. No new code; a test opens a v9 file and checks the backup exists,
the tables exist, and an older Kabal reading a v10 file gets `DatabaseVersionError` (existing behaviour).

### 4.4 Compact-safe

`_rebuild_database` creates every table from `SCHEMA_TABLE_STATEMENTS` in the new file and copies every table that exists in the
source with the common columns (the generic `else` branch). The two new tables are therefore preserved without special
handling **provided they are in `SCHEMA_TABLE_STATEMENTS`**. Required tests: create dashboards and panels → `compact()` →
reopen → identical rows (including `spec_json` byte-for-byte); and `save_copy_as` keeps them.

### 4.5 Catalog API (storage layer, no UI)

`list_dashboards()`, `create_dashboard(name, columns=2)`, `rename_dashboard`, `duplicate_dashboard` (new ids for panels),
`delete_dashboard`, `reorder_dashboards`, `list_panels(dashboard_id)`, `add_panel(dashboard_id, spec, w=1, h=1, title=None,
position=None)`, `update_panel(panel_id, spec=None, w=None, h=None, title=None)`, `move_panel(panel_id, new_position)`,
`duplicate_panel`, `remove_panel`. Every write bumps `updated_at` and runs in a transaction. `last_dashboard_id` is kept in
`app_meta` like `last_viewed_experiment_id`.

---

## 5. UI mockups (ASCII)

### 5.1 Top level and Dashboard view (1903 × 960)

```
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│ Kabal  ·  project.batdb          [ Experiment | Compare | ▣ Dashboard ]                       │
├──────────────────────────────────────────────────────────────────────────────────────────────┤
│ Dashboard:  [ V2S3 cathodes        ▾ ]  [+ New] [✎ Rename] [⧉ Duplicate] [🗑 Delete]   Cols: [2|3]│
│ 6 panels · 2 columns                                        [ ⟳ Refresh ]  [ + Add panel… ]    │
├───────────────────────────────────────────────┬──────────────────────────────────────────────┤
│ dQ/dV · ZQ6  (cycle 2, discharge)   [⋯]       │ Capacity & CE · T02, ZQ6        ⚠ data updated [⋯]│
│  ┌─────────────────────────────────────────┐  │  ┌─────────────────────────────────────────┐ │
│  │                 plot (1×1)              │  │  │               plot (1×1)                │ │
│  └─────────────────────────────────────────┘  │  └─────────────────────────────────────────┘ │
├───────────────────────────────────────────────┴──────────────────────────────────────────────┤
│ DRT cascade · ZQ6 (all spectra)                                  DRT not computed [Compute] [⋯]│
│  ┌──────────────────────────────────────────────────────────────────────────────────────────┐│
│  │                                   plot (2×1: full width)                                 ││
│  └──────────────────────────────────────────────────────────────────────────────────────────┘│
├───────────────────────────────────────────────┬──────────────────────────────────────────────┤
│ Retention · T02, ZQ6                   [⋯]    │ Nyquist · ZQ6 · after discharge  recomputed  │
│                                               │                     with engine vX.Y (example) [⋯]│
└───────────────────────────────────────────────┴──────────────────────────────────────────────┘
```
In Dashboard mode the library sidebar is collapsed (panels carry their own experiment ids) and the Properties panel is hidden
(Q8).

### 5.2 Picker (create / rename / duplicate / delete)

```
Dashboard: [ V2S3 cathodes ▾ ]
           ┌──────────────────────────────┐
           │ ✓ V2S3 cathodes     (6)      │
           │   DRT evolution ZQ6 (3)      │
           │   Compare snapshot  (5)      │
           │ ──────────────────────────── │
           │ + New dashboard…             │
           └──────────────────────────────┘
New / Rename modal:           Delete modal:
┌ New dashboard ───────────┐  ┌ Delete "DRT evolution ZQ6"? ───────────────┐
│ Name  [ V2S3 cathodes  ] │  │ Its 3 panels are removed. Experiments and   │
│ Columns ( ) 2  ( ) 3     │  │ data are not affected.                      │
│        [Cancel] [Create] │  │               [Cancel]  [Delete]            │
└──────────────────────────┘  └─────────────────────────────────────────────┘
```
Name rules: not empty, unique ignoring case; errors are shown in the modal (no silent failures).

### 5.3 Grid layout and panel sizes

```
columns = 2 (flow layout, panels in `position` order, wrapping)       sizes (w × h in cells)
┌────────┬────────┐                                                   1×1  one cell (4:3 card)
│ P1 1×1 │ P2 1×1 │      P3 2×1 = full width, one row                 2×1  full width, one row
├────────┴────────┤      P4 2×2 = full width, two rows (large plot)   2×2  full width, two rows
│     P3  2×1     │      P5 1×1 beside P6 1×1                         (3 columns: 1×1, 2×1, 3×1, 2×2, 3×2)
├─────────────────┤
│                 │
│     P4  2×2     │
│                 │
├────────┬────────┤
│ P5 1×1 │ P6 1×1 │
└────────┴────────┘
```
Free x/y placement and drag-resize are **not** in v1 (Q2): order = position; size by a menu.

### 5.4 Panel menu `[⋯]`

```
┌───────────────────────────────┐
│ Edit… (open with this spec)  ▸│─── Experiment view / Compare One plot
│ Rename…                       │
│ Size                         ▸│─── 1×1  2×1  2×2
│ Move up        Move down      │      (Move to start / Move to end)
│ Move to dashboard…           ▸│
│ Duplicate                     │
│ Remove panel                  │
│ ───────────────────────────── │
│ Details (spec, stamps)        │
└───────────────────────────────┘
```
**Edit** = *round trip*: the source view opens with the spec applied (`apply_plot_spec`), with a banner
`Editing panel "dQ/dV · ZQ6" of "V2S3 cathodes"  [ ☆ Update panel ] [ Cancel ]`. This reuses the existing controls instead of
building a second editor (Q3).

### 5.5 `☆ Add to dashboard` flow

```
Experiment / Compare plot card header:   Voltage profile          [☆] [⤢ Expand]
                                                        │
                                                        ▼
                            ┌ Add to dashboard ───────────────────────────┐
                            │ ( ) V2S3 cathodes          (6 panels)        │
                            │ ( ) DRT evolution ZQ6      (3 panels)        │
                            │ (•) + New dashboard   Name [ B23 overview ]  │
                            │ Panel title (optional) [ ____________ ]      │
                            │ Size  (•) 1×1  ( ) 2×1  ( ) 2×2              │
                            │                     [Cancel]  [Add panel]    │
                            └──────────────────────────────────────────────┘
then a toast:   Added "Voltage profile · T02" to "B23 overview"   [Open dashboard]
```
The card shows ★ (filled) with the dashboard names in its tooltip when an identical spec is already in a dashboard.
Adding the same spec twice is allowed (several panels of one type are a requirement). The EIS workspace tabs get the same
button for Nyquist / Bode / KK and the DRT views.

### 5.6 Empty states

```
No dashboards in the project:                 Dashboard without panels:
┌────────────────────────────────────┐        ┌─────────────────────────────────────────────┐
│        ▣  No dashboards yet         │        │  "V2S3 cathodes" is empty                   │
│ Click ☆ on any plot in Experiment   │        │  Click ☆ on a plot in Experiment or Compare │
│ or Compare to start one.            │        │  to add it here.   [ + Add panel… ]         │
│              [ + New dashboard ]    │        └─────────────────────────────────────────────┘
└────────────────────────────────────┘
Panel states:   ⏳ rendering skeleton · ⚠ badge (3.6) · ✖ error card · DRT "not computed [Compute]" ·
                "Experiment EXP-0003 no longer exists" [Remove panel]
```
`+ Add panel…` (dashboard toolbar) offers "Pick a plot type, then choose experiments" using a minimal dialog that creates a default
spec — Q-item Q12 asks whether v1 needs it or whether ☆ alone is enough.

---

## 6. Performance plan

**Principles**
1. Opening a dashboard reads specs only (DB) and builds the layout with placeholders (skeletons) in the same turn.
2. Render order: panels in `position` order; the first screen's worth (rows that fit the viewport, from the dashboard
   `columns` and panel sizes) renders inside **one** busy task ("Rendering dashboard…", overlay as today); the remaining panels
   render in deferred overlay-free follow-ups (`BusyController.run_after_busy`, `body.kabal-working` so waiters can wait), one
   panel per step so a click or scroll can interleave (the controller is single-task, latest wins).
3. Off-screen panels are rendered when scrolled into view (a small `IntersectionObserver` bridge reporting visible panel ids;
   Panel has no built-in visibility event — **to verify** the bridge works inside the current template in Step 4). Until then
   they stay as skeletons.
4. Reuse the caches that exist: per-experiment cycling bundles and figures (`figure_cache`, keys contain data SHA, metadata SHA,
   options, engine version), `compute_cycle_summary` memo, Lin-KK shared cache, and DRT results in `drt_results`.
   A spec maps to the same keys as the corresponding view figure, so a panel identical to what the user just looked at is a
   cache hit. Three dQ/dV panels with different experiments hit three different per-experiment bundles — no shared state.
5. **DRT panels are cache-only** (`svc.drt(..., compute=False)`): not cached → "DRT not computed [Compute]". Compute runs through
   the Phase 9d.1 machinery (progress, per-spectrum watchdog reset, Cancel). A dashboard open must never start a 33–37 s job.
6. Resize (1×1 → 2×1) and move are DB writes plus a layout change; the figure is **not** rebuilt (Plotly `autosize`), and
   figures are copies (cache returns copies), so a pane relayout cannot leak into the cache.
7. Cache size: `figure_cache.FIGURES` is an LRU of 24 figures; a dashboard with many panels can exceed that and evict
   entries it just built. The size must be revisited with the measured memory per figure (**to be measured** in Step 9);
   a soft cap of panels per dashboard with a warning is proposed (Q10).

**Measured numbers available today (not a prediction for dashboards):**
Compare, live, real ZQ6 / T02 / XCL08 (Phase 9d.1, server + browser): switch back to the 4-plot Dashboard 2.43 s total
(1.35 s server block); tick of T02 2.82 s (1.57 s). Experiment open, live: first plot visible 3.6–3.7 s (ZQ6), 4.0–5.6 s
(T02) with the EIS card deferred (`DESIGN_BACKLOG.md` section 12). A 6-panel ZQ6 + T02 dashboard is *not* estimated here:
**to be computed** by a new opt-in benchmark `tests/test_perf_dashboard.py` (cold and warm, time to first panel visible and
to idle, same method as `test_perf_open_first_plot.py`).

**Targets proposed for acceptance (to be agreed, Q11):** first row of panels visible within the time the current Compare
Dashboard takes for the same experiments; everything settled with caches warm faster than the cold run; DRT never
computing on open.

**Concurrency with the busy controller:** dashboard render = one `run_busy` + deferred follow-ups; ☆ capture and panel
menu actions never use `run_busy` (state reads / DB writes); "Compute DRT" in a panel is a cancellable `run_busy` task;
switching mode while follow-ups run drops them with a token (as the EIS card deferral does with its `_eis_defer_token`).

---

## 7. Reuse in Phase 8d (Create Figure / export)

* The unit of work of 8d is the **same PlotSpec** + a **style** (`figure_styles`, active style per project, PRD 11.6) +
  an **export spec** (width preset 1 column 8.5 cm / 2 columns 17.5 cm / custom, shape 4:3 / 3:2 / 1:1 / 16:9, format SVG /
  600 DPI PNG). `render_spec(spec, style, export)` calls the same renderer registry with `is_export=True`,
  `physical_width_cm`, `aspect_ratio` (parameters the builders already have, section 2) and applies the style
  (colours, line width, fonts, frame, ticks) in one place.
* `spec.style_id` is reserved (null = active style) so a panel or a saved figure can pin a style without changing the schema.
* "Create Figure" from a plot card = capture a spec (same `to_plot_spec`) → studio. "Export dashboard as multi-panel figure"
  = an ordered list of specs with panel letters; composing several Plotly figures into one export image is an 8d design
  question (not decided here; Q13).
* **Schema numbering:** PRD 11.6.2 stores styles in a `figure_styles` table, i.e. 8d also needs a migration. GEMINI.md
  lists 8d as "Next". The two migrations are independent (different tables); whichever lands first takes v10, the other v11
  (Q1).

---

## 8. Migration of the current Compare Dashboard and of its legend test

**Plan (do not remove the old one until the new one works):**
1. Phases 10.1–10.9 build the Dashboard view **beside** the Compare Dashboard (behind the third mode button; no change to
   Compare).
2. One-off helper in Compare Dashboard: **"Save as dashboard"** converts the current layout into specs (profile, dQ/dV,
   capacity & CE, retention, plus Nyquist when EIS exists) with the shared controls as selection, creating a dashboard
   "Compare snapshot". It is also the test vehicle: the **figures the renderer builds from those specs must be identical**
   to what the old Dashboard builds (the old branch uses the builders with `is_dashboard=True`; the renderer uses the same
   flag).
3. Golden gate: the existing Phase 9d.1 golden snapshots (`tests/_golden_local`, scenarios `compare_ticks`, `compare_variants`,
   `compare_plot_types`, `smoke_compare`, local and git-ignored) already fingerprint the dashboard figures (`dash_*` keys); a
   new golden test compares `render_spec(...)` fingerprints with them. Traces and layout sections are compared individually
   (as in `tests/golden_9d1.py`).
4. When the user accepts Dashboard v1: Compare's layout selector keeps only **One plot**; the dashboard grid, its panes,
   `_render_dashboard` and their CSS are removed in a separate commit, and `PRD.md` 11.1 is updated.
5. Tests that reference the Compare Dashboard today (files, mention counts from a grep of `Dashboard|kabal-dashboard`):
   `test_visual_smoke.py` (58), `test_compare_view.py` (8), `test_visual_drt.py` (5), `test_compare_drt.py` (3),
   `test_eis_ui.py` (3), `test_perf_step0_server.py` (3), `test_perf_bench_9d1.py` (2), `test_visual_drt_evolution.py` (2),
   and one each in `test_compare_drt_evolution.py`, `test_compare_selection.py`, `test_figure_cache.py`, `test_golden_9d1.py`,
   `test_golden_smoke_9d1.py`, `test_legend_placement.py`, `test_perf_step0_browser.py`. Each is classified in Step 10.10 as
   *moves to the Dashboard view*, *becomes a One plot test* or *deleted with the old layout*; none is deleted before the new
   view has an equivalent.

**The legend test.** `test_visual_smoke_auto_legend_placement` checks legend overlaps on Experiment, Compare One plot and the
Compare Dashboard cards. Its history (`DESIGN_BACKLOG.md` sections 10–11): it hid a real Capacity & CE legend overlap; that
was fixed in Phase 9d.1 (real margins and card size, per-axis normalisation, segment sampling) and the test now waits with
`visual_wait.idle`; it passed 3 of 3 runs afterwards. In the migration its Compare-Dashboard section is re-pointed at the new
panel cards (a CSS class for dashboard panels, still containing `kabal-plot-card`) and the overlap check runs on **every**
panel kind that draws a legend (the checker JS already iterates all plots). No "known intermittent" marker should remain; the
backlog entry is closed when the section moves.

---

## 9. Implementation steps (each ends with `pytest` + `ruff`, a report and a stop for review)

| Step | Content | Main tests |
|---|---|---|
| 10.1 | `core/plotspec.py`: dataclasses, JSON (de)serialisation, validation, spec migration registry; the 11 kinds with defaults | unit: examples of 3.4 round-trip, invalid / unknown / newer version cases |
| 10.2 | Storage v10: DDL, migration, `CANONICAL_PRIMARY_KEYS`, catalog CRUD (4.5) | v9→v10 with backup, Compact round trip, `save_copy_as`, rename / duplicate / delete / reorder, kind + version columns in sync |
| 10.3 | Renderer registry for the four cycling kinds (extract the `prepare_*` + builder calls from the views into shared functions, views call them too) | golden gate unchanged; renderer vs old dashboard figures equal |
| 10.4 | Dashboard view shell: third mode, picker, grid, sizes, empty states, session (`mode: dashboard`, `last_dashboard_id`) | unit + visual (picker, grid at 1903×960 and 1280×720) |
| 10.5 | `to_plot_spec` / `apply_plot_spec` for Experiment and Compare cycling kinds; `☆ Add to dashboard` flow; "Edit" round trip banner | state→spec→state identity; visual flow |
| 10.6 | EIS kinds (Nyquist, Bode, KK): spectra selection both mechanisms, KK options | identity tests; Nyquist figure equality with the card |
| 10.7 | DRT kinds, cache-only, Compute button (9d.1 machinery); `EvolutionControls.display_state()` | no compute on open (assert engine not called); cancel keeps cache |
| 10.8 | Panel menu (rename, size, move, move to dashboard, duplicate, remove, details) | unit + visual |
| 10.9 | Performance: lazy off-screen rendering, deferred follow-ups, badges (data / metadata / engine), cache sizing; `test_perf_dashboard.py` | measured report (cold / warm) |
| 10.10 | Migrate the Compare Dashboard: "Save as dashboard", golden equality, remove the old layout, re-point tests, PRD + backlog update | full suite + visual groups of ≤5 |

---

## 10. Open questions (each with a recommendation)

| # | Question | Recommendation |
|---|---|---|
| Q1 | Schema numbering with Phase 8d (`figure_styles` also needs a migration): which first? | Independent migrations. Dashboard takes v10 now if you want Phase 10 before 8d; styles become v11. `style_id` stays nullable in the spec. |
| Q2 | Layout: flow grid with sizes (1×1, 2×1, 2×2) or free drag-and-resize? | Flow grid + size menu in v1 (simple, robust, easy to test); free layout later if needed. Default 2 columns, 3 selectable. |
| Q3 | How does a user edit a panel: second editor inside the dashboard, or round trip through Experiment / Compare? | Round trip (open view with the spec, **Update panel** banner). Reuses all existing controls and tests; a second editor would duplicate every control. |
| Q4 | Stale policy: recompute with a badge, or freeze the figure until the user accepts? | Recompute with badge + *Accept* (as you specified); never rewrite the stored spec automatically. |
| Q5 | DRT in dashboards: compute on open, or cache-only with a Compute button? | Cache-only + Compute (cold run measured at 33–37 s for 19 spectra). |
| Q6 | Experiment missing (deleted): placeholder only, or allow choosing another experiment? | Placeholder with *Remove*; "choose another experiment" is a later feature. The name snapshot keeps the panel understandable. |
| Q7 | EIS spectra: store criteria (cycles / filter + One/Pick) or frozen spectrum ids? | Criteria (new spectra after a re-import appear; the panel footer states how many spectra matched). Offer "Freeze selection" only if you ask for it. |
| Q8 | Dashboard mode and the library sidebar? | Collapse the library and hide Properties in Dashboard mode (panels carry their own experiments); keep the toggle to reopen it. |
| Q9 | Capture zoom ranges / legend toggles in the spec? | No in v1 (recipes recompute and autoscale; ranges depend on pixel size). A later optional `view` field is compatible. |
| Q10 | Limits? | Soft cap 12 panels per dashboard with a warning; figure-cache LRU sized after the Step 9 memory measurement. |
| Q11 | Acceptance targets for a 6-panel ZQ6 + T02 dashboard? | Agree targets after the first measurements of Step 9 (none are promised now); fixed rule: DRT never computes on open. |
| Q12 | Is `+ Add panel…` (create a panel from the dashboard) needed in v1, or is ☆ enough? | ☆ only in v1 (one way to create a spec = capture from a real view); revisit after use. |
| Q13 | Multi-panel figure export (8d): compose Plotly figures into one image, or render each panel to an image and compose? | Decide in the 8d design; the spec list + panel letters are enough to start either way. |
| Q14 | Share dashboards between projects (export / import JSON)? | Later; specs reference project-specific experiment ids, so import would need a mapping step. |
| Q15 | When is the old Compare Dashboard removed? | After you accept Dashboard v1 and the golden-equality test passes; one phase of overlap, then a separate removal commit. |
| Q16 | Panel title: generated from the spec (follows experiment renames) or fixed text? | Generated by default; the optional user title overrides it. |

Not decided here (need your input before Step 10.1): Q1 (numbering / order with 8d), Q2, Q3, Q5.

---

## 11. Decisions (2026-10-24)

* **Q1** Phase 10 takes schema **v10**; Phase 8d (`figure_styles`) will take v11.
* **Q2** Flow grid with a size menu (1×1, 2×1, 2×2). Free drag / resize goes to `DESIGN_BACKLOG.md`.
* **Q3** Round trip: "Edit" opens Experiment / Compare preloaded with the spec; an **Update panel** button writes it back.
* **Q5** DRT panels are cache-only. If a result is missing the panel shows `Not computed · Compute (≈ N s)`, with N from the
  measured per-spectrum DRT time (a running value kept per project, initial value the Step 0 measurement of 1.2–1.4 s per spectrum).
* **All other questions follow the recommendations of section 10** (listed again at the top of the Step 10.1 report).

---

## 12. Step 10.5 implementation notes (2026-10-24)

* **`data_stamp`** covers, per member dataset: file hash, the parser version recorded in the dataset (`header_extra["parser_version"]`,
  written by `parse_file` from `core.parsers.PARSER_VERSION`; datasets imported before it existed count as "" until reprocessed)
  and a fingerprint of the stored timeseries (row count, time span, sums of voltage and current). A parser fix that changes the
  data for the same file therefore raises "data updated" once the dataset is reprocessed / re-imported; renaming does not.
  `PARSER_VERSION` must be bumped whenever a change makes the same file produce different stored data.
* **Experiment and Compare compute dQ/dV with different defaults** (found while writing the capture): the Experiment view uses the
  defaults of `prepare_dqdv_series` (ΔV 1 mV), Compare uses ΔV 2 mV. A spec therefore stores the values resolved at capture time
  (`delta_v_mV` 1.0 from the Experiment view, 2.0 or what the user typed from Compare). A panel captured in Compare with ΔV 2 mV
  cannot be shown exactly by the Experiment view, so **Edit opens Compare One plot** in that case (the banner says why).
* **`display.color_by`** (`experiment` | `cycle`, profile and dQ/dV only): one experiment coloured by cycle with a colour bar (the
  Experiment look, set when captured there) or one colour per experiment (the Compare look). `cycle` needs exactly one experiment.
* **Edit rule:** a single-experiment cycling spec opens in the Experiment view only when the Experiment view can reproduce it
  exactly (`spec_capture.experiment_edit_problem`); everything else opens in Compare One plot. EIS kinds are not editable yet
  (their ☆ and Edit arrive with steps 10.6 / 10.7).

---

## 13. Step 10.5b – dQ/dV settings (plan, not implemented)

Status: **implemented 2026-10-25** (overnight round; commits "feat(10.5b)" in `git log`). The sections below are the plan as written; what differs is listed in 13.5. Facts in 13.2 were read in the code before the change.

### 13.1 Decisions
* **Default ΔV = 1 mV**, as in PRD 9.2 ("default 1 mV, adjustable 0.5–10 mV"). Compare's current 2 mV is the exception.
* **Smoothing window and polynomial order join ΔV** in one shared group, "dQ/dV settings", exposed in both views.
* **One value per project.** Saved panels keep their own values in the spec.
* **Before the default changes, show the 1 mV vs 2 mV comparison on ZQ6 and T02** (peak positions and curves). Its numbers are
  **to be computed** from the real data; none are stated here.

### 13.2 What the code does today
* Experiment view: no ΔV control; its dQ/dV uses the default of `prepare_dqdv_series` (`delta_V_V = 0.001`, i.e. 1 mV).
* Compare view: `delta_v_mv = 2.0` at start, with an input in the advanced settings (`_adv_delta_v_input`).
* Properties sidebar (`_dqdv_delta_v_input`, default 1.0 mV) and the legacy `dqdv_view.py` (`delta_V_V = 0.001`): a third, separate control.
* PlotSpec schema: `delta_v_mV` default 2.0, only required to be ≥ 0 (`core/plotspec.py`).
* Experiment's dQ/dV figure-cache key does not contain ΔV (it was fixed until now); Compare's per-experiment bundle key does.
* The session file stores only cycles, direction and units, so no saved ΔV exists to migrate.

### 13.3 Plan
1. **One constant** for the default and the range (0.5–10 mV) in `core/analysis/dqdv.py`, used by the spec schema, Compare, the
   Properties sidebar, the legacy tab and the renderer. The spec field gets the 0.5–10 mV range.
2. **One project setting** in `app_meta`, with catalog getter/setter in the style of `get_kk_threshold_pct` / `set_kk_threshold_pct`:
   ΔV, smoothing window, polynomial order. Editing in any view updates the other controls and persists immediately; it survives
   close / reopen and Compact.
3. **Visible and editable everywhere:** a ΔV (and window, order) field on the Experiment dQ/dV card and its expanded panel; Compare
   keeps its advanced inputs; the Properties sidebar input is bound to the same setting.
4. **In the spec:** capture writes the view's current values (as today). The special case `EXPERIMENT_DQDV` and the dQ/dV branch of
   `experiment_edit_problem` ("the Experiment view always uses …") are removed, so Edit opens the Experiment view for every
   single-experiment panel. Spec version stays 1 (the fields already exist); saved panels keep their own values.
5. **Edit sessions never rewrite the project default:** loading a panel's values into a view applies them to that view only;
   changing a field during an edit affects only the session and goes into the spec on Update; the banner says when the panel's
   values differ from the project default.
6. **Cache keys:** add ΔV, window and order to the Experiment dQ/dV figure key (otherwise a changed setting would serve a stale figure).
7. **Order of work:** (a) the 1 mV vs 2 mV comparison on ZQ6 / T02, shown to the user; (b) constant, project setting and cache key
   (backend); (c) UI controls and spec cleanup; PRD 9.2 and 11.1 updated.

### 13.4 Expected effects and tests (for the next test round)
* Compare dQ/dV output changes when its default becomes 1 mV: the Compare dQ/dV golden snapshots are regenerated with the diff
  listed. The Experiment snapshots should not change (**to be verified**).
* Unit tests: one constant everywhere; the setting persists across reopen and Compact; editing in one view updates the others;
  the Experiment figure and its cache key change with ΔV / window / order; capture → apply → capture is the identity; an edit
  session leaves the project default untouched; the 0.5–10 mV range is enforced in the spec and in the inputs.
* Visual test: the new ΔV fields in the Experiment view (card and expanded panel) and in Compare.
* Two commits: backend first, then UI and spec cleanup.

### 13.5 What was built (2026-10-25)
* **Compare default 1 mV** is its own commit. The 1 mV vs 2 mV comparison on the real ZQ6 and T02 is in `docs/overnight_report_2026-10-25.md` (computed from the data).
* **One constant** (`DEFAULT_DELTA_V_MV`, `DELTA_V_RANGE_MV`, window and order defaults / range) in `core/analysis/dqdv.py`; the PlotSpec schema enforces 0.5-10 mV; the legacy tab's input and Compare's input use the same range.
* **One project setting**: `CatalogManager.get_dqdv_settings / set_dqdv_settings` (`app_meta` keys `dqdv_delta_v_mV`, `dqdv_smoothing_window_mV`, `dqdv_savgol_order`); invalid stored values fall back to the defaults.
* **`ui/dqdv_settings.py`**: `DqdvSettings` (values, persistence, listeners, edit session) and `DqdvFields` (the three inputs). The Experiment card and expanded view, the Compare advanced inputs and the Properties inputs are views of it.
* **Spec**: capture writes the view's values; `EXPERIMENT_DQDV` and the dQ/dV branch of `experiment_edit_problem` are gone, so every single-experiment dQ/dV panel with colour-by-cycle opens in the Experiment view. Applying a spec starts an edit **session** (shown in every view, never saved); Update panel / Cancel / leaving for the Dashboard ends it and puts the project values back; the banner says when the panel's values differ from the project's.
* **Experiment dQ/dV figure cache key** contains step, window and order (test: back to the first values gives the first figure from the cache).
* Open: the *Properties* panel is hidden in every mode today, so its three inputs are only bound (not visible to the user) until it is shown again.


---

## 14. Status of steps 10.1–10.10 (written at the start of the XRD run, 2026-10-27)

Evidence = commits in `git log` plus the test files named; read from the repository in this session, not re-run for this table
(the last full run is in `docs/overnight_report_2026-10-25.md` section 5).

| Step | Status | Commit(s) | Test evidence | Not done |
|---|---|---|---|---|
| 10.1 core PlotSpec | **done** | `43b8153` | `tests/test_plotspec.py` | – |
| 10.2 storage v10 | **done** | `3362584` | `tests/test_dashboard_storage.py` (Compact, copy, rollback) | – |
| 10.3 renderer, cycling kinds | **done** | `0e17704`, `29e2baf` | `tests/test_panel_render.py`; golden gate | – |
| 10.4 Dashboard view shell | **done** | `b28c8a4` (+ picker combobox `d864d0a`, `d01e04e`) | `tests/test_dashboard_view.py`, `tests/test_visual_dashboard.py` | – |
| 10.5 to/apply spec, ☆, Edit round trip | **done** (cycling kinds) | `ae89c9d`, `541f73b`, `62c6570`, `add52fd`; A1–A7 `de14023`…`86eb7ee` | `tests/test_spec_capture.py`, `tests/test_add_to_dashboard.py`, `tests/test_visual_overnight_a.py` | Edit of EIS/DRT panels |
| 10.5b dQ/dV settings | **done** | `6dbdcef`, `168fc41`, `44b51db` | `tests/test_dqdv_settings.py`, `tests/test_dqdv_settings_ui.py` | Properties inputs are bound but the panel is hidden |
| 10.6 EIS kinds (Nyquist, Bode, KK) | **partly** (Part C) | `d70e0e1` | `tests/test_eis_dashboard.py` | Edit of EIS panels; ☆ for Compare's Nyquist/Bode (Q2 of the overnight report) |
| 10.7 DRT kinds | **partly** (Part C) | `8f122da`, `8677ed7` | `tests/test_eis_dashboard.py`, `tests/test_drt_progress.py` | Cascade, Heatmap, Peak tracking panels; `EvolutionControls.display_state()`; Edit |
| 10.8 panel menu | **partly** | size menu, Expand, Edit, Present in `b28c8a4`, `0f87ee4` | `tests/test_visual_overnight_a.py` (expand/present) | Rename, move up/down, move to dashboard, duplicate, remove panel, details (the store methods exist; no UI calls them) |
| 10.9 performance | **partly** | deferred rendering after the first screen and badges in `b28c8a4`, `29e2baf` | `test_panels_beyond_the_first_screen_are_deferred_in_a_live_session`, `test_badges_and_notes_show_in_the_footer` | Off-screen lazy rendering (IntersectionObserver), badge Accept action, `tests/test_perf_dashboard.py`, figure-cache sizing |
| 10.10 migrate the Compare Dashboard | **partly** | `6660f09`, `54e8070`, `ce527a5` | 10.3 equality test now against the One plot figure; golden snapshots rewritten | "Save as dashboard" helper (dropped: the old layout is gone); backlog/PRD cleanup of leftovers (unused CSS constants) |
