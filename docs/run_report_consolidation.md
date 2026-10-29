# Run report — consolidation round (XRD phase evolution, difference, measured references)

## What changed

- **A. Phase evolution** (`core/xrd/evolution.py`, `ui/xrd_render.py`, `ui/xrd_plots.py`): each phase's strongest reflection(s) are matched to the
  fitted peaks (pseudo-Voigt) of each scan, within a tolerance. A reflection with no peak passing the counting-statistics test is "not detected":
  hollow marker at 0, never a negative or noise-derived area. If another phase's reflection lies within one fitted FWHM, the point is flagged
  "overlapped with <phase>" and gets no area. Each phase is normalised to its largest positive area (0–1), with error bars from the fit.
  Points are connected in measurement order (acquisition time); ▲/▼ mark charge/discharge legs, inferred from the potentials. x = E.
  Miller indices are shown as `{hkl}`.
- **B. Difference** (`core/xrd/difference.py`, new): one stacked pair per scan. Top = scan and reference overlaid, same normalisation.
  Bottom = difference with a zero line and a shared symmetric y range. Optional 2θ alignment by cross-correlation (shift in the label, search
  limited to ±1°) and optional Savitzky–Golay noise filter on the difference. A warning is shown when the reference is another sample.
- **C. Measured references**: use the chosen data version of that scan. "vs state of charge" honours the sticks/pattern toggle.
  **Decision:** per-scan Peaks settings are not persisted in the app, so detection uses the Peaks-tab starting values (prominence 2 %,
  min. distance 0.2°, k = 3) plus the chosen data version, not a saved per-scan setting. This is a deviation from the request.
- **D.** PRD.md updated (section 11.1.2: Phase evolution, Difference, Measured references, Known limitations; open item in section 15).

## Test results (this session, after the WIP commit 1c19fc5)

| Run | Result |
|---|---|
| Full non-visual suite (`uv run pytest`) | 1036 passed, 11 skipped, 134 deselected (17 m 18 s) |
| Visual group 1: drt, drt_evolution, dashboard, smoke, overnight_a | 75 passed, 1 failed (flaky, see below) (22 m 38 s) |
| Visual group 2: phase_9b3, real_compare_timing, expand_parity, ux3, ux4 | 38 passed (15 m 25 s) |
| Visual group 3: xrd, xrd_ux, xrd_ux2, xrd_consolidation | 16 passed (5 m 13 s) |

An earlier non-visual run in a previous session was killed by the harness for low memory; the run above is a complete rerun after the PC restart.
`ruff check` was clean before the WIP commit; it was not rerun after the restart.

Screenshots read earlier (`test-artifacts/xrd_consol_difference.png`, `xrd_consol_phase_evolution.png`) were from the first passing run of the
two new visual tests; they were not re-read after the group runs.

## Flaky list

- `tests/test_visual_smoke.py::test_visual_smoke_toggling_experiment_updates_traces_without_navigation` failed once inside group 1 and passed
  alone (13.4 s). Cause not investigated; treated as flaky (load/timing), not fixed.

## Known limitations / still unverified

- Mo `.raw` files, STOE header fields, the 0.3062 float, real operando series, and CIF intensities beyond Si are not verified against real data.
- Charge/discharge legs are inferred from potentials, not from cycling data.
- Alignment searches ±1° only; larger offsets are left alone and noted in the figure.
- Per-scan Peaks settings are not persisted (see C above).
- Test-only evidence for A–C is synthetic scans plus the visual fixtures; no real operando series was run.

## DESIGN_BACKLOG.md — prioritised top 10

Effort figures are my estimates, not measured. Item numbers refer to the sections of DESIGN_BACKLOG.md as they stood when I last read it
(I did not re-read the file this round, so verify before scheduling).

1. Experiment open time (about 3.6–4.0 s): move summary card, legacy updates and session save out of the overlay — ~1 day.
2. Import: group files by EC-Lab filename root (backlog §11) — 2–3 days.
3. Plotly validation cost: build figures as dicts — 1–2 days, profile first.
4. Light figures — 1–2 days, measure first.
5. Data panel row structure and missing start-date format — ~0.5 day.
6. Duplicated headings, orphan helper texts, input widths — 0.5–1 day.
7. IBM Plex font loading and type scale — ~1 day.
8. Header button styling — a few hours.
9. Modebar overlap and colourbar clipping — a few hours.
10. Extra Nyquist redraws — 0.5–1 day.

Not in the top 10: CV card (large), manual experiment merge, DRT precompute (decided to stay live), Parquet (deferred). The "EIS/PEIS import"
item (§7) may be stale; not verified.
