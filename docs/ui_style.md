# Kabal UI style guide

Short and concrete. The tokens and stylesheets live in `src/kabal/ui/style.py`; the page colours in `src/kabal/ui/kabal.css`
(`--kabal-accent` = `#1f3a5f`, `--kabal-border` = `#e3e1dc`). Applied first to the XRD Experiment card (workspace); other views follow when they are touched.

## Spacing

* One grid: **8 px**. Margins, gaps and paddings between blocks are 8, 16, 24 ... (`style.GRID`). 4 px only *inside* a control (between a label and its box).
* A block of controls is separated from the next by 8 px, a section by 16 px.

## Segmented control (one style)

* A row of buttons with a shared border and **one filled active segment**: accent fill `#1f3a5f`, white bold text (white on accent is 11.48 : 1, computed).
  Inactive segments are white with grey text and a hover tint.
* Used for 2-5 mutually exclusive choices that are all visible (Raw | Processed | Both; Cycles; plot buttons). More choices: a dropdown.
* Implemented once: the global `.bk-btn-group` rule in `kabal.css` and `style.SEGMENTED_CSS`; do not restyle a group locally.

### Multi-select variant (chips; Phase 12b)

* For a choice of **several** items from a list that can be long (the Current chips `[All] [2 µA · C/150] …`): the same segment look —
  selected = **filled navy `#1f3a5f` with a ✓ and white bold text**, unselected = white with a grey outline and grey text, hover tint —
  and the **same height as a segmented group (31 px)**.
* Each chip is its own button with 4 px between chips, so the row **wraps by chip** (a joined group cannot wrap in a 300 px side panel).
  `All` is the first chip; choosing it clears the others, choosing any other chip clears `All`, clearing every chip selects `All`.
* A chip's tooltip carries the exact values behind its rounded label (measured current, exact C-rate).
* Implemented once: `ui/rate_controls.ChipGroup` with `CHIP_CSS` (the colours of `TOGGLE_BUTTON_GROUP_CSS`).
* The one exception to "do not restyle a group locally": a five-segment group in the 300 px side panel (Cycles: All | First | Last |
  One | Pick…) uses `expanded_panel.NARROW_SEGMENTS_CSS` (4 px padding, 0.8 rem) so no segment is cut; colours and height are unchanged.
* Profile and dQ/dV only (2026-11-23): under the Cycles segments, a two-segment group `Same for both | Separate` (default Same for both).
  Separate replaces the Cycles segments and the Direction card by two text fields side by side, **Charge** and **Discharge** (each one
  or more cycles and ranges, displayed numbers), with a one-line rule under them; the card summary reads "Charge 2 · Discharge 1".
  In Separate mode the Experiment view's top bar shows a light chip after the Cycles group, "Cycles: separate (C 2 · D 1)" (each pick
  cut to 12 characters with "…"), that opens the expanded dQ/dV with its Cycles card open (2026-11-23, round 1123c).
* In a control bar every group is `label + control` on one line: the label is 14 px / 600 with a 31 px line box (`rate_controls.group_label`),
  so the labels of all groups (Cycles, Direction, Units, Current, Colour by) sit on one baseline.

## Buttons

| Size | Height | Use |
|---|---|---|
| S | 28 px | in toolbars and table rows |
| M | 32 px | the default; the dashboard button |
| L | 40 px | the one main action of a dialog |

* Text buttons carry a verb ("Export CSV", "Apply"). A button border is `#8a8f98` (3.25 : 1 on white), not the pale hairline (1.61 : 1).
* Primary = filled accent, at most one per dialog or card. Destructive = red text, confirmed in a second step.

## Tabs

* **Bold** labels (600), the active tab **700 with a 3 px accent underline**, inactive tabs grey (6.5 : 1) with no underline.
* A 1 px hairline runs under the whole bar and separates it from the content; the underline overlaps it by 1 px.
* The tab bar comes before any toolbar: tabs choose *what* is shown, the toolbar below chooses *how* (`xrd_widgets.TabBar`, `style.TAB_BAR_CSS`).

## Labels and toolbars

* A group of controls has **one small muted label to its left** (14 px, regular, muted `#5b5e64`, the size of the control text): `View [2θ ▾] [log y] [grid] │ Window [◀] 10 [▶] [Full]`.
  The controls inside a group carry no label of their own (their names stay on the widget for assistive tools, hidden by `HIDE_FIELD_LABEL_CSS`).
* **More space between groups than inside them:** controls inside a group are 8 px apart (the label included); groups are separated by a 1 px
  divider with 8 px either side (16 px of space). The toolbar is **one row** that wraps by group only when the window is too narrow
  (checked at 1280 and 1903 px wide).
* A toolbar holds the controls that change *how* the plot is drawn. A choice of *which* data version is shown, and the active settings,
  go in the muted status line under it; export goes in the card header.
* Longer explanations and ranges go in a tooltip (the Window label shows the full data range), not as text beside the buttons.
* A line that only informs ("Active: SNIP 60 it. · Kα2 off") is small (12 px) and muted, with no box.
* Checkboxes put the label on the right of the box.

## Icons

* Never smaller than **16 px**. The ☆ / ★ glyph of the dashboard button is drawn at 18 px.
* An icon never stands alone when it starts an action that is not obvious: it is followed by its text ("☆ Add to dashboard").
  Exception: a universally known glyph in a card header may be icon-only when its tooltip names the action: ⬇ = "Export CSV"
  (32 px button, glyph 18 px). Where Panel does not render a widget's `description` (`FileDownload`), the tooltip is `style.css_tooltip`.

## Colour

* **Gold is reserved for "in dashboard" and nothing else.** `#a67c00` (3.82 : 1 on white, 3.59 : 1 on the `#fff8e1` fill; both above the 3 : 1 of WCAG 1.4.11 for graphics) is used only on the border and the ★ of the dashboard button.
* **Amber** (`#fef3c7` fill, `#7c4a03` text) means "read from a file name, not confirmed yet" (or a state that is still unknown). Confirming removes it.
* Red is for errors and missing required data. Accent blue is for the active / primary state.

## The dashboard button (one component everywhere)

* `style.STAR_LABEL_ADD` = **"☆ Add to dashboard"** (M size, text + icon); once a panel with the same recipe is in a dashboard it becomes
  **"★ In dashboard"** with a gold icon and border on a pale gold fill (`ui/add_to_dashboard.StarButton`). The tooltip lists the dashboards.
* It sits at the top right of the card or panel title. Per-plot stars and "Add" icons of other designs are not used.

## The XRD Experiment card (workspace)

```
┌ Title (scan name) XRD-0002                                            [⬇] [☆ Add to dashboard]
│ chips: ex-situ · B21 · V2S3Li2S_1-1M · Cu Kα1 1.540598 Å · 2026-10-13 · −0.13 V · [Discharged ▾] · [C1 ▾]
├ Tabs (prominent): Pattern | Processing | Peaks | Phases
├ Toolbar, ONE row, grouped with dividers (8 px inside a group, 16 px between groups):
│  View [2θ ▾] [log y] [grid] │ Window [◀] [10] [▶] [Full] │ Data [Raw|Processed|Both] [Mark peaks]
│ muted status line (12 px): Version: [Active processing ▾] · no baseline · Kα2 off · smoothing 11/3
└ Plot
```

* The **Data** group (Raw | Processed | Both, Mark peaks) belongs to the Pattern tab and is hidden on the others (Peaks and Phases have their own Data selector).
* **Version** (the active processing or a saved processed pattern) is a small 24 px dropdown at the start of the status line; the text after
  it is the recipe of the version shown. The "updating…" badge sits at the end of that line.
* **⬇ Export CSV** is an icon button in the header, just left of the ☆, on the same centre line.
* Chips are amber while their value comes from the file name and is unconfirmed; an unknown state is amber too. The minus sign is a real minus (−0.13 V).
* No card heading or separate title repeats the tab name.

## The XPS card (review of 2026-11-16)

```
┌ X-ray photoelectron spectroscopy (XPS)                                              [✎ Edit info]
│ chips: Surface-only · B21 · V2S3 · Charged · 2.10 V · 2026-11-10 · XPS-0004 · 2 files     (read-only; amber = from the name)
│ region pills: (Survey) (C 1s) (Li 1s) (P 2p) (S 2p) (Cl 2p) (O 1s)                         (single choice, active = navy fill)
│ stepper, help sentence, status line, Sample / This region box             (see "The guided XPS workflow" below)
│ plot
└ muted status line
```

* **Read-only chips** are 20 px pills, pale navy `#edf1f6` with accent text; amber (`#fef3c7` / `#7c4a03`) while a value comes from the
  name and is unconfirmed. Editing happens in the **Edit info** drawer, never in the chips.
* **Region pills** are 28 px, radius 14, grey outline; the active pill is filled accent with white text. They wrap by pill.
* **The step indicator** is the variant-C stepper of "The guided XPS workflow" below (it replaced the text tabs with arrows,
  2026-11-17). A step that is not built yet says when it comes (all four built since 14d).
* **A popover** is a small floating card (white, 1 px `#e3e1dc`, radius 8, shadow) under the control that opens it, out of the page
  flow (nothing under it moves). It ends with "Done" (outline). Panel layouts cap their height at 100 % of the parent: a popover sets
  `max-height: none`.
* A number the user may leave empty is a **text box with a placeholder** (never a number box, which shows `NaN` for no value).
  When the empty value is computed (the automatic background range), the placeholder shows it: "auto · 155.00".
* **A guided step for a non-expert** (③ Fit, Phase 14c): one primary action that does the usual thing ("Detect peaks"), the other
  actions as outline buttons beside it, and **one help sentence per control** (muted 12 px, "Control: what it does"). The rarer
  choices live in a details block for the selected row, never in the main table. Warnings are amber lines under the quality line.
* **Editable tables**: double-click to edit; the read-only columns explain themselves in a header tooltip. A project-wide table
  (the doublet table, the chemical-state names, the sensitivity factors) opens in a popover with Save / (Factory values) / Close.
  When columns crowd the card at 1280 px, the header gets short ("State", "% Lor.") and the tooltip carries the full meaning.
* **Alternatives the app tried** (Detect peaks' models) are a radio list under the result, one line each with the criterion
  ("2 doublets · BIC 1408.4 · ΔBIC −505.5 · kept by the rule"); picking one uses it. The app's pick is selected, never hidden.
* **Results that need user input** (④ Quantify) are read-only tables with an amber line saying what is missing ("No atomic %: no
  sensitivity factor for C 1s."); a value is never filled in by the app.

## The guided XPS workflow (review of 2026-11-16, D; stepper = variant C, 2026-11-17)

```
(✓) Calibrate ───── (✓) Background ───── (3) Fit ───────── (4) Quantify
    shift +0.75 eV      Shirley              detect peaks       opens after Fit
one muted sentence for the step                                       [ⓘ How this step works]
✓ friendly status (green when done, amber when something is missing)
┌ SAMPLE       (Calibration: C 1s → 284.8 eV ✎)  moves all 8 regions by +0.75 eV
└ THIS REGION  S 2p from file 149 · PE 27 eV  [Calibrated | As measured]
[  Large primary action  ]  secondary outline actions
plot (step ③ / ④: residual strip with the ±2σ noise band, and one help line under it)
```

* **Stepper** (`ui/xps_stepper.Stepper`): four 28 px circles (2 px ring), each followed by its title (14 px / 700) and a one-line summary
  (12 px), joined by 2 px lines that fill the width. Done = filled accent circle with ✓, accent title, green summary, the line after it
  accent. The step shown = accent ring with a 4 px pale halo (`#e3e9f1`). Open, not done = grey ring, dark title. Locked = pale ring and
  text, `aria-disabled`, summary "opens after <step>" (words: a circled digit at 12 px reads like ⓘ). A summary that reports a problem is
  amber. The full status line is the item's tooltip. No separate progress bar: the circles are the progress. Below 600 px of width the
  summaries hide; below 420 px only the shown step keeps its title.
* **Sample / This region box**: one 1 px hairline box (radius 8, padding 8 × 12, a barely warm `#fcfcfb` fill), two 32 px rows.
  The row labels are 12 px / 600 uppercase muted in one 104 px column, so the controls of both rows start at one x. *Sample* holds what
  applies to every region (the calibration chip, 32 px, and what its one shift does); *This region* names the copy shown (a selector
  when the line is in several files, with "in 2 files" after it) and the Calibrated / As measured segmented control. It sits at the
  same place in all four steps; the step's own actions come after it.
* The large primary button is the accent navy (`#1f3a5f`, hover `#2a4a75`), never the framework blue. Segmented controls of the card
  use `style.SEGMENTED_CSS` (the global rule does not reach into the card's shadow roots).
* Spacing on the 8 px grid: 16 px between the region pills, the stepper, the box, the step's actions and the plot; 12 px above the
  help sentence, 8 px above the status line.

* **Steps open in order**: a step opens when every step before it is done for the region shown; clicking a locked step keeps the
  current one and says what is missing ("④ Quantify opens once ③ Fit is done."). ① is done by calibrating or by "Continue as
  measured".
* **One large primary button per step** (size L, 40 px, 15 px / 700, radius 8): Calibrate… (then "Next: ② Background →"),
  "Next: ③ Fit →", Detect peaks, Sensitivity factors…. Every other action is an outline (or light) button beside or under it.
* **Help**: one short sentence per step is always shown; the longer explanations of every control (`kabal-help` panes) appear
  only with the ⓘ toggle ("ⓘ How this step works" / "ⓘ Hide explanations").
* **Advanced choices are collapsed**: the fit constraints (keep fixed, centre follows, FWHM equals, area follows) live in a
  collapsed card "Advanced: keep values fixed, link components".
* **Status lines speak plainly**: "✓ Calibrated with C 1s = 284.8 eV: a shift of +0.75 eV moves every region of this sample
  (8 regions in 1 file).", "✓ Fitted 3 doublets · χ²/dof 1.33.", "Weak region (R² 0.36): try Weak signal or Place peak." No emoji;
  ✓ and ⚠ are text glyphs.
* **Survey labels** are small accent triangles with the label above ("S 2p", "S 2s?", "?"); the hover carries the candidates and
  a muted note under the plot names the source table and links the NIST database.

## Empty states (round 2)

* An empty state is **one centered column**: icon, title, text and (if any) button, centered horizontally and **vertically in the area** it replaces (`ui/empty_state.py`).
* Icons are **monochrome line icons in the Lucide style** (24 px grid, 2 px round strokes, no fill), drawn at **32 px** in the muted text colour `#5b5e64`. **No emoji.**
* A missing input never blocks a plot. Example: without active mass the voltage profile and dQ/dV are drawn in absolute capacity (mAh, mAh/V) and a small muted hint
  line with a link-style button sits under the plot: "Add active mass to show mAh/g · Add mass". A true empty state is kept only when there is nothing to draw.

## Analysis cards (round 2)

* All analysis cards of the Experiment view (voltage profile, dQ/dV, capacity, retention, EIS, XRD) have **the same height** (`style.CARD_HEIGHT_PX`, 470 px).
  Header = title, reference toggle (scale chip), "☆ Add to dashboard", "⤢ Analyze", always ONE line: the cards are size containers
  (`container-name: kabal-card`) and below 600 px of card width the star and Analyze show their icon only (☆ / ★ stays gold when added, ⤢), the words stay in
  the button and its tooltip; a long title ends with an ellipsis;
  the plot area takes the rest (`flex: 1`); a footer holds the muted "Active: ..." line (for example "Active: ΔV 10 mV · SG 10/3 · peaks off").
* Card-specific controls (dQ/dV ΔV / Window / Order / Peaks, EIS selections) live in the expanded view only ("⤢ Analyze").
* The state and cycle of an XRD scan are two chips at the end of its metadata line in the workspace ("· Pristine · C1"), amber while
  unknown or unconfirmed; clicking a chip opens a small menu (states; C1–C10 and "Other…"), and picking a value stores and confirms it.
  This is the only per-scan place where they are edited (`xrd_widgets.ScanStateChips`); there is no separate state-and-cycle panel.

## Toolbar controls (round 2)

* One control height, **32 px** (size M), for dropdowns, inputs, buttons and the segmented control. Checkbox boxes and their text are centered on the same line.
* Every group is `align-items: center`; the group label (View, Window, Data) is as large as the control text (14 px) and centered on the control line; separators are as tall as the controls.

## Editor drawers (round 5)

* An editor that opens on demand (Edit Experiment Info, the Library's bulk "Assign batch…", "Set state…", ...) is an **overlay drawer**
  (`ui/drawer.Drawer`): fixed on the right, over the content, **420 px** wide (at most **90 vw**), the full window height, its own vertical
  scroll, a shadow on its left edge.
* **Modal** when it edits one item and nothing else should change meanwhile (Edit Experiment Info): a dimmed backdrop over the rest of
  the page; a click on it closes the drawer. **Non-modal** when it acts on a selection (the Library bulk actions, round 6): no backdrop,
  the Library stays usable, the selection can change while it is open and the header's muted subtitle **"Applies to N selected"** follows it live.
* It never pushes the content: opening and closing it changes the size of no plot (it is a root of its own outside the main row;
  checked by bounding boxes in `tests/test_visual_drawer.py`).
* Header: the title (16 px, 700, accent), an optional 12 px muted subtitle, and a ✕ (tooltip "Close (Esc)"). It closes with ✕, Esc or (modal only)
  a click on the backdrop. One drawer at a time.
* Fixed side columns that only collapse vertically (the Compare controls card, the XRD workspace's Scan properties) stay where they are: they do not change a plot's width.

## Edit forms (round 5)

* **Group names are section headings**, not field labels: 15 px, 700, accent, a 1 px hairline under them, 16 px above (`metadata_editor.FORM_HEADING_CSS`).
* Every field sits in its own box (1 px `#e3e1dc`, radius 6, amber fill and border while its value comes from the file name). Its **help text is
  inside that box, directly under the input**: 12 px, muted `#5b5e64` (amber help `#7c4a03`), no space above, so it never reads as the label of the next field.
* A field's **✓ Confirm** is a small outline button (S, 28 px, white with the `#8a8f98` border, amber text), level with the input box.
* When more than one field waits for a confirmation, **one "✓ Confirm all suggestions (N)"** sits at the top of the form: the form's **single filled (primary) action** (amber fill, as it confirms the amber state; every per-field
  ✓ Confirm stays outlined); it confirms
  every amber field as shown and redraws once.
* The page-level CSS does not reach inside Panel's shadow roots: form styles are attached per component (`metadata_editor.polish_form`).

## Library header and selection (review of 2026-11-14)

* The header is one 32 px line: `LIBRARY` (13 px, 600, uppercase, muted) on the left, then **icon buttons of one size** on the right:
  Select (Lucide "square-check") and collapse (chevron). 32 × 32, 18 px icons, no frame at rest, a hairline and a tint on hover,
  an accent ring on keyboard focus, a tooltip each. No permanent red button.
* Search, Group by and Technique are 32 px boxes with the same border (`#c9ccd1`) and radius (6 px); the labels are 12 px muted, above the box.
  Group by and Technique share the Library width (never wider than it). Filters is a box of the same height, border and radius.
* A row's trash icon appears only on row hover or keyboard focus (it stays in the tab order).
* **Selection mode** (Select): selection ticks replace the Compare ticks and a floating bar slides up at the bottom of the Library:
  "N selected · Delete · Cancel". **Red only on Delete** (red text and outline; grey while nothing is selected). Esc or Cancel leaves it;
  a delete ends it. The Compare ticks come back unchanged.
* The typed-"yes" confirmation is a small centered card (at most 520 px): a trash icon in a pale red circle, the title (18 px, 700),
  the list, the red "cannot be undone" box, the 32 px "yes" box, then Cancel (outline) and the filled red Delete (40 px, size L), right-aligned.

## Series editor (Compare, review of 2026-11-14)

* "Series…" is an outline text button (M, 32 px) under Colour by in Plot Options; a small ✎ icon button (22 px, outline, accent glyph)
  next to the legend title of a Compare cycling plot (just outside its top-left corner when the legend has no title) opens the same editor. The
  legend keeps Plotly's standard behaviour: a click toggles a series, a double click isolates it.
* A non-modal drawer (420 px) whose body is the **series table** below; one row per series (experiment × current), never per cycle.
* "Shade cycles" (one setting for the whole plot, on by default, shown when a series has more than one cycle): the cycles of a series are
  drawn light → dark in the series' base colour; off, every cycle is drawn in the base colour. Stored in the PlotSpec.

## Series table (review of 2026-11-15)

One component (`ui/series_table.SeriesTable`) for the Style panel's curve list and the "Series…" editor; a compact single column:

```
Colour, line and marker of each series.                 ← one 12 px muted help line
▾ ■ B22 · XCL08                                          ← header: caret (16 px glyph), 20 px base swatch, name (14 px, 700, accent; ellipsis + full name in the tooltip)
    1 mA                     ■ [As built ▾] [As built ▾] ← row: label (13 px, ellipsis + tooltip), 20 px swatch, Line, Marker (68 px, 28 px high)
▾ ■ PROJA-3_100Dips10G_PelletSE_LI-2p00 …
    2 µA · C/150             ■ [As built ▾] [As built ▾]
    …
☑ Shade cycles
[Reset this plot]                                        ← outline, M (32 px): colours, lines, markers and gradient of this plot
```

* Rows are 32 px high with 8 px between the columns; the swatch, Line and Marker of every row sit in the same fixed columns. Rows are
  indented under their header by the caret width + 8 px. A header's swatch (the colour the experiment's currents are shades of) follows the
  caret so the name keeps the rest of the width. A plot without experiments (Experiment view) has rows only.
* The swatch of a series is its **base colour**, never the shade of its first cycle; the currents of one experiment go light → dark.
* Labels are plain text: no markup (`<br>`) is ever shown (`app_style.plain_text`); a legend name the plot wrapped or cut is listed in full.
* No "?" or ↺ per row. The builder's legend entry of an experiment is its header swatch, never a separate bar above the groups.

## Blocking overlay while a view draws (review of 2026-11-14)

* Switching Experiment / Compare / Dashboard shows the busy overlay at once ("Switching to Compare…") and it stays, blocking clicks,
  until the new view has drawn every plot ("Drawing plots…" once the server is done). Heavy re-renders that show the overlay keep it the same way.

## Step ③ Fit (round 1122g redesign)

```
[ Fit ] [Detect peaks] ☐ Weak signal [Seed from chemical states] [+ Add] [Place peak]      Doublet table…  Chemical states…  Constraints ▸  ⋯
CHEMICAL STATES TO SEED   O 1s (Lattice O ✕) (OH ✕)  V 2p (V5+ ✕)                                                  Choose ▾
± WINDOW (EV) [0.3]
LINES IN THIS REGION  (O 1s) (V 2p ✕)  [+ Add line ▾]  automatic
components table (columns sortable: each row carries its component id, 2026-11-23) … 🗑 per row
┌ details card: name · line · details                                                                             🗑
│ CHEMICAL STATE [▾] (suggestion)          LINE SHAPE [GL | Pseudo-Voigt | LA]  ☑ fix % Lorentzian
│ CENTRE [free | locked | linked] (+ follows, offset)   FWHM Min · Max · ☐ locked · Equals
│ AREA Follows · × ratio · ☐ fixed                     DOUBLET ☐ Doublet · splitting info
└
▸ Fit quality ● good  R² 0.9995 · χ²/dof 1.28 · Abbe 0.82        (statistics, models tried, FWHM limits inside; amber warnings under it)
┌ Templates (?)  [Template ▾] [Preview] [Apply]  Contents ▸                                    Save as template…
plot
                                                                                         [ Next: ④ Quantify → ]
```

* **One primary action**: Fit (size L, accent). Detect peaks, Seed, + Add and Place peak are outline buttons (M); the project tables and
  Constraints ▸ are quiet text buttons; destructive "Remove all components" sits in the ⋯ menu behind a red confirm.
* The toolbar is two groups (actions left, settings right); when the card is narrow the settings group wraps as a whole.
* Removing one component (row trash icon or the details header's) shows a dark floating note "Removed “OH”. [Undo]" for 5 s at the
  bottom of the window; Undo puts the whole fit record back (a current fit stays current).
* Chips: 28 px pills (pale navy, accent text) with ✕; a line name heading a group of chips keeps its case ("O 1s").
* "Next" of steps ② and ③ sits at the bottom right of the card, under the plot (size L, primary).
* Help text never runs wider than 72 characters; longer explanations go behind ⓘ or a ? tooltip.
* Traffic light of Fit quality: poor = R² < 0.90 or the fit failed; check residual = Abbe < 0.5, χ²/dof > 2 (weighted fit) or any
  warning; good otherwise. The rule is the header's tooltip.

## Chemical-state colours (round 1122g)

One colour per chemical-state name for the whole project: the same in every sample's fit (step ③) and in Compare's Chemical states
chart. Default = the state's place in the project's chemical-state library, in this palette of 10 (`core/xps/state_colors.STATE_PALETTE`):

| # | colour | | # | colour |
|---|---|---|---|---|
| 1 | `#0072B2` blue | | 6 | `#CC79A7` reddish purple |
| 2 | `#D55E00` vermillion | | 7 | `#3B4A6B` dark grey-blue |
| 3 | `#009E73` bluish green | | 8 | `#8C564B` brown |
| 4 | `#E69F00` orange | | 9 | `#7A7A00` olive |
| 5 | `#56B4E9` sky blue | | 10 | `#A50F15` dark red |

Okabe–Ito without yellow (too pale on white) and black (the envelope and the data are dark), plus four darker hues. Edited in the plot's
"✎ Edit legend" mode (a swatch per state under the step) or in the Style panel's curve colours; "Default colours" goes back to the palette.

## XRD identification layout (round 1128, Experiment workspace and Compare)

```
┌ plot card ───────────────────────────────────────────────────────────────────────────────────┐
│ View [2θ ▾] [log y] [grid] │ Window [◀] 10 [▶] [Full]          ← the toolbar, attached to the plot │
│ plot                                                                                         │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
┌ Phases (?)  ☑ Identify peaks                                                  [+ Add phase] ┐
│ Scan [x0 ▾] (?)                                              (Compare, several scans only)  │
│ ● LPSCl            (Present)   4 of 5 main peaks · shift +0.01 %                       (eye) │
│ ▲ Li2S             (Possible)  1 of 5 main peaks                                       (eye) │
└─────────────────────────────────────────────────────────────────────────────────────────────┘
┌ Peaks: 42 found · 38 explained · 4 unexplained                       Show table ▸   [⬇]  ┐
│ (All 42) (Unexplained 4) (Overlap 2)                                                       │
│    2θ obs ▲  Phase          hkl    2θ ref      Δ   Status                                   │
│ ▸   28.400   ● LPSCl        2 2 0  28.442  −0.042  (assigned)   ← ▸ opens the alternatives   │
└─────────────────────────────────────────────────────────────────────────────────────────────┘
┌ Settings ⚙ ▸ ────────────────────────────────────────────────────────────────────────────────┐
```

* **Nothing between the toolbar and the plot.** In the workspace the muted status line ("Version: …") moved above the toolbar.
* **Phases card**: one 32 px row per ticked phase — symbol in its stable colour (16 px), name (14 px / 600), a status pill in plain
  words (20 px, 12 px / 600: Present = `#e6f2ea` / `#1e6b3a`, Possible = amber, Not found = grey), the evidence and its own shift
  (12 px muted), and the eye toggle (Lucide eye / eye-off, 20 px in a 32 px target; ticked = markers and sticks drawn). Rows follow the
  rank (present first). The numeric score is only in the row's hover. The "?" carries the assignment rule (`docs/xrd_assignment_rule.md`).
* **Peaks line**: 14 px; "Show table ▸" is a quiet accent text button; ⬇ exports the CSV (icon button, tooltip "Export CSV").
* **Peaks table**: one row per observed peak (and per weak peak), 32 px rows, body 14 px, header 12 px / 600 muted; numbers right-aligned,
  tabular, 3 decimals, real minus signs, never italic. Δ is shift-corrected and coloured by its size against the tolerance: up to a third
  = text colour, up to two thirds = amber `#7c4a03`, beyond = red `#b42318` (600). Status chips (20 px, 12 px / 600): assigned = pale navy,
  overlap = amber, unexplained = grey, weak = white with a grey outline. Sorting (click a header; again = reverse) and the filter chips
  (28 px, the active one filled navy) are pure CSS (radio inputs and `:has()`), no server round trip. A possible-only phase is muted with
  a "?" ("Li2S?"). Rows with alternatives have a ▸ and open to list them.
* **Settings ⚙** (closed by default): groups Detection · Matching · Presence · Weak peaks and marks, then the host's own (workspace:
  Pattern used · Reference sticks · Candidate ranking). Labels short (12 px muted above 14 px fields, 200 px wide, wrapping);
  explanations in "?" tooltips (`description`, or a 16 px "?" next to checkboxes, which have no `description` in Panel 1.9.4).
* **+ Add phase** opens the reference library (Compare: the side panel's Reference phases section; workspace: the section after Settings)
  and scrolls it into view.
* Cards under the plot share the plot card's frame (white, 1 px `#e3e1dc`, radius 12, 8 × 16 px padding), 8 px apart. No horizontal
  scroll at 1280 px (checked in `tests/test_visual_xrd_layout_1128.py`).
