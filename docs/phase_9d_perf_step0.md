# Phase 9d, Step 0 — performance measurements (no optimisation done)

Data: the local real files (ZQ6 = `1-3M V2S3 Li2S`, T02 = `1-8M V2S3 Li2S`, XCL08 = the XCL08 files of `tests/data`). Tools (opt-in,
`KABAL_PERF=1`): `tests/test_perf_step0_server.py` (headless app: cProfile, timing spans, DuckDB statement timing, figure facts),
`tests/test_perf_step0_browser.py` (real server + Chromium: websocket frames, Plotly calls, long tasks, `run_busy` blocks, UI callbacks),
`tests/test_perf_step0_flaky.py` (legend test state at the moment of its checks), helpers in `tests/perf_tools.py`.
cProfile inflates Python-heavy code (ZQ6 cold click: 6.0 s under cProfile vs 3.7-4.0 s without): read its numbers as proportions.

## 1. Opening one experiment (click in the library)

| Experiment (rows, EIS spectra) | headless cold | headless warm | live server block (run_busy) | live total (click to idle) |
|---|---|---|---|---|
| ZQ6 (125,364 rows, 8 spectra) | 3.7-4.0 s | 2.8-2.9 s | 4.8-6.1 s | 5.4-6.8 s |
| T02 (123,937 rows, 11 spectra) | 4.7 s | 4.2 s | 6.9-8.0 s | 7.5-8.7 s |
| XCL08 (21,645 rows, 4 spectra) | 1.5 s | 1.4 s | 2.8-3.0 s | 3.4-3.9 s |

Warm (caches filled) saves only 0.1-0.9 s: the catalog cache covers the DB part, nothing downstream is cached. Loading the app (empty canvas) 4-6.5 s live.

Where the 3.96 s of the ZQ6 cold click go (spans, no profiler):

| What | ms | share |
|---|---|---|
| `ExperimentView.set_active_experiment` (its 3 big plots, EIS card, summary) | 2565 | 65 % |
| the three legacy views refreshed although hidden: dQ/dV 393 + Profiles 302 + Efficiency 246 | 941 | 24 % |
| Data tab (`_update_data_tab`) | 273 | 7 % |
| DuckDB total (all statements, 150-250 calls) | 245 | 6 % |
| merge on read (`get_experiment_timeseries`, first time only) | 227 | 6 % |
| remaining catalog chatter (`get_dataset` x53, `get_eis_points` x24, `get_experiment_members` x19, `get_experiment` x11) | ~190 | 5 % |

(Overlapping, not additive.) Derived columns are negligible (`integrate_half_cycle_quantities` 4 ms, `compute_c_rates` 1 ms); `segment_timeseries` 117 ms (cProfile).

Top 10 costs of the ZQ6 cold click, cProfile (ms under the profiler; overlapping):

| # | Cost | ms | note |
|---|---|---|---|
| 1 | `compute_cycle_summary` | 1601 | 4 calls (data tab, `_compute_first_discharge_capacity`, `_rerender_active_plots`, `EfficiencyView.refresh`), never cached |
| 2 | `compute_active_current_mask` (pandas string regex on `step_type`) | 1142 | 36 calls / 68 segment masks; `re.search` 2.57 M calls = 768 ms own; callers: dQ/dV prep 404 (16 calls), Profile prep 228 (16), cycle summary 465 (4) |
| 3 | `build_dqdv_figure` | 965 | 2 calls (Experiment + dQ/dV view), 328 of it logging |
| 4 | `build_profile_figure` | 733 | 2 calls, 240 of it logging |
| 5 | `log_plotly_figure_metrics` (app logging: `fig.to_dict()` deep copy of every figure) | 628 | 7 calls |
| 6 | `prepare_dqdv_series` | 495 | 2 calls (overlaps #2) |
| 7 | Lin-KK on read (`points_for_plot`) | 402 | 8 spectra, recomputed on every open |
| 8 | `prepare_profile_series` | 416 | 2 calls (overlaps #2) |
| 9 | `build_nyquist_figure` | 299 | 1 call |
| 10 | `copy.deepcopy` (own+children 1.3 M calls, plotly + numpy `__deepcopy__`) | 638 | mostly #5 and `Figure.to_dict` |

## 2. Figures sent to the browser (serialised with `PlotlyJSONEncoder`)

| Experiment | figure | KB | traces | points | max points/trace | `to_plotly_json` ms | `json.dumps` ms |
|---|---|---|---|---|---|---|---|
| ZQ6 | profiles | 1034 | 9 | 16,006 | 2001 | 20 | 10 |
| ZQ6 | dQ/dV | 1346 | 9 | 20,342 | 2921 | 24 | 27 |
| ZQ6 | Nyquist (card) | 149 | 8 | 1,640 | 205 | 7 | 2 |
| T02 | profiles | 2436 | 20 | 38,015 | 2001 | 46 | 49 |
| T02 | dQ/dV | 3231 | 20 | 49,154 | 2928 | 57 | 64 |
| XCL08 | profiles | 844 | 8 | 12,570 | 1853 | 17 | 18 |
| Compare (3 exps) | Dashboard profile | 2323 | 19 | 35,334 | 2001 | 44 | 20 |
| Compare (3 exps) | Dashboard EIS | 360 | 23 | 4,715 | 205 | 166 | 7 |

Traces are already limited to about 2000 points each; the size comes from the number of traces (about 64 bytes per point). Serialising a figure costs 30-110 ms (EIS Dashboard figure: 173 ms).

## 3. Compare

Headless (no profiler), server side, whole library flow (ZQ6 opened first, then Compare): switch to Compare 0.01 s; tick ZQ6 2.1 s; tick T02 4.3 s; tick XCL08 4.7-4.9 s; One plot 2.2 s; back to Dashboard 3.7-3.9 s. Live (server block / total): tick ZQ6 3.2-3.8 / 4.3-4.9 s; tick T02 6.0-7.2 / 6.9-7.9 s; tick XCL08 6.3-7.3 / 7.5-8.1 s; One plot 1.9-2.1 / 2.7-3.3 s; Dashboard 3.1-3.8 / 4.1-5.3 s; switch to Compare 0.2 s server (the client total of such short actions includes up to 2.5 s of waiting for a busy flag that may never appear: use the server figure).

Every tick rebuilds the figures of *all* selected experiments (cost grows with the number of experiments: 2.1 → 4.3 → 4.7 s headless). In the tick T02 profile: `compute_cycle_summary` 7 calls, `build_dqdv_figure` and `build_profile_figure` 2 calls each, `log_plotly_figure_metrics` 1.65-1.8 s of 8.9-9.8 s under the profiler; 46 calls of `get_experiment_members` and `get_experiment`, 104 of `get_dataset` (about 0.4 s of DuckDB).

DRT (real data, 19 spectra of ZQ6 + T02): cold compute 33-37 s (engine alone: 11.6 s ZQ6 for 8 spectra, 13.6 s T02 for 11 spectra, about 1.2-1.4 s per spectrum); stored in the project 0.4 s. Cascade / Heatmap / Peak tracking views then take 2-3 s each; the heatmap figure itself builds in 0.16 s and the cascade in 0.64 s.

## 4. Browser, serialisation and transfer (live, per action)

| Action | websocket | UI callbacks on the event loop (exec / wait) | Plotly calls (time, points) | longest browser task |
|---|---|---|---|---|
| open ZQ6 | 240 frames, 2.3 MB | 0.56 s / 0.39 s | 5, 0.54 s, 38k | 0.22 s |
| open T02 | 322 frames, 5.1 MB | 0.66 s / 0.46 s | 5, 0.33 s, 89k | 0.23 s |
| open XCL08 | 195 frames, 1.9 MB | 0.39 s / 0.12 s | 5, 0.19 s, 30k | 0.09 s |
| Compare: tick T02 | 202 frames, 2.1 MB | 0.71 s / 0.11 s | 5, 0.57 s, 48k | 0.33 s |
| Compare: Dashboard | 317 frames, 3.6 MB | 0.04 s / 0.08 s | 5, 0.48 s, 60k | 0.28 s |

Browser rendering is 0.2-0.6 s per action and no browser task blocks longer than 0.33 s; the localhost websocket carries 2-5 MB per open. More than 85 % of the time is the Python server (worker thread plus the event-loop callbacks).

## 5. The intermittent visual tests

- `test_visual_smoke_auto_legend_placement`: 8 runs on the smoke app all passed (14.5-16.8 s). At the *last* overlap check of **every** run a server block was still in flight (`run_busy` count 1), the page still showed the busy flag, Plotly had drawn 0.4-0.65 s earlier and the previous block had ended 1.3-1.6 s earlier. The test waits with `wait_for_timeout(300)` then `body:not(.kabal-busy)`; the busy flag is set a moment after the click and also drops between queued blocks ("latest wins"), so the check can run while the next redraw is still coming. The slowest blocks of those runs were `Adding to comparison` (3.0-3.9 s). The failure itself did not reproduce in these 8 runs, so the correlation is with the race window being open every time, not with observed failures.
- `test_visual_drt_lambda_manual_sensitivity_and_criterion` (15 s `wait_for_selector` timeout once in a group of 5): in three isolated runs none of its server blocks exceeded 2 s (29-30 s total); the one failure was in a grouped run. No link to a slow app path was found; machine load during the grouped run is the unmeasured candidate.
- Compare evolution test (49-52 s of 60 s before, one timeout in a group): its steps are dominated by the slow paths above (opening Compare 14-16 s of which cold DRT 3.5 s); it now takes about 28-33 s after the fixture change.

## 6. Proposed targets and candidate fixes (estimates are projections from the shares above, to be verified)

Targets: open experiment < 2 s live (now 3-8 s), Compare tick < 3 s (now 4-8 s), DRT first view of a project without waiting 35 s.

| Fix | Acts on | Expected gain (estimate) |
|---|---|---|
| Do not refresh the hidden legacy views / Data tab on open (lazy, on tab show) | 941 + 273 ms of 3960 | about 1.2 s (30 %) |
| Cache `compute_cycle_summary` per (experiment, mode, mass/area, first half cycle): 4 calls to 1 | 3 of 4 calls of 1601 ms (cProfile) | about 0.7 s plain |
| Replace the regex string matching of `compute_active_current_mask` by integer step codes / precomputed masks | 1142 ms (cProfile) incl. much of #1, #6, #8 | about 0.5-0.7 s plain |
| Log figure metrics only at DEBUG, or from sizes known without `to_dict()` | 628 ms (cProfile) | about 0.4 s plain |
| Cache built figures and series per (experiment, options); Compare keeps per-experiment series so a tick adds one experiment instead of rebuilding all | warm open (now 2.8 s), Compare ticks (2.1 → 4.3 → 4.7 s) | warm open under 0.5 s; tick cost about constant (roughly the 2 s of one experiment) |
| Cache Lin-KK per spectrum (and per options) in the project | 402 ms (cProfile) per open | about 0.25 s plain |
| Batch the per-item catalog queries (`get_dataset` x53, `get_experiment_members` x19-46, `get_experiment` x11-46) | about 0.2 s (open), 0.4 s (Compare tick) | 0.15-0.3 s |
| Lighter figures: float32/rounded x-y, drop per-point `customdata` in profile / dQ/dV traces | 2.3-5 MB per open, serialisation 30-110 ms per figure | smaller messages and serialisation, maybe 40 % (measure first); browser render is only 0.2-0.6 s |
| DRT: precompute in the background after import with a progress indicator; parallel across spectra (processes) | cold 33-37 s for 19 spectra | first view 0.4 s once stored; with 4 workers the compute would be roughly 4x shorter (to be measured) |
| Tests: wait for busy start then end then a settle step (a shared helper) instead of `wait_for_timeout(300)` + `not busy` | legend and other flaky waits | removes the open race window |
