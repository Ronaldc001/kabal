# Run report: review of 2026-11-15

Commits (no push): `0a3df32` one series table, `f180832` golden snapshots, `704105d` Compare controls / parity test, and this report.

## 1. Series table (Style panel + "Series…" editor)

See `docs/ui_style.md` ("Series table") and `docs/phase_10_xrd_plan.md` (review of 2026-11-15). Screenshots at 1280 × 800 on the
real rate cell (`tests/data/rate_bcd/`) compared with a synthetic cell, "Exp. × current", values in `test-artifacts/review1115_values.txt`:

* `test-artifacts/review1115_style_table.png`: Style panel, Plot = Voltage profile. One help line ("Colour, line and marker of each
  series."); header "▾ ■ B22 · XCL08" with its row "1 mA"; header "▾ ■ PROJA-3_100Dips10G_Pellet…" (name cut by the 320 px panel,
  full name in the tooltip) with rows 2 µA · C/150 (#e2904f), 5 µA · C/58 (#d55e00), 10 µA · C/29 (#ad4c00), 20 µA · C/14 (#843a00),
  1 µA · C/29… (post-rate, #efc29e); every row's swatch at x = 1092, Line at 1120, Marker at 1196 (68 px). "Shade cycles" and
  the disabled "Reset this plot" under the rows. No bar above the first header, no `<br>` in any text or tooltip (DOM).
* `test-artifacts/review1115_series_editor_table.png`: the same table in the 420 px Series drawer; the long name is shown up to
  "…LI-2p00 …", the post-rate row in full.

## 2. Test runs

Non-visual chunk 3 (the third list of the previous session, 54 files `test_phase8g3_features.py` … `test_xrd_workspace_flow.py`):
**662 passed, 0 failed, 10:29**.

Golden snapshots: the 3 Compare snapshots and `smoke_compare` were rewritten only after the candidates matched the old ones on
1182 of 1182 x / y arrays (details in `docs/golden_snapshots_pre_series/README.md`; old copies kept there). Afterwards
`test_golden_9d1.py` + `test_golden_smoke_9d1.py`: 12 passed.

Visual files, one at a time, 20-minute deadline each. **The list** (so it is not lost again): the original 12 —
`expand_parity`, `drt`, `drt_evolution`, `connection_banner`, `figures`, `xrd_card`, `xrd_card_norm`, `xrd_consolidation`,
`xrd_overlay_refs`, `xrd_smoothing`, `xrd_ux`, `xrd_ux2` — plus the files touched this round: `series_editor`, `series_table`,
`style_f2`, `smoke` (16 files, `tests/test_visual_<name>.py`).

| file | passed | failed | time | cause |
|---|---|---|---|---|
| expand_parity (run 1) | 15 | 6 | 10:55 | 2: the parity filter did not know Compare's "Series…" button (2026-11-14); 4: timeouts (page load 10 s, Analyze overlay 15 s ×2, spectra-match line 5 s), not seen again |
| expand_parity (run 2, filter fixed) | 17 | 4 | 11:05 | Compare's first shared section started 235 px below the Experiment one (limit 230): the invisible ✎-icon bridge took a 10 px flex gap. Fixed (`704105d`) |
| expand_parity (run 3) | 21 | 0 | 11:13 | |
| drt | 16 | 0 | 4:59 | |
| drt_evolution | 8 | 0 | 3:29 | |
| connection_banner | 2 | 0 | 0:29 | |
| figures | 3 | 0 | 1:23 | |
| xrd_card | 5 | 0 | 1:54 | |
| xrd_card_norm | 2 | 0 | 0:44 | |
| xrd_consolidation | 2 | 0 | 0:53 | |
| xrd_overlay_refs | 1 | 0 | 0:30 | |
| xrd_smoothing | 4 | 0 | 1:41 | |
| xrd_ux | 3 | 0 | 1:41 | |
| xrd_ux2 | 9 | 0 | 3:38 | |
| series_editor | 1 | 0 | 0:28 | |
| series_table (new) | 1 | 0 | 0:48 | |
| style_f2 | 2 | 0 | 1:29 | |
| smoke | 28 | 1 | 9:47 | `test_visual_smoke_controls_bar_and_busy_indicator`: `run_busy(slow_task)` called from the test right after the switch to Compare did not start within 5 s. Passed 2 of 2 run alone (22 s each). Not fixed; cause not proven (likely queued behind the Compare switch's own work in the full-file run) |

During development `test_visual_review_1110.py` (selectors updated) also passed: 2 passed.

`uv run ruff check`: clean.

## Open

* The smoke failure above: a possible test fix is `visual_wait.idle(page)` before step 5; not applied (not verified).
* "Shade cycles" stays one setting for the whole plot (`curve_styles["*"]`), as agreed.
