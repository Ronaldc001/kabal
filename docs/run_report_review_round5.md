# Review round 5: smoothing without invalid input, overlay drawers, edit form polish (commits, none pushed)

`dbf8275` open questions · `879cc4b` smoothing · `d094a0d` drawer · `4182a92` form polish · plus this report.

## 1. Open questions of round 4
Answered in `docs/run_report_review_round4.md` (section "Open questions"):
* Bulk **Actions ▾ → Set state…** in the Library: kept, as you decided.
* `locked.batdb`: deleted with your OK (`%TEMP%\tmpcfau0l4g\locked.batdb`, 12 288 bytes, the only file in that folder; the empty folder too).
* A page that never connects: recommendation **yes**: show the existing disconnect banner ("Not connected to Kabal: reload the page") when no
  websocket is open 5 s after load. Not implemented; waiting for your go.
* New Project / Save Copy / Import dialogs: recommendation **yes**, move them to the worker-thread path of Open Project. Not implemented; waiting for your go.

## 2. Smoothing: invalid input is impossible, not rejected
* The window spinner has `start=5, end=301, step=2`: its arrows walk odd values only (11 → 13 → … → 21). The order spinner's `end` follows the
  window: `min(window − 2, 9)`, updated on every change, so its arrows cannot pass window − 2.
* A hand-typed value is rounded to the nearest valid one (`xrd_widgets.valid_smoothing`: nearest odd, a tie goes up, 12 → 13; below 5 → 5;
  above 301 → 301; order rounded and clamped to [1, window − 2]) and **written back into the field**, with a small muted note under the section
  ("Smoothing uses window 12 → 13 (odd, 5 to 301).").
* No field rejects the whole change any more: every numeric field is clamped the same way (background scale ≥ 0, Kα2 ratio 0–1, polynomial order
  0–10, SNIP iterations 1–2000, arPLS λ and ratio), each with its note under its own section. A peak normalisation without its peak applies the rest of
  the recipe unnormalised and says "Enter the peak's 2θ to normalise to it; until then the pattern is not normalised." `ProcessingParams.validate()`
  stays as a guard after the coercion; if it ever fails it is logged as an error and notified.
* A recipe stored with window 3 (allowed before) is shown as 5 with a note that the stored value is below the range and that 5 is used from the next change;
  the stored recipe itself is not rewritten by opening the scan.
* **Tests:** `test_xrd_ux2.py` (13 parametrised `valid_smoothing` cases, spinner bounds, stored window 3, every numeric field clamped);
  `test_xrd_smoothing_path.py` (app path: stepping 11 → 21 changes the plotted trace and the Active line at every step; one bad field (SNIP 0) does not
  block smoothing; peak normalisation without a peak); browser `test_visual_xrd_smoothing.py::test_visual_window_arrows_step_through_odd_values_and_change_the_trace`:
  clicks the window spinner's ▲ five times, the field shows 13, 15, 17, 19, 21 and the `smoothed (w/3)` trace of the Processing preview (y values read
  from the Plotly div) differs from the previous step every time; the status line ends with "smoothing 21/3".

## 3. Editors in an overlay drawer (no relayout)
* One component, `ui/drawer.Drawer`: a root of its own in `<main>` (its wrapper takes no space), the layer is `position: fixed; inset: 0` with a
  dimmed backdrop (`rgba(15, 23, 42, 0.32)`), the sheet is absolute on the right, **420 px**, `max-width: 90vw`, full height, `overflow-y: auto`, shadow
  `-8px 0 24px`. Header: title and ✕ (tooltip "Close (Esc)"), sticky while the form scrolls. Closes with ✕, Esc or a click on the backdrop; linked
  drawers are mutually exclusive (per page; nothing is shared between browser sessions).
* Which editors pushed content (checked in code):
  * **Edit Experiment Info**: a 520 px column *in the main row* beside the canvas, so every plot shrank by 520 px. Now the drawer.
  * **Library bulk editors** (Assign batch, Assign composition, Set reference electrode, Set state): opened inline under the action bar and pushed the
    Library list down. Now they open in one drawer titled after the action, with "N selected items" at the top; Apply / Cancel unchanged.
  * **Compare**: its controls card is fixed at 280–320 px with its own scroll; its sections fold vertically only, no plot changes width. Nothing to change.
    The XRD workspace's Scan properties card is in a fixed 350 px column: same. The Properties sidebar is hidden in every mode; a leftover line that
    re-showed it when the side sheet closed outside Experiment mode is gone.
* **Browser test** `tests/test_visual_drawer.py` (1280 × 720): the bounding box of every displayed Plotly plot (at least the 4 cycling cards in
  Experiment, asserted; read with `getBoundingClientRect`) is identical before opening, while open, after scrolling the drawer, and after closing with ✕, with Esc and with a
  backdrop click; in Compare, the plot boxes and the Library panel's box are identical with the Library drawer open and after the backdrop click.
  Measured sheet: 420 px wide, right edge at the window edge, full height, `overflow-y: auto`, a shadow, layer `position: fixed`. At a 420 px window the
  sheet is ≤ 90 vw with no horizontal overflow. Non-visual `tests/test_drawer.py`: open/close, Esc/backdrop request, ✕, linked drawers, and the app
  mounts both drawers outside the main row.

## 4. Edit form polish (`docs/ui_style.md`, new section "Edit forms")
* Cause of the old look: the form's CSS (`CSS_FIELD_STYLES`) is page-level and never reached Panel's shadow roots, so headings, help texts and field
  boxes all rendered as plain text. `metadata_editor.polish_form` now attaches per-component stylesheets after the form is built.
* "Identification", "Cell", "Notes", "Files": 15 px, 700, accent `#1f3a5f`, 1 px hairline under them (computed style read in the browser:
  `15px / 700 / rgb(31, 58, 95) / 1px`).
* Each field is a bordered box; its help text is inside, directly under the input, 12 px muted `rgb(91, 94, 100)` (read in the browser).
* ✓ Confirm: small outline button (28 px high, white background, both read in the browser), level with the input. "✓ Confirm all suggestions (N)" at
  the top when more than one field is amber; it runs every field's own confirm, redraws once and tells the views once (`tests/test_metadata_form_polish.py`).
* The form scrolls with the drawer: the editor had its own scroll box and padding, and Panel's default `max-height: 100%` capped it at the drawer
  height (found by reading the heights through the shadow roots: 688 px visible of 2242 px). Both removed; the drawer scrolls the whole form
  (`scrollTop = 420` is reached, asserted).

## 5. Screenshots at 1280 × 720 (`tests/test_visual_drawer.py`, AAA1 with batch and cell ID read from the file name, unconfirmed)
* `test-artifacts/drawer_experiment_closed_1280.png`: Experiment view, Library on the left (B21 · AAA1 selected, with the row's hover tooltip
  "B21 · AAA1" still showing from the click), the controls card (Cycles, Direction, Units), the summary card "B21 · AAA1" with its four buttons, and the
  top of the Voltage profile and dQ/dV cards; the plots' x axes are below the fold at this height (as in round 4).
* `test-artifacts/drawer_experiment_open_1280.png`: the same page, dimmed, with the drawer over its right third (x ≈ 860 to 1280). The page under it is
  unchanged: the summary card and the two plot cards keep their place and size and run under the drawer (the dQ/dV card is cut at the drawer's left edge,
  not narrowed). Drawer: "Edit Experiment Info" and ✕ on one header line with a hairline under it; a muted "Experiment: EXP-0001"; the amber
  "✓ Confirm all suggestions (2)"; Display Name; the heading "Identification" with its hairline; then bordered field boxes: Lab Notebook ID (white,
  help "Project laboratory notebook reference" under its input), Batch and Cell ID (amber boxes, value, a small outlined "✓ Confirm" on the right of
  the input, help "Suggested from filename (B21)" / "(AAA1)" in amber text under it), Composition (amber, "Not detected in the file name: type it …"),
  Description, and the start of Potentiostat Channel.
* `test-artifacts/drawer_experiment_open_scrolled_1280.png` (drawer scrolled by 420 px): the header stays on top; Composition, Description,
  Potentiostat Channel, Start Date, Reference Electrode, then the heading "Cell" and Active Mass. Every help line sits inside its own box.
* `test-artifacts/drawer_library_batch_1280.png`: Compare with AAA1 and CCC1 ticked, the page dimmed, the drawer "Assign batch" with "2 selected items",
  the batch field and Apply / Cancel; the Library list and the Compare profile plot are where they were.

## 6. Test runs (2026-11-03, at commit `f785483`)
Non-visual suite as 3 pytest processes split by file name, then the visual files touched this round in groups of 2 (`test_visual_smoke` alone: it
holds 29 tests). **All green; no failures, nothing to fix.**

| Run | Files | Result | Time |
|---|---|---|---|
| non-visual chunk 1 (`test_a*`–`test_d*`) | 33 | 304 passed | 5:21 |
| non-visual chunk 2 (`test_e*`–`test_r*`) | 54 | 507 passed, 11 skipped, 4 deselected | 5:26 |
| non-visual chunk 3 (`test_s*`–`test_x*`) | 33 | 377 passed | 5:07 |
| visual 1: xrd_smoothing + drawer | 2 | 7 passed | 2:11 |
| visual 2: xrd_ux2 + step7_screens | 2 | 12 passed | 3:49 |
| visual 3: smoke | 1 | 29 passed | 5:26 |

The 120 non-visual files are all covered (33 + 54 + 33; new this round: `test_drawer.py`, `test_metadata_form_polish.py`). `uv run ruff check`: clean.

Memory and processes (free physical memory; counts of `python*`, `chrom*`, `headless_shell*`). The snapshot before and after chunk 1 was not taken: my
snapshot script was refused by the machine's PowerShell execution policy; from chunk 2 on it ran inline.

```
18:42:53 before non-visual chunk 2  free 3.47 GB  python 2  chromium 0  headless_shell 0
18:48:22 after  non-visual chunk 2  free 3.49 GB  python 2  chromium 0  headless_shell 0
18:53:33 after  non-visual chunk 3  free 3.6 GB   python 2  chromium 0  headless_shell 0
18:56:04 after  visual group 1      free 3.54 GB  python 2  chromium 0  headless_shell 0
19:00:03 after  visual group 2      free 3.5 GB   python 2  chromium 0  headless_shell 0
19:05:34 after  visual group 3      free 3.69 GB  python 2  chromium 0  headless_shell 0
```

Free memory stayed between 3.47 and 3.69 GB and no chromium or headless_shell process was left after any run. The 2 python processes were there before
the first snapshot and after the last; in round 4 they were a running Kabal app. I did not check what they are this time.

## Open questions (answered 2026-11-03, implemented in the follow-up below)
1. Library drawer over the list: **non-modal** (no backdrop, the selection stays editable, "Applies to N selected" live). Edit Experiment Info stays modal.
2. "Confirm all": **kept filled** as the single primary action; per-field Confirm stays outlined.

# Follow-up (your answers): non-modal Library drawer, connection banner, dialogs on the worker path

`9c0f46a` dialogs · `825ee36` banner · `ebec148` non-modal drawer · plus this update. None pushed.

## A. Library bulk-action drawer is non-modal
* `Drawer(..., modal=False)`: the layer is only the sheet's 420 px strip (`position: fixed` on the right, transparent), so nothing dims or covers the
  page beside it; ✕ and Esc close it, a click on the page does not. Edit Experiment Info keeps the modal default (backdrop, click closes).
* The header has a muted subtitle: **"Applies to N selected"**, recomputed on every Library tick while the drawer is open (the Set state note
  "Applies to N XRD scans of the selection" too); unticking everything closes the drawer. The old "N selected items" line in the body is gone.
* Tests: `test_library_actions.py` (non-modal; 1 → 2 → 1 selected while open, scan count 2; closes at 0), `test_drawer.py` (no backdrop CSS, subtitle,
  Esc), browser `test_visual_drawer.py::test_visual_library_bulk_editor_is_a_non_modal_drawer_over_compare`: the layer measures 420 px at x = 860 with a
  transparent background; with the drawer open BBB1 is ticked in the Library and the header goes from "Applies to 2 selected" to "Applies to 3
  selected", then back to 2 on untick; a click at (600, 400) leaves it open; Esc closes it; the Compare plot boxes are identical before opening and
  after closing (the ticks in between legitimately change the plot). Screenshots: `test-artifacts/drawer_library_batch_1280.png`,
  `drawer_library_batch_3_selected_1280.png` (page not dimmed, three ticks, "Assign batch / Applies to 3 selected" in the drawer header).

## B. "Confirm all" stays filled
No code change; `docs/ui_style.md` now says it is the form's single filled (primary) action and the per-field ✓ Confirm stays outlined.

## C. "Not connected to Kabal: reload the page"
* A script in a pane only runs after the page has connected, so the watch is in the template's `<head>` (`ui/kabal.html`): it replaces `WebSocket` with
  a **subclass** (so `WebSocket.OPEN` and the other static constants Bokeh reads stay intact) that records the first `open`; 5 s after load, if none
  opened, a fixed banner (light DOM, `role="alert"`) says **"Not connected to Kabal: reload the page.** Your data is saved." with a Reload button. It
  hides if a socket opens later. The existing banner for a connection *lost* later is unchanged.
* Tests: `test_connection_banner.py` (the watch is in the preamble, subclass, 5000 ms, reload); browser `test_visual_connection_banner.py`: with a
  `WebSocket` that never opens (installed before any page script), no banner at 3.5 s, the banner with its text and Reload button by 5–9 s,
  `kabalWsOpened` false (`test-artifacts/noconnect_banner.png`: the white bar at the top, the rest of the page empty); a normal page has
  `kabalWsOpened` true and no banner after 5.5 s.

## D. New Project, Save Copy and Import on the Open Project path
* `_ask_then` (dialog in a worker thread, result back on the session's loop, a second dialog refused, every error logged and shown) now serves all four:
  New Project ("Creating…") and Save Copy ("Saving…") on the Project ▾ button; Import Files ("Choosing files…") and Import Folder ("Choosing
  folder…") on the **Import data** button (the import chooser closes first). The button is disabled while the dialog is open.
* "Nothing happens" protections: the Project menu already fires on the same item twice (`onlychanged=False`); the Import button is a plain button
  (every click counts). A click while a task runs now **says why** everywhere (`_notify_busy`): before, the Import button and the Import Files /
  Folder buttons dropped it silently. A cancelled Import Files says "No files selected." as before.
* Tests: `test_open_project.py` (+4): New Project and Save Copy cancelled 10 times each, each call saw "Creating…" / "Saving…" with the button
  disabled, back to "Project ▾" after; both complete after the dialog (copy file written, new project active); Import Files and Folder 5 times each
  with "Choosing files…" / "Choosing folder…" on the Import button, 5 "No files selected.", chosen files reach the review dialog; while busy,
  Import button, Import Files and New Project each give the busy message and no dialog. Browser `test_visual_project_dialogs.py`: New Project and Save
  Copy twice in a row each reach the stub dialog with the label and a disabled button; while the first dialog is open a Library search is answered by
  the server (the row disappears); Import data → Import Files… twice, "Choosing files…" disabled on the Import button
  (`test-artifacts/import_choosing_files.png`).

## E. Test runs (2026-11-03, at commit `ebec148`)
**All green; no failures.** `uv run ruff check`: clean. 121 non-visual files (34 + 54 + 33).

| Run | Files | Result | Time |
|---|---|---|---|
| non-visual chunk 1 (`test_a*`–`test_d*`) | 34 | 306 passed | 5:43 |
| non-visual chunk 2 (`test_e*`–`test_r*`) | 54 | 512 passed, 11 skipped, 4 deselected | 6:04 |
| non-visual chunk 3 (`test_s*`–`test_x*`) | 33 | 377 passed | 6:32 |
| visual 1: drawer + connection_banner | 2 | 5 passed | 1:23 |
| visual 2: project_dialogs + open_project | 2 | 4 passed | 1:04 |
| visual 3: xrd_ux2 + step7_screens (use the Library drawer) | 2 | 12 passed | 4:03 |
| visual 4: smoke (drives the import dialog) | 1 | 29 passed | 6:25 |

```
19:40:54 before non-visual chunk 1  free 3.15 GB  python 2  chromium 0  headless_shell 0
19:46:40 after  non-visual chunk 1  free 4.4 GB   python 2  chromium 0  headless_shell 0
19:52:48 after  non-visual chunk 2  free 3.49 GB  python 2  chromium 0  headless_shell 0
19:59:25 after  non-visual chunk 3  free 3.75 GB  python 2  chromium 0  headless_shell 0
20:01:09 after  visual group 1      free 3.82 GB  python 2  chromium 0  headless_shell 0
20:02:17 after  visual group 2      free 3.93 GB  python 2  chromium 0  headless_shell 0
20:06:30 after  visual group 3      free 2.64 GB  python 2  chromium 0  headless_shell 0
20:13:01 after  visual group 4      free 2.85 GB  python 2  chromium 0  headless_shell 0
```
No chromium or headless_shell process was left after any run. Free memory stayed between 2.64 and 4.4 GB, above the 2 GB stop threshold; the drop
after visual group 3 did not grow in group 4. The 2 python processes were present before and after (not identified this time).

## Open questions
None new. The real native dialogs (tkinter in a subprocess) were not opened in these tests; they are stubbed, as in round 4.
