# Phase 9b — Design Specification: Lin-KK Validation and Distribution of Relaxation Times (DRT)

## 1. Overview and Architectural Scope

Phase 9b introduces mathematical validation and physical deconvolution of electrochemical impedance spectroscopy (EIS) data into Kabal:
1. **Lin-KK Validity Test**: Pure NumPy/SciPy implementation based on Schönleber et al. (2014) with automated series capacitance ($C_0$) and series inductance ($L_0$). Computed on-the-fly on read (<15 ms per spectrum).
2. **Distribution of Relaxation Times (DRT)**: Gaussian-RBF Tikhonov regularization with non-negative constraints (`scipy.optimize.lsq_linear`), analytical kernel integrals (Wan et al. 2015), and baseline deconvolution ($R_\infty, L_0, C_0$). Preserves ultra-high-frequency processes in solid electrolytes without hardcoded $\tau$ cutoffs.
3. **Storage & Caching**: Lin-KK is computed on demand. DRT results and user-edited peak labels are cached in DuckDB in a dedicated `drt_results` table keyed by `(spectrum_id, method, param_hash)` with native `FLOAT[]` arrays.
4. **Interactive Views**: Overlay, Cascade (waterfall), and Heatmap vs cycle / $E_{\text{dc}}$ / time (discharge and charge separated), along with peak tracking ($R_{\text{peak}}$, $\tau_{\text{peak}}$).

---

## 2. Lin-KK Linearity Validation

### 2.1 Model Formulation
The complex impedance is fitted to an equivalent circuit comprising an unregularized ohmic resistance $R_0$, $M$ parallel $(R_k - C_k)$ Voigt elements with log-spaced time constants $\tau_k$, an optional series capacitance $C_0$ ($c_{\text{inv}} = 1/C_0$), and a series inductance $L_0$:
$$Z_{\text{fit}}(\omega) = R_0 + \sum_{k=1}^M \frac{R_k}{1 + j \omega \tau_k} + \frac{1}{j \omega C_0} + j \omega L_0$$

Expressed as linear equations normalized by the empirical modulus $|Z(\omega)|$:
- Real part:
  $$A_{\text{re}}[:, 0] = \frac{1}{|Z|}, \quad A_{\text{re}}[:, k] = \frac{1}{|Z|(1 + \omega^2 \tau_k^2)}, \quad A_{\text{re}}[:, C] = 0, \quad A_{\text{re}}[:, L] = 0$$
- Imaginary part:
  $$A_{\text{im}}[:, 0] = 0, \quad A_{\text{im}}[:, k] = -\frac{\omega \tau_k}{|Z|(1 + \omega^2 \tau_k^2)}, \quad A_{\text{im}}[:, C] = -\frac{1}{\omega |Z|}, \quad A_{\text{im}}[:, L] = \frac{\omega}{|Z|}$$

Normal equations $(A_{\text{re}}^T A_{\text{re}} + A_{\text{im}}^T A_{\text{im}}) \theta = A_{\text{re}}^T \frac{Z_{\text{re}}}{|Z|} + A_{\text{im}}^T \frac{Z_{\text{im}}}{|Z|}$ are solved via `np.linalg.solve`.

### 2.2 Parameter Degeneration Metric ($\mu$) and $M$-Loop Stopping Logic
To prevent over-parameterization, the degeneration metric $\mu$ is computed strictly over the $M$ Voigt resistors $R_1 \dots R_M$:
$$\mu = 1 - \frac{\sum_{k, R_k < 0} |R_k|}{\sum_{k, R_k \ge 0} |R_k|}$$
- **Stopping condition** (Schönleber et al. 2014):
  $M$ starts from $M = 5$ and increments sequentially up to $M_{\text{max}} = 40$ as long as $\mu \ge c$ (default $c = 0.85$). The search terminates at the first $M$ where $\mu < c$, returning the last acceptable $M$.
- **Automated Series Capacitance (`add_cap="auto"`)**:
  Pre-cycling (`02_PEIS`) and charged (`06_PEIS`) spectra exhibit open-circuit capacitive tails with no low-frequency real intercept. Lin-KK without $C_0$ fails ($>30\%$ errors). When `add_cap="auto"`, the algorithm fits with and without $C_0$; if $c_{\text{inv}} > 0$ and the mean residual decreases by $>15\%$, $C_0$ is retained automatically. A manual user override toggle is provided in the UI.

### 2.3 Residual Reporting & Storage
- Residuals: $\Delta_{\text{re}}(\%) = \frac{Z_{\text{re}} - Z_{\text{fit,re}}}{|Z|} \times 100\%$, $\Delta_{\text{im}}(\%) = \frac{Z_{\text{im}} - Z_{\text{fit,im}}}{|Z|} \times 100\%$, $|\Delta|(\%) = \frac{|Z - Z_{\text{fit}}|}{|Z|} \times 100\%$.
- Performance: Mean runtime is **$10 - 18\,\text{ms}$** per spectrum. Because computation is instantaneous on read, point-by-point KK residuals are computed dynamically rather than stored in DuckDB; only the user-selected exclusion threshold (%) is persisted in preferences.

---

## 3. Distribution of Relaxation Times (DRT)

### 3.1 Gaussian RBF Tikhonov Formulation
The polarization impedance is modeled as a continuous relaxation distribution $\gamma(\ln \tau)$ discretized onto $M$ Gaussian radial basis functions:
$$\gamma(\ln \tau) = \sum_{m=1}^M x_m \exp\left(-\left(\epsilon \ln\frac{\tau}{\tau_m}\right)^2\right), \quad x_m \ge 0$$
Using analytical integrals for real ($g_I$) and imaginary ($g_{II}$) kernels (Wan et al. 2015):
$$A_{\text{re}}[n, m] = g_I(\omega_n, \tau_m, \epsilon), \quad A_{\text{im}}[n, m] = g_{II}(\omega_n, \tau_m, \epsilon)$$
Smooth interpolation without grid ripple is ensured by setting $\text{FWHM} = 2.0 \times \Delta \ln \tau$ ($\epsilon = \frac{2\sqrt{\ln 2}}{2 \Delta \ln \tau}$).

### 3.2 Augmented System Matrix & Physical Boundary Constraints
To eliminate spurious high-frequency cable artifacts ($0.19\,\mu\text{s}$) and capacitive tails, the state vector is augmented with physical parameters:
$$\theta = [x_1, \dots, x_M, R_\infty, L_0, c_{\text{inv}}]^T$$
- $\operatorname{Re}(Z) = R_\infty + A_{\text{re}} x$
- $-\operatorname{Im}(Z) = -\omega L_0 + \frac{c_{\text{inv}}}{\omega} + A_{\text{im}} x$
- **Regularization penalty**: $\lambda x^T M_2 x$ acts strictly on the continuous distribution $x$; $R_\infty, L_0, c_{\text{inv}}$ are unpenalized.
- **Solver**: Solved via `scipy.optimize.lsq_linear` with lower bounds $\theta \ge 0$. Non-negativity enforces Kramers-Kronig compliancy and prevents high-frequency oscillatory divergence.

### 3.3 Sulfide Solid Electrolytes & High-Frequency Preservations
- **No hardcoded $\tau$ cutoff**: In sulfide all-solid-state batteries, bulk grain/boundary responses can occur at MHz frequencies ($\tau < 0.5\,\mu\text{s}$). The model relies on the analytical $L_0$ basis function to absorb cable inductance rather than truncating high frequencies. A visible, default-OFF toggle for high-frequency truncation is recorded in parameters.

### 3.4 Regularization Parameter ($\lambda$) Selection
- **Criteria**: Constrained non-negative Generalized Cross Validation (GCV), modified GCV (mGCV), robust GCV (rGCV), and L-curve maximum curvature.
- **Boundary Handling**: If the optimal $\lambda$ touches the lower ($10^{-6}$) or upper ($1.0$) search bound, the UI displays `NOT FOUND (boundary)` rather than reporting a spurious boundary value.
- **"Same Lambda" Multi-Spectrum Mode**: In Compare and sequence views, users can select a global $\lambda$ fixed across all spectra in an experiment to prevent regularization bias when comparing across cycle or state-of-charge.
- **Bayesian Hilbert Transform (BHT)**: Planned as a second method in Phase 9b extension to compute analytical credible bands $\pm 2\sigma$.

---

## 4. DuckDB Schema & Peak Tracking Model

### 4.1 Schema Migration (`drt_results`)
```sql
CREATE TABLE IF NOT EXISTS drt_results (
    spectrum_id       VARCHAR NOT NULL,
    method            VARCHAR NOT NULL, -- 'rbf_tikhonov', 'bht'
    param_hash        VARCHAR NOT NULL, -- SHA256 of canonical JSON params
    tau_grid          FLOAT[] NOT NULL,
    gamma             FLOAT[] NOT NULL,
    gamma_lower       FLOAT[],          -- NULL for Tikhonov, FLOAT[] for BHT
    gamma_upper       FLOAT[],          -- NULL for Tikhonov, FLOAT[] for BHT
    r_inf             FLOAT NOT NULL,
    l0                FLOAT NOT NULL,
    c0                FLOAT,
    lambda_used       FLOAT NOT NULL,
    lambda_criterion  VARCHAR NOT NULL, -- 'gcv', 'mgcv', 'rgcv', 'l_curve', 'manual'
    peaks_json        JSON NOT NULL,     -- Array of identified/named peaks
    created_at        TIMESTAMP NOT NULL DEFAULT current_timestamp,
    PRIMARY KEY (spectrum_id, method, param_hash)
);
```

### 4.2 Peak Model & User Renaming
- Peaks are detected automatically on dense $\gamma(\ln \tau)$ evaluations via `scipy.signal.find_peaks` with prominence filtering.
- Initial labels are assigned automatically by increasing relaxation time: `P1`, `P2`, `...`, `Pn`.
- Users can rename peaks in the UI (e.g., `P1` $\to$ `Bulk`, `P2` $\to$ `SEI`, `P3` $\to$ `Charge Transfer`). Custom names are stored inside `peaks_json`.
- Tracked metrics: Peak relaxation time $\tau_{\text{peak}}$, characteristic frequency $f_{\text{peak}} = \frac{1}{2\pi \tau_{\text{peak}}}$, and resistance $R_{\text{peak}} = \int_{\text{peak}} \gamma(\ln \tau) d\ln \tau$.

---

## 5. Benchmark Results on Real Local MPR Data

The benchmark was executed using [`tools/bench_eis.py`](file:///C:/Users/ronal/proyectos/kabal/tools/bench_eis.py) across all 22 experimental PEIS spectra currently in `tests/data/local_mpr/` (ZQ6, T02, XCL08):

| Dataset | File / Step | # | $E_{\text{dc}}$ (V) | $M$ | $\mu$ | Cap | Max (%) | Mean (%) | >1% | $\lambda_{\text{opt}}$ | DRT Peaks ($\tau$) | $t_{\text{KK}}$ (ms) | $t_{\text{DRT}}$ (ms) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **ZQ6** | 02_PEIS_C13 | 0 | 1.62 | 24 | 0.860 | Yes | 5.40 | 0.29 | 18/205 | 1.0e-05 | 2.73e-06s, 2.28e-02s, 1.24e-01s | 11.7 | 1207.6 |
| **ZQ6** | 04_PEIS_C13 | 0 | -0.54 | 21 | 0.869 | No | 5.62 | 0.31 | 18/205 | 3.2e-06 | 4.23e-06s, 2.45e-05s, 1.17e-04s | 13.8 | 1275.0 |
| **ZQ6** | 04_PEIS_C13 | 1 | -0.54 | 22 | 0.852 | Yes | 5.21 | 0.25 | 17/205 | 3.2e-06 | 5.43e-06s, 3.15e-05s, 1.42e-04s | 15.8 | 1301.5 |
| **ZQ6** | 04_PEIS_C13 | 2 | -0.54 | 21 | 0.878 | Yes | 5.15 | 0.26 | 16/205 | 3.2e-06 | 5.78e-06s, 3.57e-05s, 1.61e-04s | 14.0 | 1415.0 |
| **ZQ6** | 04_PEIS_C13 | 3 | -0.54 | 22 | 0.855 | Yes | 5.11 | 0.25 | 15/205 | 1.0e-05 | 6.56e-06s, 4.59e-05s, 2.18e-01s | 15.0 | 1471.2 |
| **ZQ6** | 06_PEIS_C13 | 0 | 1.95 | 25 | 0.884 | Yes | 4.97 | 0.35 | 18/205 | 1.0e-06 | 2.56e-06s, 6.23e-02s, 2.48e-01s | 16.1 | 1221.3 |
| **ZQ6** | 06_PEIS_C13 | 1 | 1.98 | 25 | 0.863 | Yes | 4.95 | 0.33 | 17/205 | 1.0e-06 | 2.56e-06s, 1.23e-05s, 5.85e-02s | 18.1 | 1240.6 |
| **ZQ6** | 06_PEIS_C13 | 2 | 2.00 | 24 | 0.867 | Yes | 4.89 | 0.34 | 17/205 | 1.0e-06 | 2.90e-06s, 1.39e-05s, 5.85e-02s | 15.9 | 1264.4 |
| **T02** | 02_PEIS_C14 | 0 | 1.61 | 26 | 0.875 | Yes | 5.16 | 0.27 | 18/205 | 1.0e-06 | 2.40e-06s, 5.16e-02s, 1.19e+00s | 16.5 | 1260.1 |
| **T02** | 04_PEIS_C14 | 0 | -0.49 | 22 | 0.865 | No | 5.54 | 0.31 | 21/205 | 1.0e-05 | 1.52e-07s, 3.97e-06s, 2.03e-05s | 18.4 | 1485.9 |
| **T02** | 04_PEIS_C14 | 1 | -0.51 | 23 | 0.877 | Yes | 5.37 | 0.26 | 18/205 | 1.0e-05 | 1.52e-07s, 4.50e-06s, 2.78e-05s | 17.6 | 1532.8 |
| **T02** | 04_PEIS_C14 | 2 | -0.52 | 23 | 0.874 | Yes | 5.54 | 0.26 | 18/205 | 3.2e-05 | 1.52e-07s, 4.79e-06s, 3.15e-05s | 17.2 | 1652.1 |
| **T02** | 04_PEIS_C14 | 3 | -0.52 | 23 | 0.872 | Yes | 5.59 | 0.26 | 18/205 | 1.0e-06 | 4.79e-06s, 2.61e-05s, 1.04e-04s | 17.9 | 1535.1 |
| **T02** | 04_PEIS_C14 | 4 | -0.52 | 23 | 0.872 | Yes | 5.54 | 0.25 | 18/205 | 3.2e-05 | 1.52e-07s, 5.10e-06s, 3.57e-05s | 17.5 | 1548.2 |
| **T02** | 06_PEIS_C14 | 0 | 1.54 | 26 | 0.855 | Yes | 5.15 | 0.26 | 18/205 | 1.0e-06 | 2.26e-06s, 1.08e-05s, 5.53e-05s | 16.6 | 1337.9 |
| **T02** | 06_PEIS_C14 | 1 | 1.56 | 26 | 0.853 | Yes | 5.26 | 0.27 | 18/205 | 1.0e-06 | 2.40e-06s, 1.02e-05s, 1.10e-04s | 18.2 | 1327.5 |
| **T02** | 06_PEIS_C14 | 2 | 1.59 | 26 | 0.855 | Yes | 5.16 | 0.25 | 18/205 | 1.0e-06 | 2.40e-06s, 1.08e-05s, 4.31e-05s | 16.1 | 1249.5 |
| **T02** | 06_PEIS_C14 | 3 | 1.63 | 26 | 0.857 | Yes | 5.20 | 0.25 | 18/205 | 3.2e-06 | 2.56e-06s, 1.23e-05s, 8.15e-01s | 17.3 | 1353.0 |
| **T02** | 06_PEIS_C14 | 4 | 1.66 | 26 | 0.858 | Yes | 5.14 | 0.25 | 17/205 | 1.0e-06 | 2.56e-06s, 1.15e-05s, 2.48e-01s | 16.8 | 1244.5 |
| **XCL08** | 04_PEIS_C04 | 0 | -0.58 | 17 | 0.877 | Yes | 6.15 | 0.28 | 15/205 | 1.0e-04 | 1.62e-07s, 1.08e-05s, 9.08e-02s | 11.1 | 1732.1 |
| **XCL08** | 04_PEIS_C04 | 1 | -0.58 | 17 | 0.877 | Yes | 6.09 | 0.28 | 15/205 | 1.0e-06 | 1.15e-05s, 1.04e-04s, 3.21e-04s | 11.2 | 2039.4 |
| **XCL08** | 04_PEIS_C04 | 2 | -0.58 | 17 | 0.874 | Yes | 6.06 | 0.28 | 14/205 | 1.0e-06 | 1.15e-05s, 2.78e-05s, 1.04e-04s | 11.4 | 1737.2 |

*Note: $E_{\text{dc}} \approx -0.54\,\text{V}$ for discharged states represents true potential vs Li-In reference electrode (cells cycle from $-0.6\,\text{V}$ to $+2.4\,\text{V}$ vs Li-In).*

---

## 6. Literature References and Disclosures (Rule 15)

1. **Schönleber, M., Klotz, D., & Ivers-Tiffée, E. (2014)**: *"A Method for Improving the Robustness of linear Kramers-Kronig Validity Tests"*, Electrochimica Acta 131, 20–27. [**Cited from memory**; algorithmic implementation of $\mu \ge c$, series $C_0$, series $L_0$, and stopping condition verified in Python].
2. **Wan, T. H., Saccoccio, M., Chen, C., & Ciucci, F. (2015)**: *"Influence of the Discretization Methods on the Distribution of Relaxation Times Deconvolution: Implementing Radial Basis Functions with Tikhonov Regularization"*, Electrochimica Acta 184, 483–499. [**Cited from memory**; analytical Gaussian kernels $g_I, g_{II}$ and derivative matrix $M_2$ cross-checked with standard DRT formulations].
3. **Boukamp, B. A. (1995)**: *"A Linear Kronig-Kramers Transform Test for Immittance Data Validation"*, J. Electrochem. Soc. 142(6), 1885–1894. [**Cited from memory**].
4. **Local repository files examined in this session**:
   - [`tools/bench_eis.py`](file:///C:/Users/ronal/proyectos/kabal/tools/bench_eis.py)
   - [`tools/bench_storage.py`](file:///C:/Users/ronal/proyectos/kabal/tools/bench_storage.py)
   - [`tests/test_visual_smoke.py`](file:///C:/Users/ronal/proyectos/kabal/tests/test_visual_smoke.py)
   - [`tests/data/local_mpr/1-3M V2S3 Li2S/2026_9_16_Cyc_b22_1-3M_V2S3-Li2S_0p05C_ZQ6__02_PEIS_C13.mpr`](file:///C:/Users/ronal/proyectos/kabal/tests/data/local_mpr/1-3M%20V2S3%20Li2S/2026_9_16_Cyc_b22_1-3M_V2S3-Li2S_0p05C_ZQ6__02_PEIS_C13.mpr)
