# GEMINI.md — Working rules for this repository

You are the developer of **Kabal**. The full specification is in `PRD.md`. Read it completely before doing anything.

## Rules
1. Work **one phase at a time** (PRD Section 14). At the end of each phase: run `uv run pytest` and `uv run ruff check`, summarize what was done, list open questions, and **stop for review**.
2. The stack is fixed (PRD Section 4). Ask before adding or changing any dependency.
3. `src/kabal/core/` must never import Panel, DuckDB or any UI/storage module.
4. Never guess a file format. If a sample file differs from the PRD, stop and report exactly what you found (header lines, column names, encoding, decimal separator).
5. Internal units are SI. Current sign: positive = charge. Capacity is always recomputed from current and time.
6. Every calculation needs tests. Prefer synthetic data with known answers, plus the sample files in `tests/data/`.
7. Never commit real experimental data or `.batdb` files. Keep `.gitignore` updated.
8. Code, comments, UI text and commit messages in **English**. Use type hints and docstrings.
9. No silent failures: surface errors to the user and log them.
10. When the PRD is ambiguous or marked **[ASSUMPTION]**, ask instead of deciding.
11. Even in auto-approve mode, NEVER run without asking first: deleting files or folders (Remove-Item, rm, del), git reset, git checkout --, git clean, git push, or any command that touches paths outside this repository. Exception: you may delete files you created in the current session that were never committed (scratch/probe files). Everything else still requires asking.
12. Never amend, rebase or rewrite commits that have already been pushed. Always create a new commit.
13. Run related tests during development; run the full suite (including visual) once at the end.
14. Never state numerical results (capacities, efficiencies, peak positions) in plans or reports unless they were computed from the data or copied from an approved validation report. If unknown, write 'to be computed'.
15. Never cite a file, header line or value you did not actually read in this session. If you did not verify it, say so.
16. Tests are protected by pytest-timeout; run uv run pytest directly; never wrap it in Start-Job.
   - NEVER run `uv run python -c` or scratch scripts that launch a browser or a Panel server. No inline -c browser scripts.
   - Browser checks ONLY as pytest tests marked `visual` (pytest-timeout 60 s applies).
   - Always close browser, context and Panel server in `finally` blocks.
   - The 90 s limit applies to commands that show NO progress for 90 s (hangs). pytest runs are governed by the 60 s per-test timeout; do not stop a pytest run that is making progress.
17. Domain rule: the user does not always import every technique of a sequence. Gaps in step numbering (e.g. 07 → 09) are normal. Linking must never require contiguous step numbers and must never warn about missing steps.
18. Domain rule: Experiments in the same batch may share the same cell ID and even date and channel, yet be different experiments (e.g. B22 · ZQ6 with 1 M vs 1-3 M electrolyte). The varying part of the filename (concentration, composition, C-rate, ...) is free-form, may be absent, and is never split into fields. Since Phase 11g (the user's explicit request) it is read as ONE free-text `composition` (plus a state word, a cycle token and a C-rate token such as `0p05C`), always as an amber suggestion until confirmed; the C-rate is only metadata and never enters a calculation. The batch comes only from manual input or a `B<number>` token.
19. Shell is Windows PowerShell 5.1: no `&&` (use `;` or separate commands), no grep/sed/cat (use Select-String, Get-Content), quote git args containing + or $ with single quotes.
20. Never describe a screenshot or UI state you did not capture in this session. Visual claims must cite a saved image path or values read from the DOM/figure.
21. In PowerShell never pass code containing > or < inline (python -c, uv run python -c); write a scratch file instead.
22. Never edit source/test files with PowerShell Set-Content/Out-File (it breaks UTF-8); use the editor tools.

23. Line endings are LF (`.gitattributes`: `* text=auto eol=lf`; `tests/data/` is byte-exact). When writing files from Python on Windows, pass `newline="\n"` (`Path.write_text` and `open(..., "w")` otherwise write CRLF, which once turned `kabal.html` into a 337-line diff).

24. Never wait in an unbounded loop (e.g. `until grep -q DONE …; do sleep …; done` with no end). Every wait has a deadline
   (at most 30 min, e.g. `timeout 1800 …` or a counted loop); when it expires, stop waiting, read the output files as they
   are and report what they show. Stop every background shell / test process you started before you report.

## Commands
- Run app: `uv run kabal`
- **Full test run = `tools/run_tests.ps1`** (`powershell -ExecutionPolicy Bypass -File tools\run_tests.ps1`): the non-visual suite in 8
  chunks of about 20 files (`-Part N` runs chunk N alone), each in its own pytest process, one log per chunk in `test-artifacts/logs/<date>/` (free memory logged
  first), 20-min deadline per chunk, summary table at the end. Visual: add `-Visual` (one file per process); `-Only a.py,b.py`
  picks files. **Never one giant pytest run**: a single process grows to about 3.5 GB and gets killed (DESIGN_BACKLOG.md 15).
- Related tests during development: `uv run pytest tests/test_x.py` (browser tests excluded by default).
- One visual file: `uv run pytest -m visual tests/test_visual_x.py` (Playwright UI smoke tests).
- Lint: `uv run ruff check`

## Current phase
Phase 11 (XRD) was built in unattended runs and awaits review: see `docs/xrd_run_report.md`, `docs/run_report_xrd_integration.md`, `docs/run_report_xrd_feedback.md`, `docs/run_report_xrd_ux.md`, `docs/run_report_consolidation.md` (11e: phase evolution from fitted peaks, stacked difference, measured references) and `docs/phase_11_xrd_design.md` (11b integration, 11c feedback round, 11d UX round). Schema v11 is taken by XRD, v12 is the reference-electrode migration and v13 the composition (Phase 11g). Phase 12 (rate capability) comes first and takes v14 (formulation) and v15 (12e rate settings, Active fraction removed); Phase 8d moves to v16.
Phase 12 — rate capability: design in `docs/phase_12_rate_capability_design.md`; step 12a (BCD/GCPLn as cycling with one shared technique table, rate-series assembly with a confirm dialog, `.mps` protocol, current-step detection, Capacity-card step bands) built (section 15); step 12b (1C = composition capacity × active mass, never the file battery capacity; post-rate role; no-capacity steps; Current selector in Experiment, Analyze and Compare stored in the PlotSpec; Rate capability card) built (section 16), review round 2 (one Cycles control, 2-s.f. C-rates, no-capacity rule, colours, Compare match by C-rate, control style) built (section 17); one theoretical capacity (typed > composition dictionary, section 18); schema **v14** = electrode formulation (components with roles, batch default + experiment override, project templates, amber until confirmed, derived masses, Library group/filter; section 20), utilization-above-100 % note, molar-ratio helper (reference only) and CV/CA hold detection, built and awaiting review (section 19). 12a and 12b needed no schema change. Section 21 (2026-11-06): derived CAM mass used as an amber active mass, schema **v15** (Active fraction migrated into CAM components; `experiments.rate_settings_json`), 12e (Rate capability ☆ / Dashboard kind `rate_summary`, PlotSpec v3; cycles excluded from the step means; formation confirm / reject; retention vs first step or within each step), file dialogs give the focus back to the Kabal window; built and awaiting review. No more formulation work.
Phase 8d (publication figures, schema v16; design in `docs/phase_8d_figures_design.md`): steps F0 (kaleido 1.5.0 spike) and F1 (Styles area, then a Figures view: style templates stored in the project, five built-in presets, editor, preview, `.json` export / import, project default) built 2026-11-09 and awaiting review: see `docs/phase_8d_f0_f1_report.md`. F2 (Style panel, the default template restyles the app's plots), its review round (cycle gradient, Compare colour modes, axis ranges, colour-vision preview, "Use my data", template preview) and F3 (single-plot export: SVG / PDF / PNG / TIFF, copy as picture, source CSV, embedded recipe) built 2026-11-10, awaiting review (design section 16). Review of 2026-11-10 built 2026-11-11 (design section 17): no `Figures` mode (the template editor is an overlay opened from the Style panel, "Edit templates…"), Style over the expanded / Analyze views, display names in curve lists, Compare colour by (experiment, current) in each plot's Plot Options, line and marker styles (template + per curve / group, PlotSpec `curve_styles`), typesetting (`core/typeset.py`); awaiting review. Still open: PowerPoint-safe SVG post-processor, "Open recipe…". Next: F4 (composer, opened from the Dashboard), F5 (polish).
Phase 14 — XPS (design and decisions in `docs/phase_14_xps_design.md`; PHI MultiPak files in `tests/data/xps/`, no vendor export: the reader is validated by byte accounting and physics, section 1.6). Step **14a** (reader, import as an XPS technique, XPS file-name convention `035V` = 0.35 V, region plots with a calibration reference; schema **v17**) built 2026-11-15; review of 2026-11-16 built (section 17: one entry per sample, schema **v18**; Library region chips; card redesign; 14f "Align spectra" designed); **14b** backgrounds (Shirley solved as a root, Tougaard, linear, joint / split ranges) built (section 17.6); its review (never above the data, automatic range at the side minima, Detach file) built (17.7); **14c** fitting (GL / pseudo-Voigt, doublets from the project's editable doublet table, links, quality, Detect peaks; own scipy layer, no schema change) built (17.8); its review (FWHM limits 0.5–6 eV, Detect by BIC with the models tried, fits on the calibrated axis, chemical-state names) built (17.9); **14d** quantification (shares by chemical-state name with 1σ from the area covariance; atomic % only with the user's RSFs for every line at one pass energy; step ④ Quantify) built (17.10); its review built 2026-11-17, awaiting review: include lines in atomic %, names kept on Detect again (17.11), counting-noise weights and weak-signal fitting with Place peak (17.12), survey labels from the cited Elam 2002 table and the chemical-state library (17.13), the guided workflow with locked steps (17.14). 2026-11-17: the guided workflow as stepper variant C with the Sample / This
region box and a ±2σ noise band on the fit residuals (17.18); **14e** depth profiles built, awaiting review (17.19: `.pro` entries,
"Depth profile" view, cycle 0 = template, areas / atomic % / shares per cycle, one shift per cycle; no schema change). Next: 14f
Compare / Dashboard.
Phase 10 — XRD follow-up (plan and decisions in `docs/phase_10_xrd_plan.md`, one sub-letter per section): 10a (normalisation
consistency, counts per second) done; 10b (Compare overlay with CIF phase lanes, also in the single-scan Experiment view) built.
Order agreed 2026-11-13: E (persist the Compare selection), F (delete one experiment, typed-"yes" confirmation for every
delete), G (Delete mode in the Library), then C (phase identification), D (semi-quantitative tracking), H (manual baseline).
Also open: the rest of section 19.6 (asymmetric labels, standalone CA, section 9 warnings, step overrides) when asked.
Round of 2026-11-19/20 (awaiting review, `docs/run_report_1119_xrd.md`): legend "✎ Edit legend" mode; labels: a name read from a
file is not a display name (schema **v19** = `experiments.name_source` / `name_confirmed`); XRD heatmap saturation and two-scale colour
bar, several CIF files at once, scan order (Potential | Reaction path | Acquisition order), Identify peaks (`core/xrd/identify.py`).
Round of 2026-11-21 (awaiting review, `docs/phase_14_xps_design.md` 17.24): XRD semi-quant "not determinable" phases, XPS card
layout, "✎ Edit legend" on every plot, Calibrate all with presets / Internal peak, named XPS analyses (schema **v20**,
`core/xps/analyses.py`). Second round of 2026-11-21 (awaiting review): no plot titles (description = file name, "Show plot title"),
axis titles / sample labels in the look (PlotSpec `plot_text`, `core/plot_text.py`), XPS Chemical states order / relative y / skipped
samples, Regroup keeps analyses, Edit-legend button placement. Third round of 2026-11-21 (awaiting review): title margin given back,
XRD cascade / heatmap sample labels, no duplicate legend ✎; XPS This region copy status, Acquisition details, automatic Shirley for all
regions, Seed from chemical states (`core/xps/state_seed.py`, centre bounds in the fit model), Apply this fit model to ticked samples,
Chemical states Bars | Lines (PlotSpec display `chart`), LA(α, β, m) line shape (m = Gaussian FWHM in eV; `core/xps/lineshapes.py`).

