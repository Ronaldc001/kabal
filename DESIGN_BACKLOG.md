# DESIGN_BACKLOG.md — Visual & UX Backlog for Phase 8 Polish

This document tracks visual, styling, and UX improvements identified during Phase 4 manual reviews to be addressed during **Phase 8 (Polish and export)**.

---

## 1. Typography & Font Loading
- [ ] **IBM Plex font loading**: IBM Plex Sans and IBM Plex Mono do not seem to load properly in the browser (UI falls back to default system font). Verify the `@import` / Google Fonts CSS links and font-family declarations across all Panel templates and components.
- [ ] **Type hierarchy & scale**: Helper texts are disproportionately small (e.g. "Ready to display", Danger Zone description) when placed next to large widget labels. Establish a consistent, cohesive type scale for headers, field labels, values (monospace), and helper/status subtext.

## 2. Layout & Spacing
- [ ] **Duplicated headings**: Remove redundant section vs card titles:
  - "Notes" section heading followed immediately by "Experiment Notes" input label.
  - "Files" section heading followed immediately by "Linked Files (N)" card title.
- [ ] **Orphan helper texts**: Helper and status texts (e.g. "Optional", "Cell nominal capacity basis") can appear separated or misaligned with their respective inputs. Ensure tight, unified grouping inside each field container.
- [ ] **Input width ergonomics**: "Cell Role" dropdown spans full width; short inputs and selectors should use compact, proportional widths rather than stretching across the entire column.

## 3. Data Panel & Navigation
- [ ] **Data panel row structure**: Comparison checkbox is rendered outside the row container; integrate it directly inside the clickable experiment row card.
- [ ] **Missing start date formatting**: Experiments without a detected start date currently render as `"— ·"`; format cleanly without trailing separator when date is missing.
- [ ] **Manual merge of two experiments**: Manual merge of two experiments, for files whose descriptions differ only by a typo.

## 4. Header & Component Styling
- [ ] **Header actions visual weight**: Header action buttons ("New Project", "Open Project", "Save Copy...", "Import Files...", "Import Folder...") currently look like plain text; style them with recognizable button borders, hover states, and clear clickable affordances.

## 5. Plots & Visualization
- [ ] **Plotly modebar overlap**: The "— Charge - - Discharge" style key overlaps the Plotly modebar in profile plots. Position or pad the style key annotation / modebar cleanly.
- [ ] **Colorbar title clipping**: The cycle colorbar title is clipped on the right ("Cy…") due to right margin constraints; allocate sufficient right margin and title offset.

## 6. Performance
- [ ] **Performance: build Plotly figures as plain dicts (or skip validation)** — cProfile shows ~0.72 s of 1.38 s in Plotly property validation/deepcopy for B23 · T02. Re-profile a warm second call first (0.43 s of the first call was one-time imports).

## 7. EIS / Spectroscopy
- [ ] **EIS/PEIS import: Nyquist/Bode plots, later DRT**

