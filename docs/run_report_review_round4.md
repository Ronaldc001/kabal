# Review round 4: smoothing, Open project, scan state chips, XRD toolbar (commits, none pushed)

`a6a558d` smoothing · `551675f` Open project · `fb6c4d9` state / cycle chips · `6bf45a1` one-row toolbar · `fb67b59` screenshots · plus this report.

## 1. Smoothing had no effect

**Evidence (app log, `%LOCALAPPDATA%\kabal\kabal.log`, read with your permission):** 2026-11-02 19:49:02 and 19:49:08, "Save processed pattern" was refused
with *"Smoothing needs an odd window of at least 3 points and an order of at most window − 2"*: the smoothing fields held an invalid pair at that moment.

**Where the setting was lost:** `ProcessingControls._apply` validates the whole recipe; on an invalid pair it wrote the message into a 12 px red line *under
Normalisation* and returned. The previous processing (no smoothing) stayed active, so the plot and the "Active:" line did not change, and nothing was logged.
Separately, the plot of the **Processing** tab (the only plot visible where the box is ticked) is the baseline preview, computed with `smooth=False`, so ticking
the box never changed the plot in front of you even when smoothing was applied.

**Why the earlier fix (`85b0cf0`) did not hold:** it made validation stricter (order ≤ window − 2 instead of < window) and clamped the order in the widget, but
kept the "reject the whole change" behaviour and its far-away message; its tests exercised `ProcessingControls` and `smooth_savgol` in isolation, never the path
workspace → store → figure, so nothing checked that the plotted trace or the Active line changed. It also left a trap: window 3 clamped the order to 1, and the
order stayed 1 when the window grew again.

A claim I checked and dropped: I first suspected that Panel does not send a value written inside a field's own callback back to the browser. A browser test with
the synchronous write showed the corrected value arriving, so that is not a cause.

**Fix:** the window is made odd and ≥ 3 and the order capped at window − 2 when read; the fields show the values used, with a hint ("Smoothing uses window 12 → 13");
the typed order comes back when the window grows; any change that cannot be applied is logged and shown as a notification; the baseline preview draws the smoothed
pattern ("smoothed (11/3)"). **Tests** on the real STOE scan (`PSD7010_..._pristine.raw`): app path (`tests/test_xrd_smoothing_path.py`) and browser
(`tests/test_visual_xrd_smoothing.py`), reading the plotted y values and the status line from the DOM: y differs from raw with smoothing on, changes again for
window 21, and the line lists "smoothing 11/3" / "smoothing 21/3"; an even window is corrected to 13 in the browser field.

## 2. "Open project" sometimes did nothing

**Cause (verified in code and by test):** the Project ▾ menu was watched on `MenuButton.clicked` with the default `onlychanged=True`. Panel's MenuButton sets
`clicked` to the item's name, so choosing **Open Project after an earlier Open Project** (for example after cancelling the dialog) did not change the value and
the callback never ran: no dialog, no log line. With the old watch the new test gets the dialog **1 time out of 10**; with the fix 10/10. Panel's own
`MenuButton.on_click` uses `onlychanged=False` for exactly this reason. The Library "Actions ▾" menu had the same bug (picking the same action twice did not close
its editor); fixed too.

**Log evidence:** 19:42:17 "Open Project clicked", dialog cancelled 19:42:20; then no "Open Project clicked" until 19:45:28, after two page reloads
(19:42:44 and 19:45:13). The page loaded at 19:42:55 never opened its websocket (no `101 GET /ws` until the 19:45:23 load), so every click on that page went
nowhere: this explains "a restart does not always fix it". A page that never connects shows no message today (the disconnect notice only fires after a
connection was lost); see open questions.

**The causes you listed:**
* a) dialog behind the window: **not seen in the logs.** The 40 most recent dialogs in the logs (2 to 46 s open) all returned a path or a cancel. Hardened anyway: the tk root is topmost, owned by
  the window that had the focus at the click, and takes the foreground (Windows `AttachThreadInput` + `SetForegroundWindow`); the dialog gets `parent=root`.
* b) a root never destroyed / a second dialog: each dialog is a fresh subprocess, so a leftover root could not survive a click; the root is now destroyed in
  `finally`, and a second dialog is refused while one is open (`DialogBusyError`, message shown).
* c) a swallowed exception: `open_project` already logged and showed its errors; the silent path was elsewhere: a click while **any** busy task ran
  ("Fitting plot…", "Restoring 3 plots…") returned without a word. Now it says "Kabal is busy (…). Try “Open Project” again when it is done.", and every
  exception of the menu callback is logged and shown.

**Also:** "Opening…" on the Project button at once, disabled while the dialog is open (the dialog runs in a worker thread, so the label really reaches the browser
and the server keeps answering); the previous project is checkpointed and closed before the new one opens, and is reopened if the new one fails; a locked file
names the holder: *"This project is open in another process (PID 23092, python.exe). …"* (DuckDB gives the PID on Windows; checked with a second process holding
a file). **Tests:** `tests/test_open_project.py` (10 dialogs in a row, refused second dialog, failing dialog / callback shown, busy click, two projects switched
10 times with no `.wal` left, failed open keeps the previous project, lock message) and `tests/test_visual_open_project.py` ("Opening…" visible and disabled,
the repeated click, the switch).

## 3. State and cycle as chips
The "Scans: state and cycle" panel and the State / Cycle fields of Scan properties are gone. The metadata line ends with two chips, "· Discharged ▾ · C1 ▾",
amber while unknown or unconfirmed; a click opens a small menu (states; C1–C10 and "Other…"), and picking stores and confirms the value (also the value already
shown). Screenshots: `test-artifacts/xrd_state_chips_before.png` (Unknown in amber, C1), `xrd_state_chips_after.png` (Discharged, C3, no amber).

## 4. Toolbar
One row: View [2θ ▾][log y][grid] │ Window [◀][10][▶][Full] │ Data [Raw|Processed|Both][Mark peaks]; 8 px inside a group, 8 + 1 + 8 px between groups (measured
in the browser at 1280 and 1903 px). Status line: "Version: [Active processing ▾] · no baseline · Kα2 off · smoothing 11/3". Export is ⬇ next to the ☆ with the
tooltip "Export CSV" (a CSS tooltip: Panel's FileDownload does not render `description`). `docs/ui_style.md` updated.

## 5. Screenshots (real scan, first 10° window)
`test-artifacts/xrd_card_1280_before.png`, `_1280_after.png`, `_1903_before.png`, `_1903_after.png`.
* Toolbar: one row at both widths (at 1280 "Mark peaks" ends before the right edge).
* Smoothing: visibly smoother at both widths: the 10–15° background goes from a dense jitter to a gently wavy line. Roughness of the plotted y (std of successive
  differences, 1334 points) 74.32 → 66.38. The sharp peak near 15.6° drops from about 3150 to about 2750 counts (read on the y axis): an 11-point window flattens
  narrow peaks, as Savitzky–Golay does.
* At 1280 × 720 the plot's x axis is below the fold (the plot is 560 px high); unchanged by this round.

## 6. Test runs
**Not completed.** The full non-visual run (`uv run pytest`) was stopped by Claude Code because the machine ran critically low on memory; no result was
produced and it was not restarted. The visual groups of 2 (xrd + xrd_card; xrd_consolidation + xrd_ux; xrd_ux2 + xrd_smoothing; library_layout +
library_resize; open_project + step7_screens; card_uniform) were therefore not run as a group run.

What did run during the round (targeted runs, all passing at the time of each commit):
* non-visual: `test_xrd_smoothing_path` (4), `test_open_project` (8), `test_storage` + `test_ui` + `test_library_actions` + `test_headless_dialogs` (68 with
  test_open_project), `test_xrd_ui` (25), `test_xrd_workspace_flow` + `test_xrd_ux_ui` + `test_xrd_ui` + `test_xrd_smoothing_path` + `test_xrd_compare` (71),
  `test_xrd_ux2`, `test_xrd_plots`; `uv run ruff check` clean.
* visual: `test_visual_xrd_smoothing` (3), `test_visual_open_project` (1), `test_visual_xrd_card` (5, both widths), the chips test of `test_visual_xrd_ux2`.
* not run after the changes: the rest of `test_visual_xrd_ux2`, `test_visual_xrd`, `test_visual_xrd_ux`, `test_visual_xrd_consolidation`,
  `test_visual_library_*`, `test_visual_step7_screens`, `test_visual_card_uniform` (the last two were edited for the chips).

## Open questions
1. **Library "Actions ▾ → Scan state"** (bulk, several scans at once) is still there. "One place only" could mean removing it too; I kept it because it is the only
   way to set many scans at once. Remove it?
2. **A page that never connects** (19:42:55 above) shows nothing. Add a small banner "Not connected to Kabal: reload the page" when no websocket opens within a few
   seconds?
3. New Project, Save Copy and Import still open their dialogs on the server's main thread (they get the "in front" and "never two" fixes, not the "Opening…" label
   and the free server). Move them to the same worker-thread path?
4. A temporary file `locked.batdb` from the lock probe is left in `%TEMP%\tmp…` (outside the repository; deleting it needs your OK).
