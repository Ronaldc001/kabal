"""Single source of EIS spectrum labels for an experiment (Nyquist, DRT, Experiment view).

The label of a spectrum names the last completed GCPL half-cycle before it, on the absolute
experiment timeline (member time offsets included). Direction comes from the sign of the current.
"""

from __future__ import annotations

from typing import Any

from kabal.core.analysis.eis import derive_eis_spectrum_labels, half_cycle_end_times


def _cycle_end_times(ts_df: Any) -> dict[int, float]:
    """End time of the first active half-cycle of each cycle (legacy fallback when no half-cycles exist)."""
    out: dict[int, float] = {}
    if ts_df is None or ts_df.empty or "cycle" not in ts_df.columns or "time_s" not in ts_df.columns:
        return out
    for c_num, grp in ts_df.groupby("cycle"):
        if c_num <= 0:
            continue
        active = grp[grp["current_A"].abs() > 1e-6] if "current_A" in grp.columns else grp
        if active.empty:
            out[int(c_num)] = float(grp["time_s"].max())
        elif "half_cycle" in active.columns and len(active["half_cycle"].unique()) > 1:
            first_hc = active["half_cycle"].iloc[0]
            out[int(c_num)] = float(active[active["half_cycle"] == first_hc]["time_s"].max())
        else:
            out[int(c_num)] = float(active["time_s"].max())
    return out


def absolute_spectrum_start_times(
    catalog: Any, exp_meta: dict[str, Any], specs: list[Any], members: list[dict[str, Any]]
) -> dict[str, float]:
    """Absolute start time (s) of each spectrum: member time offset + spectrum time within its dataset."""
    time_offsets = {m["dataset_id"]: float(m.get("time_offset_s") or 0.0) for m in members}
    out: dict[str, float] = {}
    datasets: dict[str, Any] = {}  # all spectra of a dataset share its row: fetched once, not once per spectrum
    for s in specs:
        offset = time_offsets.get(s.dataset_id, 0.0)
        if offset == 0.0 and catalog is not None:
            if s.dataset_id not in datasets:
                datasets[s.dataset_id] = catalog.get_dataset(s.dataset_id)
            ds = datasets[s.dataset_id]
            if ds and ds.get("header_extra"):
                hx = ds["header_extra"]
                m_dt_str = hx.get("started") or hx.get("acquisition_started_on") or hx.get("timestamp")
                exp_dt_str = exp_meta.get("start_date") or exp_meta.get("acquisition_started_on")
                if m_dt_str and exp_dt_str:
                    from kabal.core.linking import parse_datetime_flexible

                    m_dt = parse_datetime_flexible(m_dt_str)
                    exp_dt = parse_datetime_flexible(exp_dt_str)
                    if m_dt and exp_dt and m_dt > exp_dt and float(s.time_s or 0.0) < 1000.0:
                        offset = (m_dt - exp_dt).total_seconds()
        out[s.spectrum_id] = offset + float(s.time_s or 0.0)
    return out


def experiment_eis_labels(
    catalog: Any, exp_meta: dict[str, Any], specs: list[Any], ts_df: Any = None
) -> dict[str, str]:
    """Derived label of every spectrum of one experiment (``spectrum_id`` -> label)."""
    eid = exp_meta.get("experiment_id") or exp_meta.get("id")
    members = exp_meta.get("members") or (catalog.get_experiment_members(eid) if catalog is not None else [])
    if ts_df is None and catalog is not None:
        ts_df = catalog.get_experiment_timeseries(eid, apply_origin=False)
    cycle_end_times = _cycle_end_times(ts_df)
    return derive_eis_spectrum_labels(
        spectra=specs,
        cycle_end_times=cycle_end_times or None,
        spectrum_start_times=absolute_spectrum_start_times(catalog, exp_meta, specs, members),
        dataset_sequences={m["dataset_id"]: int(m.get("sequence_order") or 0) for m in members},
        half_cycle_ends=half_cycle_end_times(ts_df),
    )
