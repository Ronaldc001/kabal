# Review round: Compare regression, Library action bar, metadata, scan state, potential scale, schema v12

Commits (none pushed): `5f77834` Compare picker regression · `2b5d9f2` schema v12 · `40207f9` Library action bar · `d9c822f` + `b80ee68` metadata editor ·
`240d957` scan state in Experiment · `74fe015` potential scale · `704c33d` scan list layout + step 7 screenshot test.

## Step 1 (batch parsing): no code change, open question
`parse_xrd_filename` takes a batch only from a token `B\d+`. `2026_10_05_V2S3-Li2S_1-1M_MIX_RC` has tokens `2026, 10, 05, V2S3, Li2S, 1, 1M, MIX, RC`;
none is a batch token, so "No batch" is the documented behaviour, not a bug. Reading a batch from this name would be guessing (GEMINI rules 4, 10, 18).
"Re-read filename metadata" already exists (xrd_view); the new Library "Assign batch…" sets the batch of many scans at once.
**Needs your decision:** which part of such a name is the batch (if any)?

## Step 8 (test runs): incomplete, stopped on browser crashes
* Non-visual suite (after step 5): 1074 passed, 11 skipped, 140 deselected (visual).
* Visual group 1 (dashboard, drt, drt_evolution, expand_parity, library_resize): 52 passed.
* Visual group 2 (overnight_a, phase_9b3, phase_evolution_fixture, real_compare_timing, reference_scale): 19 passed, 10 errors, **all** `BrowserContext.new_page:
  Target crashed` at test setup (browser died, no assertion failed): phase_9b3 x2, phase_evolution_fixture, real_compare_timing, reference_scale x2, overnight_a x3.
  The two reference_scale tests passed when run alone earlier in this session.
* Visual group 3 (smoke, step7_screens, ux3, ux4, xrd) was stopped mid-run; group 4 (xrd_consolidation, xrd_ux, xrd_ux2) was not run in the group run.
  The new / changed tests of this round (ux2 action bar, scan list, stays-inside, mixed selection; step7 screens; the SOC test in test_visual_xrd) passed when run alone.
**Gaps to run next, in groups of 2-3 files:** the 10 errored tests above; group 3 and group 4 files.

## Second round (this file's follow-up)
Commits: `42d93ca` batch (3 sources) · `391b0fb` plot-button highlight · `fdc09f5` one-row Actions menu · `40e7afe` chip in the header row · `e42e78b` cascade width · `e2bba8c` batch spellings + screenshots.
Batch rule: manual > `B<number>` token > suggestion from the material text after the date (see docs/phase_11_xrd_design.md, 11f).
The four "real names" were not all given: the 10-05 name is the one in the PRD/design docs; `PSD7004_..._LPSCL_RC` and the B21 name come from the test data; the 10-27 name was
truncated in the request, so `2026_10_27_LPSCL_3-4mSc_RC` in the tests is an assumed ending.

Visual runs (groups of 3 files, one pytest process each, 10 s pause, free memory 6.4-6.7 GB before every group, no crash):
* the 10 errored tests of the first run + overnight_a/phase_9b3/phase_evolution_fixture nodes: 7 passed
* real_compare_timing + reference_scale + ux3: 10 passed
* smoke + ux4 + xrd: 37 passed, 1 failed (smoke metadata tab: the action bar's hidden batch editor had a "Batch" label that the test's locator hit first; label removed, test passes)
* xrd_consolidation + xrd_ux + xrd_ux2: 15 passed
Not re-run after this round's changes: dashboard, drt, drt_evolution, expand_parity, library_resize (52 passed before the round).
