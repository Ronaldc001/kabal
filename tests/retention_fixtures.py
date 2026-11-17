"""A synthetic cycling experiment whose first cycle is partial (2026-11-17, the user's 3000 % retention): cycle 1 holds a short
discharge only (3 % of a full one), cycles 2–6 are full constant-current cycles fading 1 % per cycle. No user data."""

from __future__ import annotations

import pandas as pd

from kabal.storage.catalog import CatalogManager

FULL_SECONDS = 3600.0  # a full half-cycle at 1 mA: 1 mAh
FRACTIONS = {1: 0.03, 2: 1.00, 3: 0.99, 4: 0.98, 5: 0.97, 6: 0.96}


def create_partial_first_cycle_experiment(catalog: CatalogManager, exp_id: str = "EXP-P", name: str = "B22 · ZQ6") -> None:
    ds_id = f"cyc_{exp_id}"
    catalog.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, tags, created_at, updated_at) "
        "VALUES (?, ?, ?, 'cycling', 'user', '2026-01-01', '2026-01-01')",
        [ds_id, name, f"{exp_id}.mpr"],
    )
    catalog.create_experiment(
        experiment_id=exp_id, name=name, batch="B22", cell_id="ZQ6", active_mass_g=0.005, active_mass_confirmed=True,
        area_cm2=1.0, area_confirmed=True,
    )  # fmt: skip
    catalog.link_dataset_to_experiment(exp_id, ds_id, sequence_order=1)
    rows = []
    t = 0.0
    half = 0
    for cycle, frac in FRACTIONS.items():
        signs = (-1.0,) if cycle == 1 else (-1.0, 1.0)  # cycle 1: an interrupted discharge only
        for sign in signs:
            half += 1
            dur = FULL_SECONDS * frac
            for k in range(30):
                rows.append(
                    {"time_s": t + dur * (k + 1) / 30, "voltage_V": 2.0 - sign * 0.5 * k / 30, "current_A": sign * 1e-3,
                     "step_index": half, "step_type": "cc_charge" if sign > 0 else "cc_discharge", "half_cycle": half,
                     "cycle": cycle, "temperature_C": 25.0}
                )  # fmt: skip
            t += dur
    catalog.store_timeseries(ds_id, pd.DataFrame(rows))
