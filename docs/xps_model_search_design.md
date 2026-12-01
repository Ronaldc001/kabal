# XPS: "Diagnose residual" and a later "Model search" (design, 2026-11-24)

Both features are **advisory**. They fit copies of the user's model and show what the data support; nothing in the stored fit
changes until the user presses **Apply** on one option (and Undo brings the previous fit back). Step ③ only; no schema change.

## 1. Diagnose residual (built in round 1124, night run)

Button **Diagnose residual** next to the Fit quality card (step ③). Needs a current fit (not outdated).

### 1.1 Structured residual

On the weighted residual z = r / σ (σ = the counting noise of each point, `poisson_sigma`, the same σ as the ±2σ band of the
residual strip), smoothed over 3 points:

* a **run** is a stretch where z stays beyond ±2 for at least the minimum peak width (the project's smallest FWHM, 0.5 eV by
  default);
* runs closer than 2 × that width are one **feature**. Its shape:
  * one positive run, or a positive run at least 2.5 × higher (|z|) than every negative one (the side dips of a neighbour the fit
    broadened to cover it): **positive bump**, the model misses intensity there (a missing component, or a too-narrow width);
  * the same with the signs swapped: **excess**, the model puts too much intensity there;
  * a positive and a negative run side by side: **S shape**, a position mismatch;
  * three or more alternating runs: **W / M shape**, a width or line-shape mismatch.
* Each feature is reported with its position on the axis shown (calibrated when calibrated), its range, the largest |z|.

Without a structured residual the panel says so and proposes nothing (there is no place to aim a fix at).

### 1.2 Candidate fixes

Each is a copy of the current model with the same constraints (links, locks, doublet rules), fitted weighted exactly as **Fit**:

| | fix | where |
|---|---|---|
| a | add a component from the chemical-state library | states of the region's lines whose element the user ticks (default: the elements already in the model), library energy within ± 1.0 eV of a feature; centre bounded to ± the seed window (0.3 eV) of that energy; FWHM from the nearest component, bounds 0.5×–1.5× (`default_fwhm_bounds`); a doublet on a doublet line |
| b | free the FWHM | the component(s) under a feature (its own bounds → the project's limits, unlocked; a linked FWHM frees the component it follows) |
| c | LA (asymmetric) line shape | the component(s) under a feature; α, β, m free; FWHM bounds → the project's limits |
| d | wider centre window | the component nearest a feature: centre free within ± 0.6 eV of where it is (a linked centre frees what it follows) |
| e | background | Shirley with its range detected again (when the stored range is typed), and Tougaard over the same range |

"Under a feature" = the components that give at least 20 % of the model at the feature's centre, else the nearest one.

### 1.3 Ranking and rules

* ΔBIC = BIC(option) − BIC(current model refitted from its own values) (weighted BIC = χ² + k ln n). Lower first.
* Shown per option: ΔBIC, χ²/dof, Abbe, and whether the structured residual is gone at the feature(s) the option was made for
  (no run beyond ±2σ left there; a background option: at every feature).
* Options within ΔBIC < 2 of the best are flagged **equally supported by the data**.
* **Never proposed** (listed under "n options left out" with the reason): a fit that failed, ΔBIC > −2 (no better than now: less
  than positive evidence), a background that cannot be computed, a background option whose χ²/dof is not lower than now, a new or
  changed component that is not significant (area < 3σ) or sits at a limit (centre window, FWHM bound, area 0).
* Background options change the data (another background, possibly another range), so their BIC is not comparable with the model
  fits: they are listed after the model fixes, with χ²/dof, Abbe and the residual test only, never ranked by ΔBIC.

### 1.4 UI

A compact ranked list in the step's side panel (no text inside any plot): rank, what the fix does, ΔBIC / χ²/dof / Abbe, a
"structure gone" tick, the equally-supported flag, a mini residual preview (the weighted residual with the ±2σ band, a small line
with no text), and **Apply** per option. Apply replaces the fit (and for e, the background) with that option's; the Undo toast puts
both back. The list disappears as soon as the fit changes (it belongs to the fit it was computed for). Element chips (the elements of
the region's lines) choose the library states for fix a.

## 2. Model search (later; not built)

For regions where the user does not know which states are present.

* The user chooses the elements (and optionally the lines) to search; the candidates are the library states of those lines.
* Combinations of 1 … N states (N ≤ 5 by default; at most a few hundred combinations, pruned: states closer than the smallest
  FWHM never together, one state per name and line), each seeded as **Seed from chemical states** does and fitted weighted.
* Physical constraints kept in every combination: doublet splittings and area ratios from the doublet table, one FWHM per
  line unless the user frees it, centres within ± the window of their library energy, FWHM inside the project's limits.
* Ranking by BIC, then the residual tests of section 1 (structured runs, Abbe). Rejected: any component not significant or at a
  limit, a failed fit.
* The **top 3** are shown side by side (mini fit and residual previews, ΔBIC to the best, the equally-supported flag); the user
  chooses one (Apply, with Undo) or none.
* Cost: a few hundred weighted fits; runs with a progress bar and a Cancel button, never blocks the window.
