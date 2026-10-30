# Run report: Phase 11b, XRD integration (2026-10-27)

Unattended run, one WIP commit per item, nothing pushed. Design and every default: `docs/phase_11_xrd_design.md`, section "Phase 11b".
Numbers below come from test runs; visual statements cite a saved image in `test-artifacts/` (git-ignored) or values read from the DOM / Plotly figure by a test.

## 1. Status per item

| # | Item | Status | Notes |
|---|---|---|---|
| 0 | Phase 11b design section | done | `docs/phase_11_xrd_design.md` |
| 1 | No XRD mode | done | Mode switch = Experiment / Compare / Dashboard; menu entry and old import button removed; sessions saved with mode `xrd` open Experiment. **Schema stays v11** (no change needed), so Phase 8d was to keep v12 (now v13). Existing scans open unchanged (migration test). |
| 2 | Unified import | done | XRD recognised by content (STOE magic, xrdml root, numeric 2/3-column pattern), not by extension; filename tokens (batch, cell, date, potential with the "p" decimal: `2p4V` = 2.4 V, `LI-3p05V` = 3.05 V) amber until confirmed; wavelength asked in the same dialog; attach by batch + cell (also to experiments created in the same import) or sample-only entry. |
| 3 | Library tags + Technique filter | done | Tags GCPL / EIS / CV / OCV / XRD on every entry; multi-select "Technique" dropdown beside Group by (Cycling / EIS / CV / XRD, nothing selected = All, OR semantics). |
| 4 | Experiment XRD card + workspace | done | Card only when the experiment has XRD; Expand opens a workspace built from `ExpandedChrome` with Pattern / Baseline / Peaks / Phases, 10° window navigator, 2θ / d / Q. Sample-only entries show the same card alone. |
| 5 | Compare | done | Plot types: XRD overlay, XRD cascade (optional reference sticks below, phase colour + label), XRD vs state of charge ("Ex-situ XRD at selected states of charge"), XRD heatmap vs potential (normalisation required, visible "relative" note). Picker offers only experiments with XRD while an XRD type is chosen. |
| 6 | Defaults | done | Compare: normalise to maximum, auto SNIP baseline (check box), 10° window; advanced under ⚙ Options; workspace suggests a baseline but never applies it by itself. |
| 7 | Dashboard | done | Kinds `xrd_soc`, `xrd_heatmap` added; `xrd_cascade` carries references; ☆ on every view; Edit works for all XRD kinds (pattern → workspace of origin; series → Compare); panel processing lives in the spec; "Set as scan default" button. |
| 8 | Pending decisions | done | Poisson test (k = 3, editable, counts before / after shown); STOE mode and counting time stay editable metadata; 0.3062 float unused; gemmi MPL-2.0 noted in PRD and README. |

## 2. Tests

* Full non-visual suite at the end: **928 passed, 11 skipped** (11 min 14 s); `uv run ruff check`: all checks passed. Before the run the suite had 876 passed (previous report); golden electrochemistry tests still pass untouched.
* Visual tests (one pytest process per group of at most 5): `test_visual_xrd.py` group 1 (library/card/workspace at 1903 and 1280, sample-only entry) passed; group 2 (Compare, dashboard, real STOE files) 3 passed; `test_visual_dashboard.py` 6 passed.
* New / rewritten: `test_xrd_integration_core.py` (content detection, "p" potentials, batch+cell matching, Poisson test), `test_xrd_heatmap_norm.py` (area / max / reference-peak normalisation, required), `test_xrd_compare_figures.py` (sticks, state of charge alignment, heatmap, dashboard round trip), `test_xrd_compare.py` (dropdown, picker restriction, controls, specs, Edit round trips), `test_xrd_ui.py` (tags, filter, card, workspace, sample-only, import dialog, session, migration), `test_visual_xrd.py`.
* Marker alignment is tested numerically: the marker y values equal the scans' potentials, each pattern's baseline sits at its potential, marker x equals the capacity of the profile at that voltage.
* Images read this run: `xrd_soc.png` shows markers 1–4 on the voltage profile on the same horizontal lines as patterns 1–4 (labels "1 · state1 · 2.40 V" … outside the plot on the right), and the Library dims the experiment without XRD with only the one with XRD checked. Others saved: `xrd_library_tags_*.png`, `xrd_card_*.png`, `xrd_workspace_*_*.png`, `xrd_cascade.png`, `xrd_heatmap.png`, `xrd_dashboard.png`, `xrd_sample_no_wavelength.png`, `xrd_real_pristine.png` (not all individually inspected).

### Caught and fixed along the way
* Real bug in my own tooling: PowerShell edits without `-Encoding` garbled `×` / `·` in three test files; repaired by reversing the mis-decode, diffs now only the intended lines.
* A plain-text file with a bad 2θ column no longer reached the ASCII reader after content detection became strict; `parse_xrd_file` now falls back to the ASCII reader for text files so the exact error is kept.
* Visual selectors: tag HTML lives in a shadow root (read with the deep-text helper); one race in the real-file test (clicked Expand before the page was idle).

## 3. Defaults chosen without the user

All in `docs/phase_11_xrd_design.md`, "Defaults chosen without the user" (Phase 11b). The ones that most change what you see: OR semantics in the Technique filter; auto SNIP baseline ON in Compare; state-of-charge figure puts each pattern's baseline at its scan's potential on a voltage axis shared with the profile; heatmap default normalisation = area; filename cell token = last `[A-Z]{1,4}\d+` token that is neither batch nor the first token; unconfirmed filename values are stored flagged (not discarded); auto-attach needs batch AND cell.

## 4. Open questions / not done

* **Obsolete files not deleted (rule 11):** `src/kabal/ui/xrd_workspace.py`, `xrd_import.py`, `xrd_series_views.py` are unused by the app. Please approve deleting them.
* The true operando view (heatmap against time with the voltage panel, reflection tracking) lived in the removed Operando section; the figure functions (`figure_operando`, `figure_peak_track`) and their dashboard kinds still exist and render, but **no Compare control reaches them any more**. Decide whether to add "XRD operando" / "peak tracking" types to the Compare dropdown.
* Replacing the old Compare view of timestamped operando scans: potentials interpolated from cycling still work in the state-of-charge and heatmap types; the time axis is only in the (now unreachable) operando figure.
* Edit of the other EIS / DRT panel kinds is still not available (Phase 10 leftover).
* Peak-count note for the Poisson test is shown in notes; no dedicated before/after table.
* The OCV tag is shown but is not a filter option (the brief lists four).
* Still unverified from Phase 11: Mo `.raw`, STOE transmission/reflection mode, 0.3062 float, real operando series, CIF intensities beyond Si.

## 5. Commits (after `3858141`)

`912b517` design · `b22207f` core (detection, filename tokens, Poisson) · `48da429` integration (library, card, workspace, import, mode removed) · `5fbf492` heatmap normalisation + plot builders · `59f67e8` Compare figure functions + spec kinds · `8d29944` Compare UI + dashboard Edit · `54aab9a` defaults doc + visual tests · following commits: PRD/README, migration test, visual fixes, this report.
