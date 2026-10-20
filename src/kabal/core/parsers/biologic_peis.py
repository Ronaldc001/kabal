"""BioLogic EC-Lab PEIS/GEIS impedance data extractor.

Splits multi-loop/multi-sequence impedance files into individual frequency sweeps (EISSpectrum)
and formats their frequency-domain points into canonical columns.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from kabal.core.model import EISSpectrum


def extract_biologic_eis_spectra(
    data_dict_or_df: Any,
    dataset_id: str = "",
) -> list[tuple[EISSpectrum, pd.DataFrame]]:
    """Extract individual EIS frequency sweeps from BioLogic MPR record arrays or MPT DataFrames.

    Detects spectrum sweep boundaries using cycle number changes and frequency resets
    (e.g., jump from mHz back to MHz).
    """

    def get_col(candidates: list[str]) -> np.ndarray | None:
        for c in candidates:
            if (isinstance(data_dict_or_df, pd.DataFrame) and c in data_dict_or_df.columns) or (
                hasattr(data_dict_or_df, "dtype")
                and data_dict_or_df.dtype.names
                and c in data_dict_or_df.dtype.names
            ):
                return np.asarray(data_dict_or_df[c], dtype=float)
        return None

    freq = get_col(["freq/Hz", "freq", "Frequency/Hz"])
    if freq is None or len(freq) == 0:
        return []

    z_re = get_col(["Re(Z)/Ohm", "Re(Z)"])
    minus_z_im = get_col(["-Im(Z)/Ohm", "-Im(Z)"])
    if z_re is None or minus_z_im is None:
        return []

    z_we_ce_re = get_col(["Re(Zwe-ce)/Ohm", "Re(Zwe-ce)"])
    minus_z_we_ce_im = get_col(["-Im(Zwe-ce)/Ohm", "-Im(Zwe-ce)"])
    time_s = get_col(["time/s", "time"])
    e_dc = get_col(["<Ewe>/V", "Ewe/V", "Ewe"])
    i_dc_mA = get_col(["<I>/mA", "I/mA", "I"])
    i_dc = i_dc_mA * 1e-3 if i_dc_mA is not None else None
    cycle = get_col(["cycle number", "cycle"])

    # Detect spectrum boundaries
    n = len(freq)
    splits = [0]
    for i in range(1, n):
        cycle_changed = cycle is not None and cycle[i] != cycle[i - 1]
        freq_reset = freq[i] > freq[i - 1] * 2.0
        if cycle_changed or freq_reset:
            splits.append(i)
    splits.append(n)

    results: list[tuple[EISSpectrum, pd.DataFrame]] = []
    for s_idx in range(len(splits) - 1):
        st, en = splits[s_idx], splits[s_idx + 1]
        if en <= st:
            continue

        sub_c = round(cycle[st]) if cycle is not None else (s_idx + 1)
        sub_t = float(time_s[st]) if time_s is not None else 0.0
        sub_e = float(np.nanmean(e_dc[st:en])) if e_dc is not None else None
        sub_i = float(np.nanmean(i_dc[st:en])) if i_dc is not None else None
        sub_f_min = float(np.min(freq[st:en]))
        sub_f_max = float(np.max(freq[st:en]))

        pdf = pd.DataFrame(
            {
                "point_index": np.arange(en - st, dtype=int),
                "freq_Hz": freq[st:en].astype(np.float32),
                "z_re_Ohm": z_re[st:en].astype(np.float32),
                "minus_z_im_Ohm": minus_z_im[st:en].astype(np.float32),
            }
        )
        if z_we_ce_re is not None:
            pdf["z_we_ce_re"] = z_we_ce_re[st:en].astype(np.float32)
        if minus_z_we_ce_im is not None:
            pdf["minus_z_we_ce_im"] = minus_z_we_ce_im[st:en].astype(np.float32)

        spectrum = EISSpectrum(
            spectrum_id=f"{dataset_id}_{s_idx}" if dataset_id else f"spec_{s_idx}",
            dataset_id=dataset_id,
            spectrum_index=s_idx,
            cycle=sub_c,
            time_s=sub_t,
            e_dc_V=sub_e,
            i_dc_A=sub_i,
            point_count=en - st,
            freq_min_Hz=sub_f_min,
            freq_max_Hz=sub_f_max,
        )
        results.append((spectrum, pdf))

    return results
