"""Synthetic cycling + PEIS experiment with known moving DRT peaks (Phase 9b.2 UI tests).

Protocol: discharge 1, charge 1, discharge 2, charge 2, discharge 3, charge 3 (constant current); one PEIS
spectrum before cycling and one after every half-cycle (7 spectra), so the physical labels are
``Before cycling``, ``After discharge N`` and ``After charge N``. Each spectrum is a series resistance plus two RC
elements: a fast one near tau = 1e-4 s (R grows with cycle) and a slow one whose tau drifts up by ``drift`` per cycle.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from kabal.core.model import EISSpectrum
from kabal.storage.catalog import CatalogManager

F = np.logspace(6, -1, 61)
N_CYCLES = 3
HALF_SECONDS = 1000.0


def _z(r0: float, r1: float, tau1: float, r2: float, tau2: float) -> np.ndarray:
    w = 2 * math.pi * F
    return r0 + r1 / (1 + 1j * w * tau1) + r2 / (1 + 1j * w * tau2)


def create_evolution_experiment(
    catalog: CatalogManager, exp_id: str, name: str, drift: float = 0.08, r_scale: float = 1.0
) -> list[EISSpectrum]:
    """Register the experiment (cycling dataset with timeseries + PEIS dataset with 7 spectra)."""
    cyc_id, eis_id = f"cyc_{exp_id}", f"eis_{exp_id}"
    for ds_id, tech in ((cyc_id, "cycling"), (eis_id, "peis")):
        catalog.con.execute(
            """
            INSERT INTO datasets (dataset_id, name, source_filename, technique, tags, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'user', '2026-01-01', '2026-01-01')
            """,
            [ds_id, name, f"{name}_{tech}.mpr", tech],
        )
    catalog.create_experiment(
        experiment_id=exp_id,
        name=name,
        area_cm2=1.5,
        area_confirmed=True,
        active_mass_g=0.005,
        active_mass_confirmed=True,
    )
    catalog.link_dataset_to_experiment(exp_id, cyc_id, sequence_order=1)
    catalog.link_dataset_to_experiment(exp_id, eis_id, sequence_order=2)

    rows = []
    t = 0.0
    half = 0
    for cycle in range(1, N_CYCLES + 1):
        for sign in (-1.0, 1.0):  # discharge first, then charge
            half += 1
            for k in range(20):
                t_k = t + HALF_SECONDS * (k + 1) / 20
                rows.append(
                    {"time_s": t_k, "voltage_V": 3.0 + sign * 0.2 * k / 20, "current_A": sign * 1e-3,
                     "step_index": half, "step_type": "cc_charge" if sign > 0 else "cc_discharge",
                     "half_cycle": half, "cycle": cycle, "temperature_C": 25.0}
                )  # fmt: skip
            t += HALF_SECONDS
    catalog.store_timeseries(cyc_id, pd.DataFrame(rows))

    # spectra: before cycling, then after each half-cycle (10 s after it ended)
    plan = [("before", 0, 50.0, 1.6)]
    for cycle in range(1, N_CYCLES + 1):
        plan.append(("discharge", cycle, (2 * cycle - 1) * HALF_SECONDS + 10.0, 0.9))
        plan.append(("charge", cycle, (2 * cycle) * HALF_SECONDS + 10.0, 2.0))
    specs: list[EISSpectrum] = []
    for i, (kind, cycle, t_s, e_dc) in enumerate(plan):
        base = 1.0 if kind == "discharge" else 1.6 if kind == "charge" else 1.2
        z = _z(5.0, 8.0 * base * (1 + 0.15 * cycle) * r_scale, 1e-4, 18.0 * base * r_scale, 3e-2 * (1 + drift) ** cycle)
        df = pd.DataFrame({"freq_Hz": F, "z_re_Ohm": z.real, "minus_z_im_Ohm": -z.imag})
        spec = EISSpectrum(
            spectrum_id=f"spec_{exp_id}_{i}", dataset_id=eis_id, spectrum_index=i, cycle=cycle, time_s=t_s, e_dc_V=e_dc, i_dc_A=0.0,
            point_count=len(F), freq_min_Hz=float(F.min()), freq_max_Hz=float(F.max()),
        )  # fmt: skip
        catalog.save_eis_spectrum(spec, df)
        specs.append(spec)
    return specs
