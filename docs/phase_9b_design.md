# Phase 9b — Design Specification: Lin-KK Validation and Distribution of Relaxation Times (DRT)

> Phase 9b.2 (DRT evolution: cascade, heatmap, peak tracking) is in `docs/phase_9b2_design.md`.

## Phase 9b.1 summary (status 2026-10-22)

**What exists.** Native Lin-KK (Schönleber, series C0 Auto/On/Off, L0) computed on read; native TR-RBF DRT (Gaussian RBF, Tikhonov, derivative order 2, exact non-negative solve) cached in `drt_results` (schema v8); KK view and options in the EIS card; DRT card in the Experiment view (Compute DRT, All / One / Pick, expanded view with criterion curve, parameters and KK residuals); DRT overlay card in Compare; DRT CSV and DRTtools-format spectrum exports (§8.2). Spectrum labels `Before cycling` / `After discharge N` / `After charge N` + ` · E V` come from one helper (`ui/eis_labels.py`, §8.10).

**Defaults.** λ criterion "GCV + tolerance" with 10 % (`GCV_TOLERANCE = 0.10`), λ grid 1e-10 … 1e2 (49 values), same λ for all shown spectra ON (median of the optima found), series C0 Auto, KK threshold 1 % with exclusion OFF, engine version 1.3, sensitivity curves (λ/10, λ×10) drawn only when ONE spectrum is shown, peak prominence 1 % of the maximum, robustness rule ±0.25 decade / 30 % in R (§8.9).

**Known limitations.** TR-NNLS not implemented. mGCV and rGCV constants are assumptions (§8.2). DRTtools import of the spectrum export was not tested. Peaks cannot be renamed. Only the KK threshold persists; other options are session state. When the λ criterion has its optimum on the grid boundary the result is the boundary value and is flagged "not found" (view, hover, expanded panel, CSV; §8.10). The M rule marks a perfectly clean single RC as inconsistent at 1 % (§8.4). Labels assume constant-current half-cycles; a spectrum is placed by its start time, so a spectrum started during a half-cycle is labelled by the previous completed one. Two visual tests are intermittently slow (§8.10).

## 1. Overview and Architectural Scope

Phase 9b introduces mathematical validation and physical deconvolution of electrochemical impedance spectroscopy (EIS) data into Kabal:
1. **Lin-KK Validity Test**: Pure NumPy/SciPy implementation based on Schönleber et al. (2014) with series capacitance ($C_0$, user selector Auto / On / Off) and series inductance ($L_0$). Computed on-the-fly on read; measured cost is 25–60 ms per spectrum on the development machine (§2.3).
2. **Distribution of Relaxation Times (DRT)**: Gaussian-RBF Tikhonov regularization with non-negative constraints (`scipy.optimize.lsq_linear`), analytical kernel integrals (Wan et al. 2015), and baseline deconvolution ($R_\infty, L_0, C_0$). No hardcoded $\tau$ cutoff. The $C_0$ decision is shared with Lin-KK (§2.4).
3. **Storage & Caching**: Lin-KK is computed on demand. DRT results are cached in DuckDB in a dedicated `drt_results` table keyed by `(spectrum_id, method, param_hash)` with native `FLOAT[]` arrays.
4. **Interactive Views**: Overlay, Cascade (waterfall), and Heatmap vs cycle / $E_{\text{dc}}$ / time (discharge and charge separated), along with peak tracking ($R_{\text{peak}}$, $\tau_{\text{peak}}$).

### 1.1 Time-constant convention (applies to the whole phase)

Kabal uses **$\tau = 1/(2\pi f_c)$**, the physical RC time constant ($\tau = RC$, $\omega_c \tau = 1$). Conversely every frequency label derived from a time constant is the characteristic frequency **$f_c = 1/(2\pi\tau)$**.

- Lin-KK grid and DRT grid both span $\tau_{\min} = 1/(2\pi f_{\max})$ to $\tau_{\max} = 1/(2\pi f_{\min})$ of the measured spectrum. The DRT uses one node per measured frequency.
- Never use $\tau = 1/f$ in code, UI or exports. Reason (§7.5): the kernels use $\omega\tau$ with $\omega = 2\pi f$, so a $\tau = 1/f$ grid is shifted by $2\pi$ and cannot represent processes in the top decade of the measured range.
- **UI**: axis title `τ (s), τ = 1/(2π f_c)`; peak labels show `τ` and `f_c` together (e.g. `τ = 2.7e-08 s · f_c = 5.8 MHz`); the DRT help tooltip states the convention.
- **CSV exports** (DRT curve and peak tables): column headers `tau_s`, `f_c_Hz`, `gamma_Ohm`, `R_peak_Ohm`, and a first comment line `# tau = 1/(2*pi*f_c)`. Never a bare `tau` or `freq` header.

---

## 2. Lin-KK Linearity Validation

### 2.1 Model Formulation
The complex impedance is fitted to an equivalent circuit comprising an unregularized ohmic resistance $R_0$, $M$ parallel $(R_k - C_k)$ Voigt elements with log-spaced time constants $\tau_k$ (§1.1), an optional series capacitance $C_0$ ($c_{\text{inv}} = 1/C_0$), and a series inductance $L_0$:
$$Z_{\text{fit}}(\omega) = R_0 + \sum_{k=1}^M \frac{R_k}{1 + j \omega \tau_k} + \frac{1}{j \omega C_0} + j \omega L_0$$

Expressed as linear equations normalized by the empirical modulus $|Z(\omega)|$:
- Real part:
  $$A_{\text{re}}[:, 0] = \frac{1}{|Z|}, \quad A_{\text{re}}[:, k] = \frac{1}{|Z|(1 + \omega^2 \tau_k^2)}, \quad A_{\text{re}}[:, C] = 0, \quad A_{\text{re}}[:, L] = 0$$
- Imaginary part:
  $$A_{\text{im}}[:, 0] = 0, \quad A_{\text{im}}[:, k] = -\frac{\omega \tau_k}{|Z|(1 + \omega^2 \tau_k^2)}, \quad A_{\text{im}}[:, C] = -\frac{1}{\omega |Z|}, \quad A_{\text{im}}[:, L] = \frac{\omega}{|Z|}$$

Normal equations $(A_{\text{re}}^T A_{\text{re}} + A_{\text{im}}^T A_{\text{im}}) \theta = A_{\text{re}}^T \frac{Z_{\text{re}}}{|Z|} + A_{\text{im}}^T \frac{Z_{\text{im}}}{|Z|}$ are solved via `np.linalg.solve` (`fit_type="complex"`). Two further modes exist in the benchmark tool: `"imag"` (fit the imaginary part, predict the real part) and `"real"`. The choice matters for drift detection (§2.2.1).

### 2.2 Parameter Degeneration Metric ($\mu$) and $M$ Selection
To prevent over-parameterization, the degeneration metric $\mu$ is computed strictly over the $M$ Voigt resistors $R_1 \dots R_M$:
$$\mu = 1 - \frac{\sum_{k, R_k < 0} |R_k|}{\sum_{k, R_k \ge 0} |R_k|}$$

**Rule (revised).** Evaluate $M = 5 \dots 40$ and take the **largest $M \le 40$ with $\mu \ge c$** (default $c = 0.85$); if none qualifies, $M = 5$.

The previous rule ("increase $M$ and stop at the first $M$ with $\mu < c$") is **withdrawn**: on clean synthetic data it stopped far too early (2-RC: $M = 7$, 12.3 % mean residual; 3-RC: $M = 12$, 2.8 % mean residual), and `tools/bench_eis.py` had an assertion (`M == 12`) that locked this in. $\mu$ is not monotone in $M$, so scanning all $M$ is required. Evidence in §7.1.

Condition set by the project owner for adopting the rule, and the result (details §7.1–§7.2):

| Condition | Result |
| :--- | :--- |
| Noise-level residuals on 0.5 % noise | **Partly met.** Median over 10 seeds 0.423 % (expected pure-noise mean 0.443 %), but one seed in 10 stops early at $M = 12$ with 2.88 % ($c = 0.85$). $c = 0.75$ was at noise level for 10/10 seeds. |
| Flags a non-KK low-frequency drift, residuals grow only there | **Met with `fit_type="imag"`** (LF/HF max-residual ratio 45.8). **Not met with `"complex"`** (ratio 0.6): the complex fit spreads the misfit over all frequencies. |

**Defaults: $c = 0.85$, `fit_type="complex"`.** The project owner conditionally approved $c = 0.75$ with `"imag"` (synthetic drift still localised, real-data pass rates comparable). The first part holds (LF 18.8 %, HF 0.41 %), the second does **not**: on the 22 local spectra, points above 1 % rise from 16–21 to 26–87 per spectrum, mean residual from 0.25–0.35 % to 0.85–1.62 %, and the $C_0$ Auto decision flips for the three ZQ6 `06_PEIS` spectra (On → Off). The defaults are therefore unchanged. Per-spectrum table: §7.6.

#### 2.2.1 Drift flagging
A linear real-part drift of 40 Ω added below 0.1 Hz on the 3-RC circuit is localised only by the `imag` fit. Recommended: the UI reports residuals from the `complex` fit (default, used for $M$ and $\mu$) and additionally runs the `imag` fit for the "non-KK drift" indicator (not used for $M$, $\mu$ or the $C_0$ decision). To be confirmed when the UI is built.

### 2.3 Residual Reporting & Storage
- Residuals: $\Delta_{\text{re}}(\%) = \frac{Z_{\text{re}} - Z_{\text{fit,re}}}{|Z|} \times 100\%$, $\Delta_{\text{im}}(\%) = \frac{Z_{\text{im}} - Z_{\text{fit,im}}}{|Z|} \times 100\%$, $|\Delta|(\%) = \frac{|Z - Z_{\text{fit}}|}{|Z|} \times 100\%$.
- **Performance (corrected)**: the old "10–18 ms" figure no longer holds with the full $M$ scan. `tools/bench_eis.py` on the 22 local spectra (205 points each) measured 25.0–31.9 ms when $C_0$ is Off and 49.8–59.9 ms when $C_0$ is On (two $M$ scans) in the final run (an earlier run on the same machine reached 33.7 and 68.8 ms). Residuals are still computed on read, not stored; only the exclusion threshold (%) is persisted in preferences. If this is too slow for interactive use, restrict the scan (e.g. step 2) or cache per spectrum; to be decided.

### 2.4 Series Capacitance $C_0$: Auto / On / Off

User selector (per spectrum, default **Auto**), **shared by Lin-KK and DRT**: the resolved boolean is computed once (from the Lin-KK fits) and passed to the DRT. The cache key (`param_hash`) stores the mode and the resolved value.

**Auto = On if and only if all four conditions hold** (constants in `tools/bench_eis.py`: `CAP_TAIL_POINTS`, `CAP_MIN_PHASE_RATIO`, `CAP_MIN_TERM`, `CAP_MIN_GAIN`):
1. *LF tail rising*: the slope of $-Z''$ against $\ln f$ over the 6 lowest-frequency points is negative ($-Z''$ rises as $f$ decreases).
2. *No real-axis intercept*: $-Z''(f_{\min}) / Z'(f_{\min}) \ge 0.3$ (phase ratio $r$).
3. *$C_0$ term significant at $f_{\min}$*: $c_{\text{inv}} > 0$ and $(c_{\text{inv}}/\omega_{\min}) / |Z''(f_{\min})| \ge 0.10$.
4. *Fit improves*: $g = 1 - \overline{|\Delta|}_{C_0\text{ on}} / \overline{|\Delta|}_{C_0\text{ off}} \ge 0.30$, each fit at its own $M$ (§2.2).

Conditions 1–2 are cheap shape tests evaluated first; the second $M$ scan (conditions 3–4) runs only when they pass. The previous rule ("$c_{\text{inv}} > 0$ and mean residual drops by more than 15 %") was inconsistent: unconditional gains for the Off-type spectra are 0.06–0.19, straddling 15 %, which is why the four ZQ6 `04_PEIS` spectra received different decisions.

**Result on all 22 local spectra (§5.1)**: tail-type spectra (`02_PEIS`, `06_PEIS`) → On, with $r \ge 0.44$ and $g \ge 0.48$. Spectra that reach the real axis (`04_PEIS`) → Off, with $r \le 0.16$ and $g \le 0.19$. **The four ZQ6 `04_PEIS` spectra all resolve to Off.**

**Auto is accepted (project owner). UI requirement (Phase 9b.1)**: the $C_0$ control is a three-way selector Auto / On / Off. In Auto mode the UI shows *why* it chose On or Off — the phase ratio $r$, whether the tail is rising, and (when computed) the fit gain $g$, the $C_0$ term size and the resolved value — and the user can override with On or Off at any time. When the override is Off while conditions 1–2 hold, a warning about the ill-posed tail case (§3.4) is shown.

Caveats (rule 15):
- Thresholds are placed in the gaps of one cell family (22 spectra, ZQ6 / T02 / XCL08). They are not validated on other data.
- Condition 3 does not discriminate on this set (its unconditional values are 0.185–0.52 for the Off group and 0.35–0.82 for the On group, all above the 0.10 threshold); it is a sanity gate.
- A diffusion (Warburg-like) tail passes conditions 1–2 by shape and is separated only by condition 4. No such real spectrum was tested.
- Synthetic checks (asserted in the benchmark tool): `capacitive_tail` → On; `2-RC`, `3-RC`, `RC_plus_L` → Off.
- Forcing **On** on a spectrum that reaches the real axis distorts it (previous session: ZQ6 04 invents $C_0 \approx 1$ F; not re-run here). Hence Auto, not always-on.

---

## 3. Distribution of Relaxation Times (DRT)

### 3.1 Gaussian RBF Tikhonov Formulation
The polarization impedance is modeled as a continuous relaxation distribution $\gamma(\ln \tau)$ discretized onto $M$ Gaussian radial basis functions:
$$\gamma(\ln \tau) = \sum_{m=1}^M x_m \exp\left(-\left(\epsilon \ln\frac{\tau}{\tau_m}\right)^2\right), \quad x_m \ge 0$$
Using analytical integrals for real ($g_I$) and imaginary ($g_{II}$) kernels (Wan et al. 2015):
$$A_{\text{re}}[n, m] = g_I(\omega_n, \tau_m, \epsilon), \quad A_{\text{im}}[n, m] = g_{II}(\omega_n, \tau_m, \epsilon)$$
Smooth interpolation without grid ripple is ensured by setting $\text{FWHM} = 2.0 \times \Delta \ln \tau$ ($\epsilon = \frac{2\sqrt{\ln 2}}{2 \Delta \ln \tau}$). The nodes are $\tau_m = 1/(2\pi f_m)$ (§1.1).

### 3.2 Augmented System Matrix & Physical Boundary Constraints
The state vector is augmented with physical parameters:
$$\theta = [x_1, \dots, x_M, R_\infty, L_0, c_{\text{inv}}]^T$$
- $\operatorname{Re}(Z) = R_\infty + A_{\text{re}} x$
- $-\operatorname{Im}(Z) = -\omega L_0 + \frac{c_{\text{inv}}}{\omega} + A_{\text{im}} x$
- **Regularization penalty**: $\lambda x^T M_2 x$ acts strictly on the continuous distribution $x$; $R_\infty, L_0, c_{\text{inv}}$ are unpenalized. $c_{\text{inv}}$ is present only when $C_0$ resolves to On (§2.4).
- **Solver**: `scipy.optimize.lsq_linear` with lower bounds $\theta \ge 0$.

**Correction (previous revision of this section was wrong).** It claimed that $L_0$ removes a ~0.19 µs high-frequency peak ("cable artifact"). What was verified in the current session (Kabal solver, $\lambda = 10^{-5}$, ZQ6 spectra, §7.4):
- With a $\tau = 1/f$ grid the fitted $L_0$ is ≈ 0 (≤ 3.9e-11 H) in all 8 ZQ6 spectra, so $L_0$ cannot be what removes or creates anything there.
- With the $\tau = 1/(2\pi f)$ grid, $L_0$ is 3.3e-8 to 4.6e-7 H and varies strongly between spectra of the same cell state; $L_0$ and the highest-frequency peak trade off against each other, so $L_0$ is poorly determined and must not be read as a cable inductance without a dedicated measurement.
- The "~0.2 µs peak in all ZQ6 spectra" was **not reproduced**: a peak at $\tau \approx 1.5\times10^{-7}$ s ($f_c \approx 1$ MHz) is present in ZQ6 `04_PEIS` spectra #0, #1, #3 under the $\tau = 1/f$ grid (at its lower edge, $\tau_{\min} = 1.43\times10^{-7}$ s) and in #0, #2 under the $\tau = 1/(2\pi f)$ grid; it is absent from `02_PEIS` and `06_PEIS`. It is therefore unstable (depends on grid and spectrum), not a property of "all ZQ6 spectra". Whether the original observation came from pyimpspec runs was not re-checked. **Decision (project owner): this peak is never interpreted** (no physical label such as "bulk" or "cable" is attached to it by the software or the documentation); it is only displayed, with the "near measurement limit" flag when §3.3 applies.

### 3.3 Sulfide Solid Electrolytes & High-Frequency Preservation
- **No hardcoded $\tau$ cutoff** (decision confirmed): in sulfide all-solid-state batteries, bulk grain/boundary responses can occur at MHz frequencies. High-frequency peaks are kept. A visible, default-OFF toggle for high-frequency truncation is recorded in parameters.
- **"Near measurement limit" marker (UI, later phase)**: a peak is flagged when its $f_c$ lies within half a decade of $f_{\max}$ or $f_{\min}$ of the measured spectrum, i.e. $f_c > f_{\max}/10^{0.5}$ or $f_c < f_{\min}\cdot 10^{0.5}$. The benchmark tool already prints `*` for the $f_{\max}$ side. The flagged peak is shown, not removed; the flag is the only annotation the software adds, and its $\tau$ and $R$ are not to be interpreted. With the $\tau = 1/(2\pi f)$ grid, a flagged peak at $f_c \approx 5.4$–$6.6$ MHz is among the first three peaks of 20 of 22 local spectra (§5.2; $f_{\max}$ = 7 MHz in the four spectra examined in §7).

### 3.4 Regularization Parameter ($\lambda$) Selection
- **Criteria**: Constrained non-negative Generalized Cross Validation (GCV), modified GCV (mGCV), robust GCV (rGCV), and L-curve maximum curvature.
- **Boundary Handling**: If the optimal $\lambda$ touches the lower ($10^{-6}$) or upper ($1.0$) search bound, the UI displays `NOT FOUND (boundary)` rather than reporting a spurious boundary value. In §5.2, 8 of 22 spectra have $\lambda_{\text{opt}} = 10^{-6}$ (the lower bound), so this case is frequent on real data.
- **"Same Lambda" Multi-Spectrum Mode**: In Compare and sequence views, users can select a global $\lambda$ fixed across all spectra in an experiment.
- **Ill-posed case, accepted**: a tail-type spectrum fitted **without** $C_0$ is ill-posed (the DRT has no series capacitance and creates a spurious low-frequency peak). The previous session reported, for ZQ6 `02_PEIS` at $\lambda = 10^{-5}$ with $C_0$ Off, a 20.7 % deviation between Kabal and pyimpspec (not re-run here). This is documented and accepted: Auto resolves ZQ6 `02_PEIS` to On; the case only arises if the user forces Off. The UI shows a warning next to Off when conditions 1–2 of §2.4 hold.
- **Bayesian Hilbert Transform (BHT)**: Planned as a second method in Phase 9b extension to compute analytical credible bands $\pm 2\sigma$.

---

## 4. DuckDB Schema & Peak Tracking Model

### 4.1 Schema v8 (`drt_results`) — as implemented (Phase 9b.1)
The project is migrated from v7 to v8 after an automatic timestamped backup (`<name>.v7_<ts>.bak.batdb`); the canonical DDL (`DRT_RESULTS_DDL` in `storage/schema.py`) is also used by Compact, which keeps the primary key. Lin-KK is never stored; its only persisted value is the user's residual threshold (`app_meta` key `eis_kk_threshold_pct`). Peaks are **derived on read** from the stored dense curve, so there is no `peaks_json`.
```sql
CREATE TABLE IF NOT EXISTS drt_results (
    spectrum_id VARCHAR NOT NULL, method VARCHAR NOT NULL,   -- 'tr_rbf' (later 'tr_nnls', 'bht')
    param_hash VARCHAR NOT NULL,   -- SHA-256 of canonical JSON: data digest, KK mask, C0, lambda mode/value, engine version
    tau_s FLOAT[] NOT NULL,        -- dense grid, tau = 1/(2*pi*f_c), seconds
    gamma_Ohm FLOAT[] NOT NULL,
    gamma_div10_Ohm FLOAT[], gamma_x10_Ohm FLOAT[],          -- sensitivity: lambda/10 and lambda*10
    lambda_used DOUBLE NOT NULL, lambda_criterion VARCHAR NOT NULL,  -- gcv|mgcv|rgcv|lcurve|manual
    lambda_found BOOLEAN NOT NULL, criterion_direction VARCHAR,
    criterion_lambdas DOUBLE[], criterion_values DOUBLE[],  -- criterion curve (L-curve: curvature)
    r_inf_Ohm DOUBLE NOT NULL, l0_H DOUBLE NOT NULL, c0_F DOUBLE,
    c0_mode VARCHAR NOT NULL, c0_decision BOOLEAN NOT NULL, c0_info_json VARCHAR,
    kk_threshold_pct DOUBLE, excluded_count INTEGER NOT NULL DEFAULT 0,
    n_points INTEGER NOT NULL, f_min_Hz DOUBLE NOT NULL, f_max_Hz DOUBLE NOT NULL, epsilon DOUBLE NOT NULL,
    params_json VARCHAR NOT NULL, engine VARCHAR NOT NULL, engine_version VARCHAR NOT NULL,
    created_at VARCHAR NOT NULL,
    PRIMARY KEY (spectrum_id, method, param_hash)
);
```
Deleting or re-importing a dataset deletes its cached DRT rows.

### 4.2 Peak Model
- Peaks are detected on the dense $\gamma(\ln \tau)$ curve via `scipy.signal.find_peaks` with a prominence of 1 % of the maximum.
- Labels are assigned by increasing relaxation time: `P1`, `P2`, ..., `Pn`. User renaming is **not** implemented in 9b.1 (peaks are derived on read; nothing is stored per peak).
- Metrics: $\tau_{\text{peak}}$ (§1.1), characteristic frequency $f_c = \frac{1}{2\pi \tau_{\text{peak}}}$, resistance $R_{\text{peak}} = \int \gamma(\ln \tau)\, d\ln \tau$ between the neighbouring minima, and the boolean `near_limit` (§3.3).
---

## 5. Benchmark Results on Real Local MPR Data

Produced by [`tools/bench_eis.py`](file:///C:/Users/ronal/proyectos/kabal/tools/bench_eis.py) over all 22 PEIS spectra in `tests/data/local_mpr/` (ZQ6, T02, XCL08), 205 points each, $f_{\min}$ = 0.05 Hz, Lin-KK with $c = 0.85$, `complex`, $L_0$ on, $C_0$ Auto. $r$ = phase ratio $-Z''/Z'$ at $f_{\min}$; $g$ = unconditional fit gain of adding $C_0$ (computed for every spectrum in a separate run with the same rule, so that Off-type spectra also have a value).

### 5.1 Lin-KK and $C_0$ Auto decision

| Spectrum | # | $r$ | $g$ | $C_0$ | $M$ | $\mu$ | Mean % | Max % | >1 % |
| :--- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| ZQ6 02 | 0 | 2.56 | 0.90 | On | 24 | 0.860 | 0.29 | 5.40 | 18 |
| ZQ6 04 | 0 | 0.12 | 0.13 | Off | 21 | 0.869 | 0.31 | 5.62 | 18 |
| ZQ6 04 | 1 | 0.13 | 0.17 | Off | 21 | 0.872 | 0.30 | 5.29 | 17 |
| ZQ6 04 | 2 | 0.13 | 0.16 | Off | 21 | 0.869 | 0.30 | 5.15 | 18 |
| ZQ6 04 | 3 | 0.14 | 0.16 | Off | 21 | 0.875 | 0.30 | 5.20 | 17 |
| ZQ6 06 | 0 | 0.57 | 0.48 | On | 25 | 0.884 | 0.35 | 4.97 | 18 |
| ZQ6 06 | 1 | 0.58 | 0.54 | On | 25 | 0.863 | 0.33 | 4.95 | 17 |
| ZQ6 06 | 2 | 0.61 | 0.60 | On | 24 | 0.867 | 0.34 | 4.89 | 17 |
| T02 02 | 0 | 2.03 | 0.89 | On | 26 | 0.875 | 0.27 | 5.16 | 18 |
| T02 04 | 0 | 0.16 | 0.06 | Off | 22 | 0.865 | 0.31 | 5.54 | 21 |
| T02 04 | 1 | 0.14 | 0.15 | Off | 22 | 0.856 | 0.30 | 5.39 | 20 |
| T02 04 | 2 | 0.15 | 0.17 | Off | 22 | 0.851 | 0.31 | 5.57 | 20 |
| T02 04 | 3 | 0.15 | 0.18 | Off | 21 | 0.884 | 0.31 | 5.64 | 20 |
| T02 04 | 4 | 0.15 | 0.19 | Off | 21 | 0.886 | 0.31 | 5.58 | 21 |
| T02 06 | 0 | 0.47 | 0.70 | On | 26 | 0.855 | 0.26 | 5.15 | 18 |
| T02 06 | 1 | 0.44 | 0.68 | On | 26 | 0.853 | 0.27 | 5.26 | 18 |
| T02 06 | 2 | 0.44 | 0.69 | On | 26 | 0.855 | 0.25 | 5.16 | 18 |
| T02 06 | 3 | 0.44 | 0.69 | On | 26 | 0.857 | 0.25 | 5.20 | 18 |
| T02 06 | 4 | 0.47 | 0.69 | On | 26 | 0.858 | 0.25 | 5.14 | 17 |
| XCL08 04 | 0 | 0.07 | 0.18 | Off | 17 | 0.873 | 0.34 | 6.15 | 17 |
| XCL08 04 | 1 | 0.07 | 0.18 | Off | 17 | 0.869 | 0.34 | 6.09 | 17 |
| XCL08 04 | 2 | 0.07 | 0.19 | Off | 17 | 0.864 | 0.34 | 6.06 | 16 |

All residual counts are out of 205 points. Maximum residuals of 5–6 % persist for every spectrum; where they occur was not examined in this session.

> **Superseded in part (§8.6):** the lambda values and peak lists of this table were produced with the bench's `lsq_linear` solver and a 13-value grid; at small lambda that solver did not converge, so those optima are not reliable.

### 5.2 DRT (non-negative GCV, 13 $\lambda$ values $10^{-6}\ldots1$, $\tau = 1/(2\pi f)$ grid, $C_0$ per §5.1)

The first three peaks by increasing $\tau$ (prominence ≥ 1 % of the maximum). `*` = within half a decade of $f_{\max}$ (§3.3). $t_{\text{DRT}}$ was 1.39–2.11 s per spectrum.

| Spectrum | # | $\lambda_{\text{opt}}$ | Peaks: $\tau$ (s) / $f_c$ (Hz) |
| :--- | :-: | :-: | :--- |
| ZQ6 02 | 0 | 3.2e-05 | 2.9e-08 / 5.4e+06*, 6.3e-07 / 2.5e+05, 5.0e-03 / 3.2e+01 |
| ZQ6 04 | 0 | 3.2e-06 | 2.6e-08 / 6.2e+06*, 6.7e-07 / 2.4e+05, 3.9e-06 / 4.1e+04 |
| ZQ6 04 | 1 | 1.0e-05 | 2.7e-08 / 5.8e+06*, 6.7e-07 / 2.4e+05, 4.1e-06 / 3.8e+04 |
| ZQ6 04 | 2 | 3.2e-06 | 2.6e-08 / 6.2e+06*, 6.3e-07 / 2.5e+05, 3.9e-06 / 4.1e+04 |
| ZQ6 04 | 3 | 1.0e-05 | 2.7e-08 / 5.8e+06*, 6.7e-07 / 2.4e+05, 5.0e-06 / 3.2e+04 |
| ZQ6 06 | 0 | 1.0e-06 | 5.3e-03 / 3.0e+01, 2.1e-02 / 7.6e+00, 9.5e-02 / 1.7e+00 |
| ZQ6 06 | 1 | 1.0e-06 | 5.9e-07 / 2.7e+05, 4.7e-03 / 3.4e+01, 2.1e-02 / 7.6e+00 |
| ZQ6 06 | 2 | 3.2e-06 | 2.6e-08 / 6.2e+06*, 6.3e-07 / 2.5e+05, 1.5e-02 / 1.0e+01 |
| T02 02 | 0 | 3.2e-06 | 2.6e-08 / 6.2e+06*, 2.2e-03 / 7.2e+01, 1.1e-02 / 1.4e+01 |
| T02 04 | 0 | 3.2e-05 | 2.9e-08 / 5.4e+06*, 6.7e-07 / 2.4e+05, 8.2e-03 / 1.9e+01 |
| T02 04 | 1 | 1.0e-06 | 2.4e-08 / 6.6e+06*, 4.9e-07 / 3.2e+05, 2.7e-06 / 6.0e+04 |
| T02 04 | 2 | 3.2e-05 | 2.9e-08 / 5.4e+06*, 8.1e-07 / 2.0e+05, 4.4e-06 / 3.6e+04 |
| T02 04 | 3 | 3.2e-05 | 2.9e-08 / 5.4e+06*, 9.2e-07 / 1.7e+05, 6.0e-06 / 2.6e+04 |
| T02 04 | 4 | 3.2e-05 | 2.9e-08 / 5.4e+06*, 8.6e-07 / 1.8e+05, 5.0e-06 / 3.2e+04 |
| T02 06 | 0 | 1.0e-06 | 2.4e-08 / 6.6e+06*, 5.6e-07 / 2.9e+05, 3.0e-06 / 5.2e+04 |
| T02 06 | 1 | 1.0e-06 | 2.4e-08 / 6.6e+06*, 5.9e-07 / 2.7e+05, 9.6e-05 / 1.7e+03 |
| T02 06 | 2 | 1.0e-06 | 2.4e-08 / 6.6e+06*, 5.6e-07 / 2.9e+05, 2.8e-06 / 5.6e+04 |
| T02 06 | 3 | 1.0e-06 | 2.4e-08 / 6.6e+06*, 5.6e-07 / 2.9e+05, 3.0e-06 / 5.2e+04 |
| T02 06 | 4 | 1.0e-06 | 2.4e-08 / 6.6e+06*, 5.6e-07 / 2.9e+05, 2.8e-06 / 5.6e+04 |
| XCL08 04 | 0 | 1.0e-04 | 2.9e-08 / 5.4e+06*, 3.0e-06 / 5.2e+04, 2.3e-05 / 7.1e+03 |
| XCL08 04 | 1 | 3.2e-05 | 2.7e-08 / 5.8e+06*, 2.8e-06 / 5.6e+04, 1.5e-05 / 1.0e+04 |
| XCL08 04 | 2 | 1.0e-04 | 2.9e-08 / 5.4e+06*, 3.4e-06 / 4.6e+04, 3.3e-02 / 4.9e+00 |

$\lambda_{\text{opt}}$ is the minimum-GCV value of a coarse grid and differs by up to a factor of 30 between spectra of the same cell state; DRT peak positions below ~10 µs should be read with that in mind. The "Same Lambda" mode (§3.4) is the recommended way to compare spectra.

*Note: $E_{\text{dc}} \approx -0.54\,\text{V}$ for discharged states represents true potential vs Li-In reference electrode (cells cycle from $-0.6\,\text{V}$ to $+2.4\,\text{V}$ vs Li-In).*

---

## 6. Literature References and Disclosures (Rule 15)

1. **Schönleber, M., Klotz, D., & Ivers-Tiffée, E. (2014)**: *"A Method for Improving the Robustness of linear Kramers-Kronig Validity Tests"*, Electrochimica Acta 131, 20–27. [**Cited from memory**; the $\mu \ge c$ metric, series $C_0$ and $L_0$ are implemented from this description. The $M$ rule used here (§2.2) deviates from the "stop at first $\mu < c$" reading and is justified only by the experiments in §7.1.]
2. **Wan, T. H., Saccoccio, M., Chen, C., & Ciucci, F. (2015)**: *"Influence of the Discretization Methods on the Distribution of Relaxation Times Deconvolution: Implementing Radial Basis Functions with Tikhonov Regularization"*, Electrochimica Acta 184, 483–499. [**Cited from memory**; analytical Gaussian kernels $g_I, g_{II}$ and derivative matrix $M_2$.]
3. **Boukamp, B. A. (1995)**: *"A Linear Kronig-Kramers Transform Test for Immittance Data Validation"*, J. Electrochem. Soc. 142(6), 1885–1894. [**Cited from memory**.]
4. **pyimpspec (licence note)**: pyimpspec 5.2.0 is **GPL-3.0-or-later**. Kabal implements Lin-KK and DRT **from the original papers only**; no pyimpspec code is copied, translated or adapted, and pyimpspec is not a dependency. It was used only as an external numerical reference in a separate throwaway environment. The cross-engine agreement figures (≈ 0.3 % on synthetic data, 1.7 % on ZQ6, 20.7 % for ZQ6 `02_PEIS` at $\lambda = 10^{-5}$ without $C_0$) come from the previous session's scratch scripts (`scratch/kk_round2.py`, `scratch/drt_round2.py`); those scripts were read in this session but **not re-run**, and pyimpspec was not run in this session. They were obtained with the $\tau = 1/f$ grid; they have not been repeated for the $\tau = 1/(2\pi f)$ grid.
5. **Local files read or run in this session**:
   - [`tools/bench_eis.py`](file:///C:/Users/ronal/proyectos/kabal/tools/bench_eis.py) (run; changed in this commit)
   - `scratch/kk_round2.py`, `scratch/drt_round2.py`, `scratch/export_eis_arrays.py` (read only)
   - `scratch/kk_round3.py`, `kk_round3b.py`, `kk_round3c.py`, `cap_features.py`, `tau_conv.py`, `hf_peaks.py` (written and run this session; `scratch/` is gitignored, so these sweeps are not versioned — the benchmark tool asserts the synthetic ones, §7.1)
   - `tests/data/local_mpr/**/*PEIS*.mpr` (22 spectra, ZQ6 / T02 / XCL08), via `parse_biologic_mpr`; `scratch/jj6_eis_arrays.npz` (ZQ6 `02`/`04`/`06` spectrum #0 only)

---

## 7. Investigation Record (Round 3)

All numbers below were computed in this session unless marked otherwise.

### 7.1 $M$ rule: A (stop at first $\mu < c$) vs B (largest $M \le 40$ with $\mu \ge c$)
Synthetic circuits from `generate_synthetic_circuit`, 71 points, $10^{-2}$–$10^{5}$ Hz, $C_0$ Off, $L_0$ on, `complex`, $c = 0.85$. Mean residual in %.

| Case | A: $M$ | A: mean % | B: $M$ | B: mean % |
| :--- | :-: | :-: | :-: | :-: |
| 2-RC clean | 7 | 12.347 | 40 | 0.0001 |
| 3-RC clean | 12 | 2.801 | 31 | 0.0007 |
| 3-RC + 0.5 % noise (`default_rng(42)`) | 12 | 2.886 | 12 | 2.886 |

Expected mean $|\Delta|$ for pure 0.5 % noise (per component $\sigma = 0.5\%/\sqrt2$): 0.443 %.

Noise robustness of B, 10 seeds (`default_rng(0..9)`):

| Grid | $c$ | Median mean % | Max mean % | $M$ range |
| :-: | :-: | :-: | :-: | :-: |
| 71 pts | 0.85 | 0.423 | 2.883 | 12–21 |
| 71 pts | 0.75 | 0.402 | 0.450 | 21–25 |
| 71 pts | 0.65 | 0.402 | 0.446 | 22–28 |
| 141 pts | 0.85 | 0.423 | 2.869 | 12–21 |
| 141 pts | 0.75 | 0.426 | 0.447 | 21–25 |
| 205 pts | 0.85 | 0.433 | 2.859 | 12–21 |
| 205 pts | 0.75 | 0.437 | 0.477 | 21–27 |

At $c = 0.85$ one seed per grid ends at $M = 12$ with a 2.86–2.88 % mean residual (non-monotone $\mu(M)$; for the seed-42 case of the table above: $\mu$ = 0.88 at $M = 12$, 0.82 at 14, 0.80 at 18). The benchmark tool asserts "at least 8 of 10 seeds below 0.6 %".

Real data, ZQ6 spectrum #0 with the $C_0$ choice of §5.1: B gives $M$ = 24 / 21 / 25 for `02` / `04` / `06`, identical to the $M$ of the previous revision of §5 (rule A) for those three spectra. With $C_0$ forced Off, ZQ6 `02` is poorly fitted with either $c$ ($c = 0.85$: $M$ = 14, mean 2.95 %; $c = 0.75$: $M$ = 17, mean 2.62 %) — the tail case.

### 7.2 Drift detection with B ($c = 0.85$)
Linear real-part drift added below 0.1 Hz to the 3-RC circuit.

| Fit | Drift (Ω) | $M$ | LF max % | HF max % |
| :-: | :-: | :-: | :-: | :-: |
| complex | 40 | 10 | 7.88 | 12.88 |
| complex | 10 | 11 | 2.18 | 1.89 |
| imag | 40 | 31 | 18.84 | 0.41 |
| imag | 10 | 31 | 5.48 | 0.13 |

LF = below 0.1 Hz, HF = above. Only `imag` localises the drift. The benchmark tool asserts the `imag` case (LF > 15 %, HF < 1 %).

### 7.3 Auto $C_0$ — see §2.4 and §5.1
Unconditional gain $g$ of adding $C_0$: tail spectra 0.48–0.90, real-axis spectra 0.06–0.19. Old rule (gain above 15 %): the table of the previous revision of §5 shows On for ZQ6 04 #1–#3, T02 04 #1–#4 and XCL08 04 #0–#2 (10 of the 12 real-axis spectra) and Off for ZQ6 04 #0 and T02 04 #0, which matches the gains above ($g$ = 0.13 and 0.06 vs 0.15–0.19). That is the inconsistency within ZQ6 `04_PEIS`.

### 7.4 ZQ6 high-frequency behaviour, both grids (fixed $\lambda = 10^{-5}$, $C_0$ per Auto)

| Spectrum | $L_0$ (H), $1/f$ | $L_0$ (H), $1/2\pi f$ | Peaks with $\tau < 10^{-6}$ s, $1/2\pi f$ grid (s) | Peak at $\tau \approx 1.5\times10^{-7}$ s ($1/f$ / $1/2\pi f$) |
| :--- | :-: | :-: | :--- | :-: |
| 02 #0 | 2.9e-56 | 4.6e-07 | 3.2e-08\*, 6.2e-08\* | no / no |
| 04 #0 | 1.2e-69 | 2.1e-07 | 2.9e-08\*, 6.6e-08\*, 1.6e-07, 3.8e-07, 8.9e-07 | yes / yes |
| 04 #1 | 3.9e-11 | 3.8e-08 | 2.7e-08\*, 6.7e-07 | yes / no |
| 04 #2 | 1.8e-59 | 1.5e-07 | 2.9e-08\*, 6.6e-08\*, 1.6e-07, 3.8e-07, 9.2e-07 | no / yes |
| 04 #3 | 1.4e-49 | 3.3e-08 | 2.7e-08\*, 6.7e-07 | yes / no |
| 06 #0 | 1.4e-47 | 5.6e-08 | 2.7e-08\* | no / no |
| 06 #1 | 4.9e-54 | 4.3e-08 | 2.7e-08\*, 6.3e-07 | no / no |
| 06 #2 | 1.3e-63 | 4.5e-08 | 2.7e-08\*, 6.5e-07 | no / no |

`*` = within half a decade of $f_{\max}$ = 7 MHz. Peak list includes peaks with prominence ≥ 1 % of the maximum.

### 7.6 Candidate defaults: A = ($c$ 0.85, `complex`) vs B = ($c$ 0.75, `imag`)
Both with $C_0$ Auto (decided with the same fit type), $M \le 40$, 205 points per spectrum. Synthetic drift (3-RC, 71 points) under B: 40 Ω → LF max 18.84 %, HF max 0.405 % ($M$ = 37); 10 Ω → LF 5.48 %, HF 0.131 %. The drift condition holds; the real-data table below shows the other condition does not.

| Spectrum | # | A: C0 | A: $M$ | A: mean % | A: >1 % | B: C0 | B: $M$ | B: mean % | B: >1 % |
| :--- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| ZQ6 02 | 0 | On | 24 | 0.294 | 18 | On | 34 | 1.206 | 43 |
| ZQ6 04 | 0 | Off | 21 | 0.312 | 18 | Off | 25 | 1.261 | 31 |
| ZQ6 04 | 1 | Off | 21 | 0.303 | 17 | Off | 26 | 1.157 | 30 |
| ZQ6 04 | 2 | Off | 21 | 0.303 | 18 | Off | 26 | 1.180 | 31 |
| ZQ6 04 | 3 | Off | 21 | 0.300 | 17 | Off | 26 | 1.178 | 31 |
| ZQ6 06 | 0 | On | 25 | 0.346 | 18 | **Off** | 23 | 1.484 | 76 |
| ZQ6 06 | 1 | On | 25 | 0.329 | 17 | **Off** | 22 | 1.506 | 76 |
| ZQ6 06 | 2 | On | 24 | 0.340 | 17 | **Off** | 21 | 1.617 | 87 |
| T02 02 | 0 | On | 26 | 0.267 | 18 | On | 36 | 0.982 | 37 |
| T02 04 | 0 | Off | 22 | 0.306 | 21 | Off | 26 | 1.094 | 26 |
| T02 04 | 1 | Off | 22 | 0.301 | 20 | Off | 26 | 1.032 | 27 |
| T02 04 | 2 | Off | 22 | 0.308 | 20 | Off | 26 | 1.092 | 28 |
| T02 04 | 3 | Off | 21 | 0.314 | 20 | Off | 26 | 1.075 | 28 |
| T02 04 | 4 | Off | 21 | 0.312 | 21 | Off | 26 | 1.078 | 28 |
| T02 06 | 0 | On | 26 | 0.264 | 18 | On | 34 | 0.848 | 28 |
| T02 06 | 1 | On | 26 | 0.266 | 18 | On | 33 | 0.894 | 26 |
| T02 06 | 2 | On | 26 | 0.253 | 18 | On | 34 | 0.943 | 28 |
| T02 06 | 3 | On | 26 | 0.251 | 18 | On | 35 | 0.935 | 33 |
| T02 06 | 4 | On | 26 | 0.255 | 17 | On | 35 | 0.870 | 32 |
| XCL08 04 | 0 | Off | 17 | 0.341 | 17 | Off | 8 | 1.262 | 71 |
| XCL08 04 | 1 | Off | 17 | 0.340 | 17 | Off | 7 | 1.312 | 84 |
| XCL08 04 | 2 | Off | 17 | 0.344 | 16 | Off | 7 | 1.304 | 83 |

Under B the maximum residual is 12.1–22.1 % (A: 4.9–6.2 %), and $M$ drops to 7–8 for XCL08 `04_PEIS`. The `imag` fit is a stricter consistency test (the real part is predicted from the imaginary part), so higher residuals may reflect genuine KK inconsistency, but that was not established. Earlier fixed-$C_0$ runs of $c = 0.75$ with `complex` on ZQ6 `02`/`04`/`06` spectrum #0 gave mean residuals comparable to $c = 0.85$ (0.285 / 0.261 / 0.337 % vs 0.294 / 0.270 / 0.346 %, $C_0$ On); $c$ alone was not tested on all 22 spectra.

### 7.5 Why $\tau = 1/(2\pi f)$ and not $1/f$
Same spectrum, same $\lambda$, same $C_0$ choice, only the node grid differs (ZQ6 `04_PEIS` #0, $\lambda = 3.2\times10^{-6}$, $C_0$ Off):

| Grid | $\tau$ range (s) | $R_\infty$ (Ω) | $L_0$ (H) | Highest-$f_c$ peak |
| :-: | :-: | :-: | :-: | :-: |
| $1/f$ | 1.43e-07 – 20 | 56.1 | 6.3e-52 | $f_c$ = 3.7e+04 Hz (τ = 4.3e-06 s) |
| $1/(2\pi f)$ | 2.27e-08 – 3.18 | 48.5 | 7.2e-08 | $f_c$ = 6.2e+06 Hz (τ = 2.6e-08 s) |

With $\tau = 1/f$ the highest characteristic frequency the grid can represent is $f_{\max}/2\pi$ ≈ 1.1 MHz, although the data extend to 7 MHz; in this spectrum $R_\infty$ is 7.6 Ω higher with the $1/f$ grid. The same pattern (a peak at $f_c$ ≈ 5–6 MHz only with the $1/(2\pi f)$ grid, and $R_\infty$ higher by 4.9–25.7 Ω with $1/f$) is seen in ZQ6 `02`, ZQ6 `06` and XCL08 `04` (spectrum #0 each) at the $\lambda$ set in `scratch/tau_conv.py` ($10^{-5}$ for these three). Whether the extra $R_\infty$ is the cause is not established. Consequently the earlier benchmark table (previous revision of §5) and the pyimpspec comparison, both on $\tau = 1/f$, are superseded for peak positions.

---

## 8. Phase 9b.1 Implementation Record

Implemented from the papers and from `tools/bench_eis.py`; no pyimpspec code is used. All behaviour below was checked by the tests named in brackets.

### 8.1 Modules
| Layer | Module | Role |
| :--- | :--- | :--- |
| Core | `core/analysis/lin_kk.py`, `drt.py`, `engine.py` | Native Lin-KK and TR-RBF DRT; Kabal-owned `run_kk` / `run_drt` with a backend registry (`"native"`). Input always from `get_eis_points` via `engine.spectrum_arrays`. [`test_eis_engine.py`] |
| Storage | `storage/eis_analysis.py` | KK on read (memoised), KK exclusion, DRT cache, same-lambda logic. [`test_eis_analysis_service.py`] |
| Storage | `storage/schema.py` (v8), `eis_export.py` | `drt_results`, migration with backup; CSV exports. [`test_drt_storage.py`, `test_eis_export.py`] |
| UI | `ui/kk_panel.py`, `eis_analysis_plots.py`, `drt_card.py`, `compare_drt.py` | KK view and options, DRT figures, DRT card, Compare overlay. [`test_kk_ui.py`, `test_drt_ui.py`, `test_compare_drt.py`, `test_visual_drt.py`] |

The engine reproduces the benchmark tool on the same arrays: Lin-KK residuals identical, DRT solution within 1e-5 of its maximum at a fixed lambda (the kernel integrals use a dense trapezoid rule instead of per-element `quad`; building the system for one 205-point spectrum took 41 ms, the old assembly was not timed separately).

### 8.2 Choices that are assumptions (to be confirmed)
- **mGCV and rGCV constants**: `MGCV_PHI = 2.0` and `RGCV_RHO = 0.3` in `core/analysis/drt.py` are **[ASSUMPTION]** values (the references are cited from memory). GCV uses the hat matrix of the active (non-zero) parameters. The lambda grid has 13 log-spaced values from 1e-6 to 1; an optimum on the first or last value is shown as `NOT FOUND (boundary)` and the boundary solution is plotted. Review check: the public pyimpspec documentation (user guide and DRT API reference, 5.2.0; source code not read) states **no** value for phi, rho or any mGCV/rGCV constant (it only lists gcv, mgcv, 
gcv, 
e-im, lc as options, with mgcv as its default method and 1e-3 as the initial lambda). The original paper was not read in this review. The constants therefore stay documented assumptions; the UI tooltip and the CSV header (lambda_criterion_constants) say ssumed default.
- **Same lambda**: median of the per-spectrum optima found inside the grid (all optima if none was found inside).
- **Peaks** are derived on read (prominence 1 % of the maximum); user renaming of peaks is not implemented.
- **Persistence**: only the KK threshold is stored (`app_meta`, key `eis_kk_threshold_pct`). Fit type, $c$, $C_0$ mode and the exclusion toggle are session state of the card. The DRT cache key hashes the exact arrays analysed, so changing any of them is a cache miss, never a stale result.
- **Compare**: the DRT overlay is a dashboard card (not in One-plot mode); its KK exclusion toggle is its own checkbox and the threshold is the project's.
- **Exports**: DRT: one spectrum gives a `.csv` with a `#` parameter header, several a `.zip`. Spectrum (DRTtools format): always a `.zip` holding, per spectrum, a plain csv (one header row `freq_Hz,Z'_Ohm,Z''_Ohm`, numeric columns, no comment lines) and a sidecar `<name>_meta.txt` with the sign convention, source file + sha256 and the exclusions. DRTtools import of this file was **not tested**.

### 8.3 Not done / limits
- TR-NNLS is not implemented (TR-RBF only).
- The KK options panel is in the EIS card; the expanded EIS side panel only gained the `KK` plot type.
- The KK threshold, exclusion and C0 decisions use the first 22 local spectra for calibration only (§2.4); no other data was tested.
- Measured cost on one ZQ6 spectrum (205 points): DRT with lambda search and sensitivity curves about 2 s (background task with busy overlay); Lin-KK with the full M scan 25-60 ms.

### 8.4 Finding on the M rule with a perfectly clean single RC
The review claim that the scan stops at the end of the first block of `mu >= c` is not what the code does: neither `lin_kk.py` nor `tools/bench_eis.py` contains a `break`, and both evaluate every `M` in 5..40 and keep the largest with `mu >= c` (a regression test recomputes this independently for single RC, 2-RC and 3-RC). For the noise-free single RC (51 points, 1 Hz - 100 kHz) `mu` is 0.94, 0.80, 0.91, 0.70, 0.88 at `M` = 5, 6, 7, 8, 9 and stays below 0.85 for every `M` from 10 to 40 (0.85 at `M` = 11 is just under the threshold), so `M` = 9 *is* the largest admissible value: mean residual 0.61 %, maximum 1.41 %, 12 points above 1 %. 2-RC: `M` = 40, maximum 0.0002 %; 3-RC: `M` = 31, maximum 0.0021 %, none above 1 %. At the default 1 % threshold the single RC therefore shows hollow points although it is exactly Kramers-Kronig consistent. This follows from the behaviour of `mu` (alternating with `M` and falling when one time constant is spread over many elements), not from the scan; changing it needs a different selection criterion, which is an open decision.

### 8.5 Visual evidence (Phase 9b.1)
`tests/test_visual_drt.py` reads the DOM and Plotly layout of the running app and saves `test-artifacts/kk_view.png`, `kk_options.png`, `drt_card.png`, `drt_expanded.png`, `drt_compare.png`. Defects found by looking at those images and fixed: an outside-top legend overlapped the f_c axis (now placed below the plot), the first f_c axis was a separate reversed log axis that cannot follow a zoom of the tau axis (by construction; not observed failing) and was replaced by an overlay axis with `matches` and explicit f_c ticks, checked by a real zoom in the browser, and the expanded DRT view still showed the cycling and EIS side-panel boxes because their inline `display: flex` overrode `visible=False`.

### 8.6 Lambda selection study (ZQ6 `04_PEIS` #0 and #1, 41 values over 1e-8 ... 1e2)
Arrays as stored in the project (`get_eis_points`), C0 Off (Auto), scratch scripts `lambda_study*.py` (not versioned).

**Cause of the zig-zag and of the "marker not at the minimum".**
- The plotted GCV zig-zagged because the solver did not converge: with `lsq_linear` (trf) the objective was worse than the exact non-negative solution at 13 (#0) and 12 (#1) of the 41 lambdas, up to 1330x / 885x worse. The dof estimator was not the cause: replacing the active-set dof by the unconstrained ridge dof left the roughness unchanged (1.72 decades per grid step, 3 local minima for #0).
- The solver is now exact (`scipy.optimize.nnls`, Lawson-Hanson; `bvls` fallback) and about 20x faster per solve (10-13 ms against 189-269 ms). One DRT run with the 41-value grid, sensitivity curves included, took about 1 s per spectrum (it was about 2 s with 13 values).
- The orange marker was never computed from the plotted values: it is the lambda *in use*, which for several spectra is the median of the optima (same-lambda mode). The criterion plot now also marks the spectrum's own minimum (green ring) when the two differ.

**Criteria with exact solves** (smoothness = largest step of log10 of the curve between neighbouring grid values):
| Criterion | #0 minimum / maximum at | #0 smooth, local minima | #1 minimum at |
| :--- | :-: | :-: | :-: |
| GCV, active-set dof (implemented) | 1.8e-08 (interior) | yes (0.09), 1 | 3.2e-08 (interior) |
| GCV, residual of the NNLS solution, ridge dof | 3.2e-08 (interior) | yes (0.09), 1 | 3.2e-08 (interior) |
| GCV, ridge residual and ridge dof | 1.0e-08 (grid boundary) | yes (0.09), 0 | 1.0e-08 (boundary) |
| mGCV / rGCV (NNLS residual, ridge dof) | 3.2e-08 (interior) | yes (0.09), 1 | 3.2e-08 (interior) |
| Re-Im cross-validation (baselines fixed from the full fit) | 1.0e-08 (grid boundary) | yes (0.09), 1 | 1.0e-08 (boundary) |
| L-curve curvature, NNLS solutions | 1.8e-08 | no (2.4), 5 extrema | 1.8e-08 (4 extrema) |
| L-curve curvature, ridge solutions | 1.0e+00 | no (0.75), 2 extrema | 1.0e+00 |

Facts: with exact solves every GCV-family curve is smooth and increases monotonically over the whole range after a very shallow minimum at 1e-8 ... 3e-8 (e.g. #0 GCV 0.145 at 1e-8, 0.172 at 1e-6, 0.279 at 1e-4, 2.2 at 1). Re-Im CV has its minimum on the grid boundary, the L-curve is rough, so neither is usable. After the change GCV, mGCV, rGCV give lambda = 1.8e-8 (#0) and 3.2e-8 (#1); the L-curve gives 1.8e-8 for both.
What that lambda means for the result (#0, exact solves): 11 peaks at lambda <= 1e-7 and 3.2e-6, 9 at 1e-6, 8 at 1e-5, 6 at 1e-4, 5 at 1e-3, 4 at 1e-2, 3 at 1e-1; relative residual rms 0.82 % at 1e-8, 0.90 % at 1e-5, 1.49 % at 1e-1.

**Proposal (to be decided).** Keep GCV (active-set dof) as the default: it is the only criterion that is both smooth and has an interior minimum for both spectra, and the three GCV variants agree. But its optimum is extremely weak regularisation, the minimum is shallow, and the number of peaks changes from 11 to 3 across the range, so peaks must be read together with the sensitivity curves, and "Same lambda" is the safer way to compare spectra. If a stronger default smoothing is wanted, that is a choice (for example lambda = 1e-5) rather than a result of any of these criteria.

### 8.7 UI feedback round (A-K)
- **A** Solver and lambda grid: §8.6. Engine version 1.1; cached results of 1.0 are not reused (the engine version is part of the cache key).
- **B** Sensitivity curves: neutral grey, one legend entry each (`λ/10 (less smoothing)` dashed, `λ×10 (more smoothing)` dotted), tooltip "Where all three curves agree the peak is robust; where they diverge, do not interpret."
- **C** Manual lambda: a numeric field is shown for `Manual` (scientific notation accepted, e.g. `3e-5`).
- **D** Curves, axis ranges and legend are built from the spectra currently shown (selection All / One / Pick) only.
- **E** Spectrum labels: `Before cycling` / `After discharge N` / `After charge N` + ` · E V`, from the last completed constant-current half-cycle (`half_cycle_end_times`, `core/analysis/eis.py`); used by the EIS card, the DRT card and Compare. Without half-cycle information the old `After cycle N` rule is the fallback (synthetic experiments without a timeseries).
- **F** Layout: the plots region had an implicit minimum width (1310 px at a 1280 px viewport) because a Bokeh `Row` takes the sum of its fixed-width children as `min-width`; the region, grid and control rows now have `min-width: 0`. Square plots (Nyquist, DRT) are `min(card width, visible region height)` (CSS container units on the plots region) and follow the Library open/close.
- **G** EIS card: one wrapping row `[Nyquist | Bode | KK] [All | One | Pick...] [Markers] [⚙ Options] [Expand]`; Options holds Area, Equal axes, Exclude Z′ < 0, Max Z′, Label on, Save defaults and the Lin-KK options. The Nyquist legend is always inside the plot (`choose_legend_placement(inside_only=True)`: the corner covering the fewest points when none is free).
- **H** The expanded DRT view has the All / One / Pick selector (it drives the card; changing it in the expanded view computes if needed).
- **I** The top axis title has a taller top margin and a standoff so the Plotly mode bar does not cover it.
- **J** The DRT card has the KK threshold selector, the Exclude toggle (one shared state with the EIS card options), `N of M points used` and a `view residuals` link; changing threshold or exclusion recomputes the DRT when it has been computed (cached per input hash). The expanded view shows the KK residual plot next to the DRT plot.
- **K** `GEMINI.md` rule 21.
Visual evidence (all read from the DOM / figure by `tests/test_visual_drt.py`; images in `test-artifacts/`): `layout_1280_library_open.png`, `layout_1280_library_closed.png`, `layout_1903_library_open.png`, `layout_1903_library_closed.png`, `eis_controls_1903.png`, `eis_controls_1280.png`, `drt_criterion.png`, `drt_expanded_kk.png`.

### 8.8 Item-A follow-up: grid to 1e-10 and "GCV + tolerance" (ZQ6 `04_PEIS` #0 and #1)

Computed by `scratch/lambda_study4.py` (exact NNLS solves, 49 values over 1e-10 ... 1e2, 4 per decade; 1.2-1.3 s per spectrum, C0 off for both).

- GCV is a plateau at small lambda: from 1e-10 to about 3e-8 it stays within 0.6 % of its minimum on both spectra. The argmin is therefore poorly determined: 1.8e-8 on #0 and 5.6e-10 on #1, a factor of 30 apart for a GCV difference below 0.6 %. With the 1e-8 lower bound of the previous grid, #1 would have had its optimum on or near the boundary.
- Rule "GCV + tolerance": take the largest lambda of the contiguous run above the GCV minimum whose GCV is at most (1 + tol) times the minimum (`GCV_TOLERANCE = 0.05`).

| tol | lambda #0 | lambda #1 | peaks #0 / #1 |
|---|---|---|---|
| 0 (GCV minimum) | 1.8e-8 | 5.6e-10 | 11 / 12 |
| 2 % | 5.6e-8 | 3.2e-8 | 11 / 10 |
| 5 % | 1.0e-7 | 5.6e-8 | 11 / 10 |
| 10 % | 1.8e-7 | 1.8e-7 | 11 / 11 |
| 25 % | 1.8e-6 | 1.0e-6 | 10 / 10 |

- With the tolerance the two spectra get lambdas within a factor 2 (5 %) instead of 30, and the GCV loss is at most 5 %.
- Peak comparison at GCV + 5 %: #0 has f_c of about 2.7e5, 4.6e4, 1.1e4, 3.1e3, 1.1e3, 272, 73, 20, 5.5, 1.6 and 0.40 Hz; #1 has 2.9e5, 4.4e4, 9.3e3, 1.2e3, 299, 70, 18, 5.0, 1.4 and 0.38 Hz. The slow peaks (below about 20 Hz) agree between the two spectra within about 10 % in f_c; the bands between 1e2 and 3e3 Hz are split differently (#0 P4 at 3.1e3 Hz is absent in #1). At 10 % the last peak sits at 0.05 Hz and is flagged "near measurement limit"; at 25 % a peak at 6e6 Hz (above the measured f_max) appears and is flagged. No physical meaning is attached to any peak.
- Both spectra show 10-11 peaks spread over six decades, i.e. a nearly continuous distribution; the sensitivity curves (lambda/10, x10) remain the way to judge which peaks are stable.
- Implementation: `LAMBDA_MIN = 1e-10`, `DEFAULT_N_LAMBDAS = 49`, criterion `gcvtol` ("GCV + tol") in the lambda selector, engine version 1.2 (old cached results are not reused). The criterion plot marks the GCV minimum, the lambda in use and a dashed line at min + 5 %. The default criterion stays GCV; GCV + tol is offered as a selectable option. Proposal: make it the default once confirmed.

### 8.9a Pointer
The second UI feedback round (labels, sensitivity, λ in use, λ not found) is recorded in §8.10 at the end of this file.

### 8.9 Decisions on 9ca473d: default GCV + 10 % and the peak robustness flag

Decisions (user): the default lambda criterion is "GCV + tolerance" with a tolerance of 10 % (`GCV_TOLERANCE = 0.10`); plain GCV, mGCV, rGCV, L-curve and manual stay as options. Engine version 1.3.

Robustness flag (`mark_robust`, derived on read from the stored dense curves, so no schema change): a peak is robust when, in BOTH the lambda/10 and the lambda*10 solution, a peak exists within +-0.25 decade of its tau (`ROBUST_TAU_DECADES = 0.25`) and the R of that peak is within 30 % of the peak's own R (`ROBUST_R_REL = 0.30`). Both thresholds are documented defaults, not derived values. It states stability against the regularisation only. In the plots robust peaks have solid markers and (single spectrum) labels; non-robust peaks are faded (opacity 0.35), unlabelled and say "unstable" in the hover; the near-limit marker still applies. Peak table in the card: "Robust" column; CSV: each `# peak` line ends with `robust = yes|no` and the header has a `robust_peak_rule` line.

Report (computed by `scratch/robust_report.py`, default engine settings, C0 Auto resolved per spectrum; "fc" in Hz, R in Ohm):

| spectrum | C0 | lambda | peaks total | robust |
|---|---|---|---|---|
| ZQ6 04 #0 | off | 1.8e-7 | 11 | 6 |
| ZQ6 04 #1 | off | 1.8e-7 | 11 | 8 |
| ZQ6 02 #0 | on | 1.0e-8 | 4 | 4 |
| ZQ6 06 #0 | on | 1.0e-8 | 4 | 4 |
| ZQ6 06 #1 | on | 1.0e-10 (not found: GCV minimum on the lower grid boundary) | 13 | 10 |
| ZQ6 06 #2 | on | 1.8e-8 | 7 | 6 |
| T02 06 #0 | on | 3.2e-7 | 11 | 6 |
| T02 06 #1 | on | 5.6e-7 | 10 | 7 |
| T02 06 #2 | on | 3.2e-7 | 12 | 5 |
| T02 06 #3 | on | 1.0e-7 | 12 | 4 |
| T02 06 #4 | on | 5.6e-8 | 8 | 6 |

Robust peaks, tau/f_c/R (tau = 1/(2 pi f_c)):

- ZQ6 04 #0: P1 6.11e-7 s / 2.61e5 Hz / 1.59; P2 3.64e-6 s / 4.37e4 Hz / 1.68; P3 1.49e-5 s / 1.07e4 Hz / 1.54; P8 0.0276 s / 5.77 Hz / 14.1; P9 0.103 s / 1.55 Hz / 21.4; P10 0.402 s / 0.396 Hz / 24.
- ZQ6 04 #1: P1 5.83e-7 s / 2.73e5 Hz / 1.54; P2 3.82e-6 s / 4.17e4 Hz / 1.67; P3 1.8e-5 s / 8.83e3 Hz / 1.76; P4 1.18e-4 s / 1.35e3 Hz / 2.0; P7 0.0074 s / 21.5 Hz / 7.05; P8 0.0276 s / 5.77 Hz / 13.5; P9 0.103 s / 1.55 Hz / 23; P10 0.402 s / 0.396 Hz / 26.4.
- ZQ6 02 #0: P1 5.85e-3 s / 27.2 Hz / 9.99; P2 0.0208 s / 7.65 Hz / 14.6; P3 0.0852 s / 1.87 Hz / 18.3; P4 0.442 s / 0.36 Hz / 40.8.
- ZQ6 06 #0: P1 0.0118 s / 13.4 Hz / 28.6; P2 0.0383 s / 4.15 Hz / 42.7; P3 0.136 s / 1.17 Hz / 69.8; P4 0.559 s / 0.285 Hz / 125.
- ZQ6 06 #1 (lambda on the grid boundary, read with care): P1 5.56e-7 s / 2.86e5 Hz / 2.89; P2 2.88e-6 s / 5.52e4 Hz / 3.81; P6 1.98e-4 s / 803 Hz / 8.1; P7 5.84e-4 s / 272 Hz / 9.56; P8 1.5e-3 s / 106 Hz / 10.8; P9 4.21e-3 s / 37.8 Hz / 15.8; P10 0.0124 s / 12.8 Hz / 21.7; P11 0.0402 s / 3.96 Hz / 31.7; P12 0.136 s / 1.17 Hz / 51; P13 0.559 s / 0.285 Hz / 89.5.
- ZQ6 06 #2: P1 5.83e-7 s / 2.73e5 Hz / 3.0; P2 3.02e-6 s / 5.27e4 Hz / 4.03; P4 9.81e-3 s / 16.2 Hz / 17.7; P5 0.0318 s / 5.01 Hz / 24.8; P6 0.118 s / 1.34 Hz / 38; P7 0.509 s / 0.313 Hz / 63.5.
- T02 06 #0: P2 5.56e-7 s / 2.86e5 Hz / 2.48; P3 2.88e-6 s / 5.52e4 Hz / 4.7; P4 1.42e-5 s / 1.12e4 Hz / 9.77; P9 0.124 s / 1.28 Hz / 21.5; P10 0.485 s / 0.328 Hz / 31.5; P11 2.64 s / 0.0604 Hz / 57.5 (near limit).
- T02 06 #1: P2 5.56e-7 s / 2.86e5 Hz / 2.46; P4 1.03e-4 s / 1.55e3 Hz / 12; P5 4.84e-4 s / 329 Hz / 12.1; P6 2.18e-3 s / 73 Hz / 13.2; P8 0.118 s / 1.34 Hz / 21.1; P9 0.485 s / 0.328 Hz / 30.2; P10 2.52 s / 0.0633 Hz / 53.2 (near limit).
- T02 06 #2: P2 5.3e-7 s / 3.0e5 Hz / 2.47; P3 2.75e-6 s / 5.79e4 Hz / 4.46; P10 0.136 s / 1.17 Hz / 22.3; P11 0.533 s / 0.298 Hz / 30.1; P12 2.64 s / 0.0604 Hz / 50.7 (near limit).
- T02 06 #3: P1 5.3e-7 s / 3.0e5 Hz / 2.34; P10 0.136 s / 1.17 Hz / 23.4; P11 0.533 s / 0.298 Hz / 32.2; P12 2.9 s / 0.0549 Hz / 57.3 (near limit).
- T02 06 #4: P1 5.06e-7 s / 3.15e5 Hz / 2.3; P2 2.5e-6 s / 6.36e4 Hz / 3.96; P4 9.81e-3 s / 16.2 Hz / 20.1; P5 0.0366 s / 4.35 Hz / 23.3; P6 0.13 s / 1.22 Hz / 26.9; P7 0.533 s / 0.298 Hz / 37.

Observations (no physical interpretation attached): on ZQ6 04 #0 and #1 the 10 % tolerance gives the same lambda (1.8e-7) and the same peak count (11); robust peaks appear in both at about 0.4, 1.55 and 5.8 Hz (R within 4 %, 7 % and 10 % of each other) and at the three high-frequency peaks (about 2.7e5, 4.2e4 and 1e4 Hz). The T02 06 spectra share robust peaks near 1.2-1.3 Hz and 0.3 Hz and one flagged near-limit peak at about 0.06 Hz. ZQ6 06 #1 has the GCV minimum on the lower grid boundary, so its flag set is for the least-regularised solution of the grid.

### 8.10 Round 2 fixes (labels, sensitivity, λ in use, λ not found) and test notes

**Half-cycle labels (supersedes the rule in 8.7 E).** A spectrum is labelled by the SIGN of the mean active current (|I| > 1e-9 A, positive = charge) of the last half-cycle that ended before the spectrum start, on the absolute experiment timeline (member time offsets included). Cycle parity and the protocol's first direction are not used. Two defects were found by dumping the ZQ6 timeline (half-cycle, mean current, V at start/end, spectrum times): (1) the DRT path (`_eis_overlay_entries`) used the spectrum time without member offsets, unlike the Nyquist paths (now one helper, `ui/eis_labels.py`, used by Nyquist, Experiment and DRT); (2) a half-cycle's end was its last sample, but the first rest row of the next technique file is attached to the previous half-cycle, so every half-cycle appeared to end after the PEIS that follows it (for ZQ6 the "end" of half-cycle 1 equalled the start of half-cycle 2, 129896 s, while the spectrum is at 128215 s). The end is now the last ACTIVE sample. Cells cycle -0.6 … 2.4 V vs Li-In and start with a discharge (ZQ6: half-cycle 1 has mean current -1.24e-04 A, V from 1.61 to -0.54).

Label table computed by `tests/test_eis_labels_real.py` (spectrum file, index, start time s, label):
- ZQ6: `02_PEIS` #0 57604 Before cycling · 1.62 V; `04_PEIS` #0-#3 (128215, 292119, 459950, 628120) After discharge 1-4 · -0.54 V; `06_PEIS` #0-#2 (210388, 375770, 543751) After charge 1-3 · 1.95 / 1.98 / 2.00 V.
- T02: `02_PEIS` #0 57604 Before cycling · 1.61 V; `04_PEIS` #0-#4 (97758 … 363432) After discharge 1-5 · -0.49 … -0.52 V; `06_PEIS` #0-#4 (129158 … 397320) After charge 1-5 · 1.54 … 1.66 V.
The test also asserts that the median E_dc of the after-discharge spectra is below that of the after-charge spectra. T01 was not part of this check.

**Sensitivity curves** only when one spectrum is shown (the checkbox is disabled otherwise). **λ in use**: the side panel row, the criterion plot title and the card readout come from `lambda_in_use_text`; with a common λ it reads "λ = X (common λ, median of the optima) · own optimum: …" in both places (the previous title used the spectrum's own search while the panel showed the recomputed manual result). **λ NOT FOUND** (optimum on the grid boundary, e.g. ZQ6 06 #1): the DRT view shows "λ criterion found no interior optimum — using boundary value; consider Manual λ" (with the spectrum names when several are shown), the expanded panel has a Warning row, the peak hover of that spectrum carries a warning, and the CSV header has `lambda_found_inside_search_range: false`, `lambda_criterion_status: NOT FOUND …` and a WARNING on each peak line. The status is read from the spectrum's own search, so it is also reported when a common λ is in use.

**Test log (intermittent timeouts).**
- 2026-10-22: `tests/test_visual_drt.py::test_visual_kk_view_and_options` was reported by the user as intermittently exceeding the 60 s pytest-timeout. Not reproduced in this session (it passed in a 5-test group of 72 s); symptom details (which wait timed out) were not captured.
- 2026-10-22: `tests/test_visual_smoke.py::test_visual_smoke_eis_nyquist_and_compare` failed once in a 3-test group with "Expected semicircle tops annotations" (annCount 0, svgCount 0, no texts read from the DOM) and passed when run alone (46 s). Likely the plot had not finished rendering when the DOM was read; not investigated further.
- A group of 5 smoke tests (`..._experiment_view_card_headers_...` … `..._compare_dashboard_native_grid_layout`) exceeded the 90 s command limit and was stopped; the same tests passed in groups of 3.

**Flaky-test follow-up (2026-10-22).** Each test was run 10 times in isolation.
- `test_visual_kk_view_and_options`: 10 of 10 passed (16.5-18 s each). No failure was reproduced, so no cause is known and the test was not changed.
- `test_visual_smoke_eis_nyquist_and_compare`: 10 of 10 passed (35-42 s) before any change; the single earlier failure happened only inside a 3-test group. Likely race: after `select_option("Semicircle tops")` the test waited a fixed 300 ms and then for `body:not(.kabal-busy)`, which is satisfied immediately when the busy overlay has not started yet, so the annotations could be read before the figure was re-drawn (the busy overlay state at the failure was not captured). The wait now polls the figure through the locator until `layout.annotations` is non-empty (`_wait_for_annotations`), after the last selector is set (annotations only appear after "All shown spectra" is chosen; waiting right after the first select timed out in 10 of 10 runs, which is how that was found). After the change: 10 of 10 passed in isolation and the original 3-test group passed. That the race was the cause is an inference, not demonstrated.

### 8.11 Phase 9c: EIS workspace with tabs (user design)

**Experiment view, normal card.** The EIS card shows only the Nyquist plot, the spectrum selection (All / One / Pick... and the stepper), Expand and one status line of two buttons: `KK: N of M pass (t %)` and `DRT: not computed | computed (cached)`. Clicking `KK` or `DRT` opens the workspace on that tab. The separate DRT card is no longer in the Experiment grid.

**Workspace** (`ui/eis_workspace.py`, same full-screen overlay as the other Expands, Esc or Close closes it, own Esc bridge). Tabs `Nyquist | Bode | KK | DRT` above the plot; the last tab is remembered for the session (`view.eis_tab`). Side panel = shared controls (spectra All / One / Pick + stepper, Lin-KK threshold and "Exclude KK-flagged points", Area, Real-size) + the section of the active tab: Nyquist (Equal axes, Exclude Z' < 0, Max Z', Markers, Label on, Save defaults), Bode (none), KK (fit type, c, series C0 with the Auto evidence, KK summary; the residual plot is the tab's plot), DRT (Compute DRT, method, lambda selection with the Manual field, Same lambda, Sensitivity - enabled for one spectrum only -, Peaks, "N of M points used" with a link to the KK tab, criterion plot, details table, exports). The plot is a square of `min(100vw - 360 px, 100vh - 92 px)`.

**One source of truth.** The `ExperimentView` holds the state (`eis_*`, `_kk_panel.opts`, the `DRTCard` results); the card, the workspace and every tab only display and change it. The DRT follows the view's spectrum selection (it no longer has its own); the threshold and exclusion are the single widgets of `KKOptionsPanel.shared_box`.

**Compare.** The Dashboard (with its DRT card) is unchanged. In One plot the selector offers Nyquist, Bode and DRT (same spectrum rule and labels; DRT with one lambda for all spectra); the DRT controls and export buttons move between the Dashboard card and the One-plot DRT card (one owner at a time). KK stays per experiment (Experiment workspace only).

**Findings.** (1) Panel subtracts the default pane margin from a Plotly pane (`width: calc(100% - 20px)`, `height: calc(100% - 10px)`), so the EIS plot was 20 x 10 px smaller than its wrapper right after the first render until a re-render happened; the old layout test only measured after other actions. The EIS, workspace and DRT panes now have `margin=0`. (2) With Equal axes on, Plotly widens one axis to keep 1:1, so a Max Z' zoom whose y range was not matched to the plot-area pixel size did not zoom in the browser (ZQ6). Resolved (review of 9c): `build_nyquist_figure(inner_px=...)` computes BOTH ranges from the measured plot-area size (x = [0, Max Z'], y from the same Ohm per pixel); `ui/plot_probe.py` (`PlotSizeProbe`; event-driven since the cleanup after 9c: Plotly's `plotly_afterplot`, which the app-wide ResizeObserver path triggers through `Plotly.Plots.resize`, plus a ResizeObserver and a MutationObserver on the plot wrapper; it reports only when the size changed and once after the first render; it was a 400 ms poll before) reports `gd._fullLayout._size` of the card plot and of the workspace plot to Python, which redraws with its own figure per surface when the size changes (resize, Library collapse, Real-size). Visual tests assert that the rendered x range ends at Max Z' (+-1 %) with a 1:1 pixel aspect, in the card and in the workspace, at 1280x720 and 1903x960, after the Real-size switch and after the Library collapses. The Compare Nyquist plots still use the estimated size. (3) The EIS card had `flex: 1 1 0` and stretched to the full row once its sibling was gone; it is pinned to half the row (`EIS_CARD_HALF_CSS`), the right half stays empty for the future CV card (DESIGN_BACKLOG.md section 9), asserted at both resolutions.

**Tests.** Unit: `test_drt_ui.py`, `test_kk_ui.py`, `test_eis_ui.py`, `test_compare_drt.py` migrated and extended. Visual (`test_visual_drt.py`): normal card shows only Nyquist plus the status line (1280x720 and 1903x960), status links open the right tab / Esc closes / last tab remembered, per-tab controls inside the panel with the plot size and no scroll (both sizes, PNG per tab `test-artifacts/eis_ws_<tab>[_1280].png`), KK tab, DRT tab, shared state (KK threshold set in the KK tab updates "N of M points used" in the DRT tab and the status line), Compare One plot Nyquist / Bode / DRT, layout with the Library open and closed.

**Intermittent test (2026-10-23).** `tests/test_visual_smoke.py::test_visual_smoke_auto_legend_placement` fails intermittently with `Legend overlaps line curve point at (560, 808)` on a standard Compare Dashboard card (`kabal-dashboard-card kabal-plot-card`, not an EIS or DRT card; the failure message now names the card). Rates measured alone: with the plot-size probe active 3 of 5, then 1 of 10; with the probe's polling disabled 1 of 6, then 2 of 10; one failure in 4 runs of a 4-test group and one in 3 group runs. It passed 3 of 3 alone shortly before. The probe is therefore not the cause; the cause is not found and nothing was changed for it. Logged in DESIGN_BACKLOG.md section 10 as a known intermittent failure to revisit in Phase 10 (Dashboard redesign).
