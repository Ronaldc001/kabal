# Phase 8d — Publication figures: design (no code)

Status: **F0 and F1 built 2026-11-09 (section 15), F2 and F3 built 2026-11-10 (section 16), the review of 2026-11-10 built 2026-11-11
(section 17: no Figures view, the template editor is an overlay of the Style panel); F4 and F5 not started.** Engine (Plotly + kaleido) and built-in presets decided 2026-11-07, the 13 open questions answered 2026-11-09 (section 14). Phase 8d takes **schema v16** (Phase 12 took v14 and v15).
It replaces the "Figure Studio" sketch of PRD 11.6 (see section 13 for what changes in the PRD once this is accepted).

Sources read for this document: `PRD.md` (11.2, 11.5, 11.6, 12, the phase table), `DESIGN_BACKLOG.md`,
`docs/phase_10_dashboard_design.md` (sections 1, 3.1, 5.1, 5.3, 7), `design/mockup_3_create_figure.html`, `src/kabal/ui/plot_style.py`,
`src/kabal/storage/schema.py` (dashboard tables), `src/kabal/core/plotspec.py` (kinds), `pyproject.toml`, and a search of `src/kabal/ui/`
for figure builders and export code. Statements about third-party tools that I did **not** verify in this session are marked
**(to verify in the spike, step F0)**. No timing or size number appears below: where one matters it is "to be measured".

---

## 1. Facts that shape the design (read in this session)

1. **Every plot of the app is a Plotly `go.Figure`** (`go.Figure` appears in `compare_view`, `cycling_render`, `eis_render`,
   `eis_analysis_plots`, `drt_evolution*`, `panel_render`, `xrd_plots`, `xrd_render`, `plot_style`, `figure_cache`). Bokeh is used only
   inside Panel itself. A second rendering engine would therefore mean re-writing every builder.
2. **A plot is already a recipe**: the PlotSpec (`core/plotspec.py`, spec version 3, kinds: `profile dqdv capacity_ce retention`,
   `nyquist bode kk drt_*`, the XRD kinds, `rate_summary`) + `render_spec(spec, catalog)` in `ui/panel_render.py`. Dashboard panels
   (`dashboard_panels.spec_json`) are PlotSpecs. `spec.style_id` is **reserved and unused** (Phase 10, section 3.1).
3. **Look is hard-coded** in `ui/plot_style.py` (module constants: Okabe-Ito list, `PLOT_FONT_FAMILY = "Arial, Helvetica, sans-serif"`,
   `AXIS_LABEL_FONT_SIZE = "12pt"`, tick 10 pt, legend 9 pt, title 12 pt). Builders accept `is_export`, `physical_width_cm`,
   `aspect_ratio`; with `is_export` they use `go.Scatter` instead of `go.Scattergl` (so exports are SVG vectors, not WebGL canvases).
4. **Export today is browser-side**: `Plotly.downloadImage` in `compare_view.py` and `properties_sidebar.py`: SVG, and PNG with
   `scale: 6.25` (= 600 / 96 dpi). No server-side image export exists. Neither `kaleido` nor `matplotlib` is installed
   (`uv pip list` shows plotly 7.1.0, pillow 12.3.0, panel 1.9.4, bokeh 3.9.2, numpy 2.5.3; Pillow is not a declared dependency of Kabal; which package brings it was not checked).
5. Playwright and its Chromium exist on the development machine but are **dev-only** dependencies (`pyproject.toml`, dependency group `dev`).
6. Kabal runs **locally on Windows** (the browser is on the same machine as the Python process). That matters for fonts, the clipboard
   and file dialogs: the server can read the Windows font list and can write the Windows clipboard.
7. Dashboards store `columns`, and per panel `position`, `w`, `h` (cells), `title`, `kind`, `spec_json`. Free placement is not available (Phase 10, Q2).
8. PRD 11.6.3 says "No journal-specific claims anywhere in the UI or codebase". **Decision 2026-11-07: no journal names.** The built-in
   presets are generic (section 4.4) and users create their own; the mockup's "approximate each publisher's author guidelines" text is not used.

---

## 2. Summary of the proposal

* A new top-level view **Figures** `[Experiment | Compare | Dashboard | Figures]` with two areas, **Styles** and **Composer**.
* One **Style template** (JSON, section 4) describes everything that is "look": palette, fonts, sizes, line widths, markers, frame,
  ticks, grid, legend, panel labels, default export size. The same template drives (a) the live plots of the app when it is the
  default, (b) the preview, (c) the export.
* A **Figure** (section 5) = a layout of panels; each panel is a **copy of a PlotSpec recipe** (taken from a ☆ dashboard panel) + an
  optional per-figure style override. Plots are rendered one by one at their exact physical size and assembled; letters (a), (b) are added by the composer.
* **Engine (section 8): Plotly as the only figure description; export through `kaleido`** (headless Chrome / Edge). **Approved 2026-11-07**
  as a new pinned dependency; the existing browser-side export stays as the fallback. A matplotlib path is rejected.
  The F0 spike verifies kaleido on the Windows PC (Chrome / Edge requirement, offline behaviour) and measures export time and file size before any feature is built.
* Export (section 7): SVG with text as text, PDF (vector), PNG/TIFF at 600 dpi, Copy to clipboard, source-data CSV per panel, and the recipe embedded in every file.
* Schema v16 (section 10): `figure_templates`, `figures`; the project default template id in `app_meta`. Templates live only in the project (decision 2026-11-09); `.json` export / import moves them between projects.

---

## 3. The Figures view

> **Superseded (review 2026-11-10, see section 17):** there is no `Figures` top-level view. The Styles area below is the template editor
> overlay opened from the Style panel ("Edit templates…"); the Composer will open from the Dashboard ("Compose figure"). The sketches of
> sections 3, 9.1 and 9.2 are kept for their content.

```
┌───────────────────────────────────────────────────────────────────────────────────────────────┐
│ Kabal · project.batdb         [ Experiment | Compare | Dashboard | ▣ Figures ]                 │
├───────────────────────────────────────────────────────────────────────────────────────────────┤
│ [ Styles ]  [ Composer ]                                                                      │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```

Library sidebar collapsed and Properties panel hidden, as in Dashboard mode. The last area used is remembered for the session.

---

## 4. Area 1 — Style templates

### 4.1 What a template contains

A template is one JSON document (versioned, `template_version`), validated on load (unknown keys ignored with a warning, bad values
replaced by the built-in default and reported, never silent: rule 9).

```jsonc
{
  "template_version": 1,
  "id": "tpl-3f9a…",                 // stable id; the name is free text
  "name": "Origin-like",
  "origin": "builtin" | "project" | "user" | "imported",
  "based_on": "builtin:origin-like", // optional, for "reset to preset"
  "palette": {
    "categorical": ["#000000", "#FF0000", "#0000FF", …],  // used per experiment / series, in order
    "sequential": {"name": "viridis", "truncate": [0.0, 0.9], "reverse": false},   // per cycle / per scan index
    "charge_discharge": "same_colour_dashed_discharge"     // PRD 11.5: never red/green to tell them apart
  },
  "font": {"family": "Arial", "fallback": ["Helvetica", "sans-serif"], "style_symbols_italic": false},
  "sizes_pt": {"axis_title": 12, "tick": 10, "legend": 9, "panel_label": 12, "annotation": 9, "title": 12},
  "lines": {"width_pt": 1.5, "marker_size_pt": 6, "marker_edge_pt": 0.75, "dash_discharge": "dash"},
  "frame": {"mode": "box" | "left_bottom", "line_pt": 1.0, "mirror": true},
  "ticks": {"direction": "in" | "out", "major_len_pt": 4, "minor": true, "minor_len_pt": 2, "mirror_ticks": true, "line_pt": 1.0},
  "grid": {"show": false, "colour": "#d9d9d9", "line_pt": 0.5},
  "legend": {"position": "auto" | "inside_top_right" | "…" | "outside_right" | "below", "frame": false, "background": "none"},
  "figure": {"background": "#ffffff", "width_cm": 8.5, "aspect": "4:3", "margins_cm": "auto"},
  "export": {"dpi": 600, "formats": ["svg", "png"], "tiff_compression": "lzw"}
}
```

All lengths are in **points / cm** (print units). The renderer converts with 1 CSS px = 1/96 in, so pt → px is ×96/72. The PNG scale is
dpi / 96 (the 6.25 already used for 600 dpi). Sizes are **real sizes at the figure's physical width**: a 10 pt tick label stays 10 pt
whatever the figure width, which is what a journal or slide needs.

### 4.2 Palettes

| kind | content | notes |
|---|---|---|
| categorical, colour-blind-safe | Okabe-Ito (already the default, PRD 11.5) | built in |
| categorical, user-defined | **colour picker per swatch or a pasted hex list** (`#0072B2, #D55E00 …`, also `0072B2` and `rgb()`); order is drag-reorderable | validated, duplicates allowed but flagged |
| sequential | viridis (truncated), plus a small fixed set of perceptually uniform ramps shipped with the app, plus "from two colours" | Plotly has the colour scales; no new dependency |
| Origin classic | the 8 Origin colours already listed in PRD 11.6.1 | built in |

A **palette preview strip** shows the colours as lines and as markers, and a **colour-vision simulation** toggle (deuteranopia / protanopia /
tritanopia, a fixed 3×3 matrix) so you can check a user-defined palette. Charge / discharge is never red / green (PRD rule, kept).

### 4.3 Fonts

* The font list is **the fonts installed on this Windows machine** (read from the registry key of installed fonts and the fonts folder; no new
  dependency; to verify: how variable fonts and `.ttc` collections show up). A text box accepts a family name that is not listed.
* The template stores `family` + a `fallback` list. A font missing on another machine falls back and the preview shows a one-line warning
  ("Arial is not installed here; showing Helvetica").
* Fonts are **never embedded in an SVG** by Kabal (see 7.1); in PDF the engine embeds a subset (to verify).

### 4.4 Presets (built in, read-only; "Duplicate" makes an editable copy)

Decision 2026-11-07: **no journal names**; users create their own (Duplicate or New). Decision 2026-11-09 (Q14, Q8): **five built-ins**.

| preset | look | default size |
|---|---|---|
| `Kabal (screen)` | **today's look, exactly** (Okabe-Ito, Arial / Helvetica, 12 / 10 / 9 pt, full box, inward ticks; PRD 11.5). The app default | screen: no physical size (export 8.5 cm wide, 4:3 as today) |
| `Single column (8.5 cm)` | **print preset**: sizes tuned for 8.5 cm (values proposed in F1 and shown to you) | 8.5 cm wide, 4:3 |
| `Double column (17.5 cm)` | print preset for 17.5 cm | 17.5 cm wide, 4:3 |
| `Slide 16:9` | larger fonts and thicker lines for projection. Two sizes: **full slide** and **half slide** (the size is a template field; the preset ships both as the template's size list) | 16:9 |
| `Origin-like` | full box, inward ticks on all four sides, minor ticks, Arial, Origin colour order, 1.8 pt lines (the values of PRD 11.6.1) | 8.5 cm wide, 4:3 |

* Sizes are real sizes: a 10 pt label is 10 pt at any figure width (section 4.1).
* `Kabal (screen)` has the look of PRD 11.5 (the values of today's export constants) and is the app default and the fallback in the resolution order of 4.5. That it reproduces today's figures *exactly* is **not yet verified**: the golden-equality test of section 11 comes with step F2, when the default template starts restyling the app's plots.
* The preset names describe a size or a look, never a publisher; no UI text or code refers to a journal.

### 4.5 Scope, storage, sharing

**Decision 2026-11-09 (Q4): templates live only inside the project; there is no `%APPDATA%` folder and no user-wide scope.** To use a template in another project, export it as `.json` and import it there.

| scope | where | use |
|---|---|---|
| built-in | in the code | read-only presets (5) |
| project | table `figure_templates` in the `.batdb` (v16) | travels with the project (a collaborator opening the `.batdb` sees them) |

* **Create / duplicate / rename / delete.** Deleting a template used by a saved figure is refused with the list of figures (they keep a snapshot, see 5.4); deleting the project default resets the default to `Kabal (screen)`.
* **Export / Import `.json`** (one template or a pack of several: `{"kabal_figure_templates": 1, "templates": [...]}`), for sharing with your group. Import asks on id clashes (replace / keep both) and validates before storing.
* **Default template.** Resolution order for any plot: *figure override* > *project default* > *`Kabal (screen)`* (built in). "Set as project default" is a button on the template; the project default is a row in `app_meta` (`figure_default_template`).

### 4.6 The default template drives the live plots of the app

This is the central engineering change: `plot_style.py` stops using module constants and asks a `StyleTokens` object
(built from the active template, pt → px conversion done once). A single function `apply_template(fig, tokens, context)` sets fonts, frame, ticks, grid, legend and
palette-dependent colours on a figure that a builder returned. Rules:

* Builders keep producing the traces (data, hover, structure); **styling moves to the one function**. The existing look is reproduced exactly by the `Single column (8.5 cm)` template (a golden-equality test pins this: section 11).
* The figure cache key (`figure_cache.py`) gains the template's content hash, so changing the default re-renders and nothing stale is shown.
* On-screen plots are drawn at screen size, so a 10 pt font is shown as 10 pt-at-96-dpi; "Real size" preview (already in the EIS workspace) is the check for print size.
* Per-plot override: the ☆ panel and the composer carry `style_id` (the field already reserved in PlotSpec, no PlotSpec version bump needed).

### 4.7 Live preview on sample plots

The Styles area shows four sample plots at the **real export size** of the template (zoom 100 % = 96 dpi on screen, "Fit" available):

1. Voltage profile, 2. Nyquist (equal axes), 3. XRD pattern with reflection ticks, 4. Rate capability (the 12e summary).

Sample data are **small synthetic arrays shipped with the app** (deterministic, so the preview is also a golden test). A switch
"Use my data" fills the same four slots from a dashboard panel or an experiment of the open project when one exists. Every change in the editor re-renders the previews (debounced; the render is
`build → apply_template`, no analysis recomputed).

---

## 5. Area 2 — Figure composer

### 5.1 Model

A **Figure** has: `name`, `width_cm` and `height_cm` (or width + aspect), a **grid** (columns × rows, row heights, gutter in mm), the **panels**
(each: grid cell `(row, col, row_span, col_span)`, a **PlotSpec copy**, optional `title_override`, optional `style_id`, `label` override, `share_x_with` / `share_y_with`),
the **label style** and an **export spec**.

A panel is created by **picking ☆ dashboard panels** ("Add from dashboard…": a list of the project's dashboards with thumbnails) or by "Capture current plot" from any
card. The panel stores a **copy of the PlotSpec**, plus `source_panel_id` for "Refresh from dashboard". A copy (not a live link) means a
figure in a paper does not change silently when the dashboard is edited.

### 5.2 Layouts

* Presets: 1×1, 1×2, 2×1, 2×2, 1×3, 2×3, 3×2, plus **Custom**: set columns × rows, then drag a panel's corner to **span** cells (reuse of the `w × h` cell vocabulary of the dashboard, Phase 10, section 5.3).
* The grid is laid out in **physical units**: panel size = cell size − gutters; every plot is rendered at its panel's exact size in cm, so fonts are real size.
* Plots with a required aspect (Nyquist equal axes, 1:1 shapes) keep it inside their cell and are centred; the other panels of the row are not stretched to match.

### 5.3 Automatic panel labels

`(a)`, `(b)`, … in reading order (row by row), editable; style choices: `(a)` / `a` / `a)` / `A`, bold or regular, size from the template, position top-left outside / inside the
frame with offset. A label is a normal text object (SVG `<text>`), so it can be edited in PowerPoint.

### 5.4 Shared axes and one unified style

* **Shared axes where sensible**: the composer offers "Share x axis" between panels of one column / "Share y axis" in one row **only when both panels have the same axis quantity and unit**
  (for example two capacity-vs-voltage profiles). It then forces the same range (the union of both) and hides the inner tick labels and the repeated axis title. Different
  quantities are never linked; the option is off by default and suggested with a one-line explanation.
* **One style for all techniques**: the figure has one template; every panel is rendered with it (cycling, EIS, DRT, XRD, rate). Per-panel override exists but is marked in the UI.
* **Snapshot for regeneration**: saving a figure stores the **template snapshot** (full JSON) next to the template id, so the figure regenerates identically even if the template is later edited, deleted, or not on another machine. "Update to the current template" is an explicit action.

### 5.5 Colour consistency across panels (suggested, off by default)

"Same experiment = same colour in all panels": the composer maps experiments to palette positions once for the whole figure, so a legend is needed once. A shared legend can be placed in one panel or below the grid.

---

## 6. Typography: units, sub- and superscripts

* Axis titles, legends and annotations are stored in a **small markup** and typeset at render time by one function, `typeset(text, target)`:
  `mAh g^-1`, `Li_2S`, `-Im(Z)`, `Z'`, `Ω cm^2`, `V vs Li+/Li`.
* For Plotly it emits the **HTML-like tags Plotly renders natively** (`<sup>`, `<sub>`), which stay SVG `<text>`/`<tspan>` (not paths). It uses the real characters **U+2212 minus** (not a hyphen), **U+2032 prime**, **U+03A9 Ω**, **U+00B5 µ**, **U+2009 thin space** between value and unit.
* Unicode superscript / subscript characters (`⁻¹`, `₂`) are **not** used as the general mechanism, because a font may lack the glyphs (to verify for Arial and Helvetica). `<sup>` is robust.
* **No MathJax / LaTeX**: Plotly's MathJax output becomes paths in SVG, i.e. text that cannot be edited in PowerPoint. Exceptions would be an explicit user choice per label.
* A **units table** (capacity: `mAh g<sup>−1</sup>`, `mAh cm<sup>−2</sup>`; EIS: `Z′ / Ω`, `−Z″ / Ω`; rates: `C/10`; potential: `V vs Li<sup>+</sup>/Li`) is the single source of the strings in the builders, so the screen and the export always agree. Chemical formulas typed by the user (`Li2S`, `V2S3`) are converted by a conservative rule (digit after a letter in a formula-like token) with an "as typed" escape (`Li2S` can be kept literally).
* Italic symbols (`Z`, `E`, `I`, `Q`) are a template option, default off.

---

## 7. Export

| output | how | notes |
|---|---|---|
| **SVG** | one SVG for the whole figure; text stays `<text>` | see 7.1 |
| **PDF** | vector, one page of exactly the figure size | fonts embedded as subsets (to verify) |
| **PNG / TIFF** | default 600 dpi, white background, exact pixel size = cm / 2.54 × dpi (8.5 cm at 600 dpi = 2008 px wide, the PRD's own example) | TIFF: PNG → Pillow with the chosen compression; dpi tag written |
| **Copy to clipboard** | for pasting in PowerPoint | see 7.2 |
| **Source data CSV** | one CSV per panel (the plotted x/y per trace, with trace names, units in the header, the cycle/spectrum labels) and one for the whole figure (zip or a folder) | built from the **figure's traces**, i.e. exactly what is drawn, plus a `README.txt` naming the PlotSpec |
| **Recipe embedding** | PlotSpecs + template snapshot + Kabal version, as JSON | see 7.3 |

### 7.1 SVG for PowerPoint 365

* Text is exported as text (`<text>`), with the font family named but **not embedded**; on a machine without the font PowerPoint substitutes (so keep Arial/Helvetica for slides unless installed).
* In PowerPoint 365 an inserted SVG can be turned into editable shapes (*Graphics Format → Convert to Shape*, then ungroup). Text normally becomes text boxes **(to verify with the generated files; I have not opened any SVG in PowerPoint in this session)**.
* Known sources of trouble that the spike must test one by one, each with a small generated SVG that you open in PowerPoint: `<sup>/<sub>` rendered as `tspan` with baseline shifts, `clip-path`, nested `<svg>`, `font-family` lists with quotes, CSS `style` attributes versus presentation attributes, `shape-rendering`, opacity on groups, and `Scattergl` content (a WebGL trace becomes a raster inside an SVG; **exports already use `go.Scatter`**, section 1 fact 3, and the export path must refuse WebGL traces).
* A **PowerPoint-safe post-processor** (pure Python, on the SVG text) is the place for fixes found in the spike: flatten nested `<svg>`, inline styles into attributes, replace unsupported constructs. It is a function with golden tests, not a per-figure hack.
* The composite figure is built **by nesting each panel's SVG** in a `<g transform>` of the figure SVG (one coordinate system in px at 96 dpi), so the composite stays one file. Whether PowerPoint ungroups nested groups sensibly is part of the spike.

### 7.2 Copy to clipboard

* Option A (no server work): the browser copies a **PNG** (`navigator.clipboard.write` with `image/png`; allowed on `localhost`; to verify in the Kabal window). PowerPoint pastes PNG reliably; not vector.
* Option B (vector): the Python process (same machine) puts the SVG on the Windows clipboard in a format PowerPoint 365 accepts as a picture **(to verify; I do not know which format name/handling PowerPoint accepts)**, plus the PNG as a fallback format in the same clipboard operation.
* Recommendation: ship A first (always works), try B in the spike, and offer "Copy as picture (PNG)" / "Copy as vector (SVG)" as two buttons only if B is proven.

### 7.3 Embedding the recipe

* SVG: a `<metadata>` element with a `kabal:recipe` JSON (and the same text in a `data-kabal-recipe` attribute on the root).
* PNG: a `tEXt`/`iTXt` chunk `kabal-recipe` (Pillow can write it); TIFF: the `ImageDescription` tag; PDF: the document-info or an attached file **(to verify what the PDF writer allows)**.
* Every export also offers an optional sidecar `name.kabal.json` (same JSON) for tools that strip metadata (PowerPoint re-encodes images when saving, so the embedded copy may be lost there; the sidecar and the saved Figure in the project are the durable copies).
* **Regenerate**: Figures → "Open recipe…" (or drop a file) reads the embedded JSON, finds the experiments by id/name in the open project, and rebuilds the figure; missing experiments are listed (the PlotSpec already stores experiment name snapshots).
* The embedded data contains **no experimental data**, only ids, parameters and the template (rule 7 stays true for shared files).

---

## 8. Rendering engine

| criterion | A. Plotly figure → browser export (what exists) | B. Plotly figure → `kaleido` (headless Chromium) | C. matplotlib (second renderer) |
|---|---|---|---|
| Same look as the screen | yes, same renderer | yes, same renderer | **no**: every plot kind (every kind in `plotspec.KINDS`, section 1 fact 1) re-implemented; two code paths drift |
| New dependency | none | `kaleido` (+ a Chrome/Chromium it drives; **its current requirements and size to verify**, the Chromium on this PC is the Playwright dev one) | `matplotlib` (+ fontTools etc.) |
| Server-side / testable without a UI | no (needs an open browser page) | **yes** (golden SVGs and pixel tests possible in plain pytest) | yes |
| Multi-panel composite | awkward (each panel exported by a page action, assembled in the browser or server afterwards) | assemble SVGs in Python, then rasterise / print to PDF through the same Chromium | native subplots, but only for figures matplotlib draws |
| SVG text as text | yes, `<text>` | yes (same plotly.js SVG) | yes (`svg.fonttype = none`), but a different text model |
| Vector PDF | no (needs a print step) | yes through Chromium print-to-PDF (to verify fonts and page size) | **best**: mature PDF backend |
| 600 dpi PNG / TIFF | yes (canvas size limits for large figures: to verify) | yes by scale; TIFF through Pillow | yes |
| Fonts on Windows | the browser's installed fonts | the headless browser's installed fonts (the same system fonts; to verify) | matplotlib's own font manager (installed fonts, TrueType handling differences) |
| Speed | immediate, in the open page | starts a browser process (to be measured: first export versus later ones) | fast once imported (import cost to be measured) |
| Exact physical size (cm → px) | yes via width/height/scale | yes | **best** (inches natively) |
| Windows risk | none | Chrome discovery / download on first use (the app has no network access at runtime, PRD 12): **the spike must test a machine without internet** | none |

**Decision 2026-11-07: B approved — Plotly + `kaleido` for the composer and all file exports; `kaleido` is added as a dependency with a pinned version.
A is kept as a fallback for single plots when kaleido or its browser is unavailable.**
Added 2026-11-07: `kaleido==1.5.0` in `pyproject.toml` (uv also installed `choreographer 1.4.0`, `logistro 2.0.1`, `platformdirs 4.14.5`, `simplejson 4.2.0`;
plotly 7.1.0's own `kaleido` extra asks for `>=1.3.0`). Chrome (`C:\Program Files\Google\Chrome\Application\chrome.exe`) and Edge
(`C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`) exist on this PC; whether kaleido drives them was not run yet (F0). Reasons: one renderer, one style function, testable on the server.
Step **F0 is a measurement spike** (a pytest test with its own marker, never an inline browser script, rule 16): kaleido on this Windows PC with the
installed Chrome / Edge (which browser it finds, behaviour without internet), SVG / PDF / PNG output of the sample plots, text-as-text check,
**first and repeated export time and file size** per format, and the PowerPoint 365 test of the generated SVG (done by you; I give the files).
If kaleido cannot find or drive a browser offline on your PC, F0 reports it and stops; the fallback A plus a Python SVG assembler stays available.
C is rejected unless the spike shows that plotly.js cannot meet the PowerPoint requirement.

---

## 9. UI sketches

### 9.1 Styles area

```
┌─ Figures · Styles ────────────────────────────────────────────────────────────────────────────────────────┐
│ Templates                         │ Editor: Origin-like  (project) · default for all plots ✔     [Reset]│
│ ┌───────────────────────────────┐ │ ┌──────────────┬──────────────┬─────────────┬────────────────────┐ │
│ │ BUILT IN                      │ │ │ Palette      │ Fonts        │ Lines/frame │ Legend/Export      │ │
│ │  Single column (8.5 cm)       │ │ ├──────────────┴──────────────┴─────────────┴────────────────────┤ │
│ │  Double column (17.5 cm)      │ │ │ Categorical  ■■■■■■■■   [Okabe-Ito ▾]  [ + colour ] [ paste hex…]│ │
│ │  Slide 16:9                   │ │ │ Sequential   ░▒▓█ viridis  truncate [0.0]–[0.9]  [reverse]      │ │
│ │  ▶ Origin-like       ★ default│ │ │ Colour vision: [off ▾]                                          │ │
│ │                               │ │ │ Font [Arial        ▾] fallback [Helvetica, sans-serif]          │ │
│ │                               │ │ │ Sizes pt: axis [12] tick [10] legend [9] label [12]             │ │
│ │                               │ │ │ Line [1.5] marker [6]  Frame [box ▾] ticks [in ▾] minor [✔]    │ │
│ │ PROJECT                       │ │ │ Grid [ ]  Legend [auto ▾] [frame ☐]   Export [8.5 cm ▾][4:3 ▾] │ │
│ │  my-group-style               │ │ └─────────────────────────────────────────────────────────────────┘ │
│ │                               │ │ Preview (real size 100 %)                  [Fit] [Use my data ☐]     │
│ │                               │ │ ┌────────────┐ ┌────────────┐ ┌────────────┐ ┌────────────┐         │
│ └───────────────────────────────┘ │ │ profile    │ │ Nyquist    │ │ XRD        │ │ rate cap.  │         │
│ [New][Duplicate][Rename][Delete]  │ └────────────┘ └────────────┘ └────────────┘ └────────────┘         │
│ [Import .json][Export .json]      │                                                                      │
│ [Set as default ★]                │                                                                      │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 9.2 Composer area

```
┌─ Figures · Composer ──────────────────────────────────────────────────────────────────────────────────────┐
│ Figure: [ Fig 3 – rate series ▾ ] [+New][Duplicate][Rename][Delete]    Template: [Origin-like ▾]          │
│ Size: [Double column 17.5 cm ▾] [custom __ cm] Layout: [2×2 ▾]  Gutter [3 mm]  Labels: [(a) ▾ bold] [outside ▾]│
├──────────────────────────────┬────────────────────────────────────────────────────────────────────────────┤
│ Panels                       │ Canvas (real proportions)                                                  │
│ ① (a) Voltage profile  [⋯]  │ ┌────────────────────────────┬────────────────────────────┐                │
│ ② (b) Rate capability  [⋯]  │ │ (a)  profile               │ (b)  rate capability       │                │
│ ③ (c) Nyquist          [⋯]  │ │                            │                            │                │
│ ④ (d) XRD              [⋯]  │ ├────────────────────────────┼────────────────────────────┤                │
│ [ + From dashboard… ]        │ │ (c)  Nyquist               │ (d)  XRD                   │                │
│ [ + Capture current plot ]   │ └────────────────────────────┴────────────────────────────┘                │
│ Panel ①: share x with ② ☐    │ drag a panel to a cell · drag its corner to span cells                     │
│ style: (figure) ▾  title ☐   │                                                                            │
├──────────────────────────────┴────────────────────────────────────────────────────────────────────────────┤
│ Export: [SVG ✔][PDF ☐][PNG ✔ 600 dpi][TIFF ☐]  [Source data CSV ✔]  [Embed recipe ✔]                      │
│ [ Save figure ]  [ Export… ]  [ Copy to clipboard ]                           17.5 × 13.1 cm · 4134 × 3094 px │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```
The canvas shows the **actual render** (a debounced PNG preview from the same pipeline), not a mock-up, so what you see is what is exported.

---

## 10. Schema v16

```sql
CREATE TABLE IF NOT EXISTS figure_templates (
    template_id   VARCHAR PRIMARY KEY,
    name          VARCHAR NOT NULL,
    template_version INTEGER NOT NULL,
    template_json VARCHAR NOT NULL,        -- the full template (section 4.1)
    created_at    VARCHAR NOT NULL,
    updated_at    VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS figures (
    figure_id     VARCHAR PRIMARY KEY,
    name          VARCHAR NOT NULL,
    sort_order    INTEGER NOT NULL DEFAULT 0,
    template_id   VARCHAR,                 -- reference; may dangle on purpose (no foreign keys, like the rest of the schema)
    template_snapshot_json VARCHAR NOT NULL,
    layout_json   VARCHAR NOT NULL,        -- size, grid, labels, panels (each with its PlotSpec copy), export spec
    figure_version INTEGER NOT NULL,
    created_at    VARCHAR NOT NULL,
    updated_at    VARCHAR NOT NULL
);
```

* `app_meta`: key `figure_default_template` (project default template id).
* Panels are inside `layout_json`, not a table of their own: a figure is always read and written as a unit, and its panels are PlotSpec copies that already carry their own version; migrating them reuses `core/plotspec.py` migrations.
* Migration `migrate_v15_to_v16`: creates both tables, nothing else changes; backup before migrating and Compact-safety follow the Phase 10 pattern (the dashboard migration is the model; tables must be added to the compact list). Old projects open with no templates (built-ins only) and the `Single column (8.5 cm)` look, identical to today.
* PlotSpec: **no version bump** (`style_id` already exists). The PRD paragraph that says `figure_styles` is replaced by `figure_templates` / `figures`.
* There are no user-wide template files (decision 2026-11-09).

---

## 11. Test plan

| level | test |
|---|---|
| unit, `core` (no Panel/DuckDB) | template model: validation, defaults, unknown-key handling, JSON round-trip, hex-list parsing, palette resolution; unit conversions (pt → px, cm → px at 96 dpi, pixels at 600 dpi: **exact** integer sizes); `typeset()` table of inputs → outputs; resolution order (override > project > user > built-in) |
| unit, storage | `migrate_v15_to_v16` (empty project, project with dashboards, backup created); `figure_templates` / `figures` CRUD; delete refusal when a figure uses a template; Compact keeps both tables |
| golden equality | **`Kabal (screen)` template reproduces today's figures**: the 4 cycling kinds, Nyquist, XRD, rate summary compared (layout fonts, colours, axes, ticks as dicts) with a pre-change snapshot, so applying templates changes nothing for existing users |
| golden SVG | the four sample plots × (Single column, Origin-like) rendered to SVG with synthetic data; the SVG is **normalised** (ids and random clip names replaced, numbers rounded to 2 decimals, attribute order sorted) and compared to files in `tests/golden/figures/`; the update procedure is a documented one-command regeneration reviewed by diff |
| SVG structure | no `<path>` with a text role; every axis title / tick label / legend entry / panel letter is a `<text>`; font-family equals the template's; no `<image>` (no WebGL raster) in an export; recipe `<metadata>` present and JSON-parseable; PowerPoint-safe post-processor idempotent |
| pixel checks | PNG at 600 dpi has exactly the expected width/height and dpi tag; white background (corner pixels); a known sample has a coloured pixel on the expected palette colour at a known data point; tick label height in px within tolerance of the pt size; TIFF round-trip with Pillow |
| PDF | page size = figure size in points (parse the media box); text extractable (contains the axis title) |
| composer | grid arithmetic (spans, gutters, label positions), panel order → letters, shared-axes eligibility (same quantity/unit only) and the union range; panel PlotSpec copy independent of the source dashboard panel |
| recipe | export → read back the embedded recipe from SVG / PNG / TIFF / PDF → rebuild → same SVG as the original (golden); missing experiment reported not crashed |
| visual (Playwright, `visual` marker, try/finally cleanup) | Figures view opens and remembers its area; editing a colour changes the preview; "Set as default" restyles an Experiment plot; composer drag/span; Export produces files in a temp folder; clipboard button writes (PNG path); no overlap of labels with plots in the composer canvas |
| manual (you) | open the SVG, PDF and the pasted picture in PowerPoint 365 (Convert to Shape, edit a label, check sub/superscripts and the font); check one figure at 100 % print size |
| performance | export time first / repeated for 1 and 4 panels and the app's open-experiment time with the default template applied, **measured and recorded in the spike before any threshold is written** |

---

## 12. Implementation steps (each ends with `pytest` + `ruff`, a report, and a stop for review)

* **F0 — Spike (measurements only, nothing user-facing).** `kaleido` added with a pinned version; on this PC: which browser it uses (Chrome / Edge), online and offline, the sample plots to SVG / PDF / PNG, SVG text check, PowerPoint test files for you, export times (first / repeated) and file sizes. Output: a short report.
* **F1 — Template model + `apply_template` + schema v16 (`figure_templates` only) + the four built-in presets**; `Single column (8.5 cm)` equality tests; figure cache keyed by template hash; the default template restyles the app's plots.
* **F2 — Styles area**: list, editor, palettes, fonts, preview on sample plots, project storage, import / export `.json`, default switch. (**Pulled into F1 on 2026-11-09**; F0 and F1 are built together.)
* **F3 — Typography + single-plot export** (SVG / PDF / PNG / TIFF, source CSV, recipe embedding, "Open recipe"), PowerPoint-safe SVG post-processor, exports from the plot cards and the Analyze views.
* **F4 — Composer** (`figures` table): grid, spans, labels, shared axes, export of the composite, save / reload figures.
* **F5 — Clipboard, polish, docs, PRD update.**

---

## 13. PRD changes once accepted

* 11.6.1 "Figure styles" and 11.6.2 `figure_styles` table → "Style templates" and `figure_templates` / `figures` (v16).
* 11.6.3 "Figure Studio" → "Figures view" (Styles + Composer). The "no journal-specific claims" sentence is kept as it is (decision 2026-11-07).
* Already done on 2026-11-07: the four built-in presets in 11.6.1 and the kaleido engine in section 4 and 11.6.3.
* 11.2 export line (PNG 300 dpi) → 600 dpi default, as 11.5 already says. Phase table row 8d updated.

---

## 14. Open questions (each with my recommendation)

1. ~~Journal presets~~ **Decided 2026-11-07:** no journal names; five built-ins (`Kabal (screen)`, `Single column (8.5 cm)`, `Double column (17.5 cm)`, `Slide 16:9`, `Origin-like`); users create their own (section 4.4).
2. ~~New dependency `kaleido`~~ **Decided 2026-11-07:** approved, pinned; F0 verifies it on the Windows PC and measures time and size (section 8).
3. ~~Vector clipboard~~ **Decided 2026-11-09:** the clipboard is PNG only ("Copy as picture"); SVG / PDF / PNG / TIFF stay as file exports. No vector clipboard will be chased.
4. ~~Template storage~~ **Decided 2026-11-09:** templates are stored inside the project (`.batdb`); `.json` export / import moves them to another project or shares them; no `%APPDATA%` folder, no user-wide scope (section 4.5).
5. **Copy or link for composer panels?** Recommendation: copy of the PlotSpec (a published figure never changes silently) with an explicit "Refresh from dashboard".
6. **Shared axes**: only same quantity + unit, off by default, suggestion shown. OK, or do you want automatic sharing for all panels of one row of the same kind?
7. **Panel label style default**: `(a)` bold, outside top-left. Preference?
8. ~~Slide 16:9 size~~ **Decided 2026-11-09:** both a full-slide and a half-slide size (section 4.4).
9. ~~Fonts~~ **Decided 2026-11-09:** Arial is the default; any font installed on the machine can be chosen per template.
10. ~~Subscripts / italics~~ **Decided 2026-11-09:** automatic formula subscripts on, italic symbols off (section 6).
11. ~~Source-data CSV~~ **Decided 2026-11-09:** wide format by default (one x column and one y column per trace, for Origin); long format as an option (F3).
12. **Figures for the Dashboard's other panel kinds** (DRT heatmap, XRD heatmap, colour bars): all kinds allowed in the composer from the start, or only the ones you actually publish (cycling, Nyquist, rate, XRD patterns)? Recommendation: all kinds go through the same pipeline, but heatmaps are only checked in F4.
13. **Journal resolution**: 600 dpi stays the default for PNG and TIFF; do you also want a 300 dpi quick option for slides (smaller clipboard images)?
14. ~~Default preset~~ **Decided 2026-11-09:** a fifth built-in `Kabal (screen)` reproduces today's look and is the app default; `Single column (8.5 cm)` is a print preset with sizes tuned for 8.5 cm (section 4.4).

---

## 15. As built: steps F0 and F1 (2026-11-09)

**F0 (kaleido spike)** — `tests/test_visual_kaleido_f0.py` (marker `visual`), results in `docs/phase_8d_f0_f1_report.md`. kaleido 1.5.0 drives the installed Chrome
(`C:\Program Files\Google\Chrome\Application\chrome.exe`) and, with its `path=` option, Edge; SVG / PNG / PDF of three sample panels were written and read back.

**F1 (Styles area)**, as built; where it differs from sections 3-10:

* `core/figure_template.py` (no Panel / DuckDB / Plotly): the template model (groups `palette font sizes lines frame ticks grid legend figure export`), validation with one warning
  per replaced value, JSON and pack round-trip, units, the five built-ins. The named sizes are `Single column 8.5 cm`, `Double column 17.5 cm`, `Full slide` (33.87 cm, 16:9; the width of a
  PowerPoint 13.333 in slide, to be confirmed in PowerPoint) and `Half slide` (half of that, 4:3); every template can use any of them or a custom width.
* `storage/figure_templates.py` + **schema v16**: both tables of section 10 (`figure_templates`, `figures`) are created by `migrate_v15_to_v16` (automatic backup like every migration);
  `figures` stays empty until step F4. The project default is `app_meta.figure_default_template` (empty = `Kabal (screen)`). Import always keeps both on a clash (new id, ` (2)` suffix);
  "replace" is not offered. Delete is refused while a saved figure uses the template.
* `ui/figure_style.py`: `apply_template(fig, template, scale)` is the one function that turns a template into Plotly settings. It is used by the preview only. **The project default does not
  restyle the app's own plots yet**; that, the figure cache keyed by the template hash and the golden-equality tests are step F2.
* `ui/figure_samples.py`: four synthetic sample plots (voltage profile, Nyquist, XRD pattern, rate capability).
* `ui/figures_view.py`: the fourth top-level view. The template list is a flat list box (a list box cannot show group headings, so built-ins end with "· built in" and the default has a star).
  Edits of a project template are saved at once; a value outside its range is refused with a message and the editor goes back. File dialogs are the browser's (a `.json` upload and downloads), not native windows.
* "Fit" shows two plots per row at 270 px; a figure wider than 700 px at real size (a slide) is shown one per row at 560 px so that its text stays readable.
* Not in F1: colour-vision simulation, "Use my data", font embedding, the composer, typography `typeset()`, exports (F3).


---

## 16. As built: F2 review round and step F3 (2026-11-10)

**A plot's look** (`core/plot_look.py`, `ui/app_style.PlotLook`): manual curve colours, a **cycle gradient** and fixed **axis ranges**, all optional, stored in the PlotSpec
(`curve_colors`, `curve_gradient`, `axis_ranges`; written only when set, left out of `recipe_key`). Experiment and Compare keep one look per plot kind for the session (it travels
with ☆ and comes back on Edit); a dashboard panel keeps its own. Everything is applied after the build by the restyle, so nothing is recomputed.

* **Gradient**: the Style panel's "Curve colours…" shows, for a plot coloured by cycle, *As built* / Viridis / Plasma / Cividis / Inferno / Magma / Turbo / *Start → end colour*;
  single curves are set under "Customise individual curves…" and win over the gradient. "Coloured by cycle" = curves whose builder colour is on the app's cycle palette (truncated
  viridis); they are ordered by that palette position (= cycle order) and spread evenly (by rank, not by cycle number); the colour bar shows the cycle numbers at those ranks.
* **Compare colour modes** (`ui/compare_colors.py`, `display.color_by`: `experiment` / `current` / `experiment_current`, now also for Capacity & CE and Retention): by current = one
  colour per current matched across the cells (C-rate or current, like the Current chips); experiment × current = the cell's hue, light (lowest current) to dark (highest); post-rate
  dashed; Capacity / Retention traces are cut per run of cycles of one step; the legend is grouped by experiment (Plotly legend group titles).
* **Axis ranges** (`ui/axis_range_controls.py`): X / Y from–to (empty = automatic; one end may stay automatic, Plotly `autorange` "min" / "max"), "Use current zoom" (the pane's
  last viewport / relayout, log axes converted) and "Reset", in the Plot Options of the expanded cycling plots, the Nyquist options, the DRT card, Compare's DRT and XRD sections and
  the XRD workspace. The figure's `uirevision` changes with the ranges.
* **Template picker** of the Style panel = a preview; "★ Set as project default" stores it.
* **Figures view**: "Use my data" (first ☆ panel of each slot's kind, else profile / Nyquist of the first experiment; a slot the project cannot fill keeps its sample) and
  "Colour vision" (deuteranopia, protanopia, tritanopia: Machado et al. 2009 severity-1 matrices; greyscale), with a note listing the series colours that look alike (CIE76 ΔE < 12).

**F3 — single-plot export** (`ui/plot_export.py`, `ui/export_dialog.py`, `core/figure_recipe.py`): a ⤓ next to every ☆ and on every dashboard panel. Template = the plots'
current look (or any project template), size preset, 300 / 600 dpi. SVG, PDF, PNG (pHYs dpi), TIFF (LZW, dpi; through Pillow, a declared dependency since 2026-11-11), "Copy as picture
(PNG)" (browser clipboard; the click passes a promise that the server fulfils; at most 4000 px wide), source-data CSV (wide default / long) and the recipe alone (`.kabal.json`).
Recipe embedding as section 7.3; the PDF one is an incremental update adding an information dictionary with `/KabalRecipe` (hex). Measured (`test-artifacts/f3_values.txt`,
`Kabal (screen)` at Single column / 600 dpi): PNG and TIFF 2008 × 1507 px, SVG 321 px wide, PDF page 240.96 × 180.96 pt. Not in F3 yet: `typeset()`, the PowerPoint-safe SVG
post-processor and "Open recipe…" (reading a recipe back into the app).


---

## 17. As built: review of 2026-11-10 (built 2026-11-11)

**Answers applied first:** Pillow is a declared dependency (`pillow>=12.0`); the Compare "Download SVG / PNG / CSV" bar under the plot is removed
(the ⤓ next to the ☆ is the export); when the plot is already in a dashboard (★), the ☆ dialog offers **Update existing panel** (default; the
panel keeps its place, size and title and takes the plot as it is now, look included) or **Add as new panel**.

1. **No Figures view.** The mode switch is `Experiment | Compare | Dashboard`. The template editor (list, editor, preview, "Use my data",
   colour vision) opens from the Style panel (**Edit templates…**, on the template shown in its picker) as a large modal overlay (1180 px,
   at most 90 % of the window) over the current view. ✕ or Esc closes it and the Style panel opens again over the same view; switching
   the view closes it. A drawer consumes the Esc it uses, so an expanded plot under it stays open. A session saved in the old Figures mode
   opens Experiment. The figure composer (F4) will open from the Dashboard ("Compose figure").
2. **Style everywhere a plot is shown.** The drawer slot of `kabal.html` stacks at 10000 after `<main>` (like the fullscreen expanded plot,
   the EIS / XRD workspaces and the Dashboard's full-screen panel view), so the STYLE tab, the Style panel and the template editor show
   over them; dialogs (10001) and the busy overlay (10002) stay above. The full-screen panel view follows a Style change of its panel.
3. **Display names.** The curve list labels every colour with the name the user knows (the experiment's display name, a current, a
   cycle); the id / curve key is only in the tooltip (`app_style.curve_entries`).
4. **Compare colour by.** "Colour by: Experiment | Current | Exp. × current" is in each plot's own **Plot Options** (the shared side
   panel) and is kept per plot kind (`display.color_by` of that plot's PlotSpec). Each recoloured curve is an **(experiment, current)**
   curve with its own key (`meta.kabal_key = "<legend group>@<current>"`, `kabal_group`, `kabal_label`, `kabal_group_label`), so the curve
   list is grouped by experiment, then by current (`B21 · ZQ6 → 500 µA ■ 1 mA ■ 2 mA ■`), with an "all" colour per experiment (its
   currents are shades of it) and one colour per current. The cycle gradient of plots coloured by cycle is unchanged. Fixed on the way:
   Capacity / Retention legend entries used the bare id as legend group (the curves use `exp_<id>`).
5. **Line and marker styles.** Template (Lines & frame tab): draw curves as *as built / line / markers / line + markers*, charge line
   and discharge line dash (solid, dash, dot, dash-dot; default solid / dash), marker symbol (circle, square, triangle up / down, diamond,
   cross, x, star). Templates stored before read the three new settings silently as their defaults. Per plot (Style panel, **Lines &
   markers**): mode, dash, discharge dash, marker symbol, marker size and line width in pt, for the *whole plot*, an *experiment* (Compare
   group) or *one curve*; the most specific wins per field (`core.plot_look.resolve_line_style`). Stored in the PlotSpec as
   `curve_styles` (part of the look, not of the recipe); applied by the restyle, so dashboard panels and exports draw them. A builder's
   own non-standard dash (a post-rate step) is kept unless a style sets one.
6. **Typesetting** (`core/typeset.py`, section 6): chemical formulas with at least two elements (`Li2S` → Li<sub>2</sub>S; `ZQ6`, `XCL08`,
   `B21`, `C04` stay as typed), unit exponents (`g-1`, `cm-2`, `g^-1`, `cm^2` → `<sup>` with a real minus), ion charges (`Li+`, `Mg2+`);
   a formula in backquotes is kept as typed. Applied by the restyle to axis and colour-bar titles, trace names, legend-group titles, the
   title and annotations of every plot (app and exports: SVG text stays `<text>`); the source CSV keeps plain names.

Also fixed: the figure listeners (`app_style.add_figure_listener`) are held weakly. Before, every Style panel and axis-range control kept its
whole app alive, and each redraw of any plot made every old panel rebuild its curve list; a long test run grew slower until a 60 s timeout.
