"""Core numerical and string formatting utilities for Kabal."""

from __future__ import annotations

import math


def format_sig_figs(val: float | None, sig_figs: int = 4) -> str:
    """Format a numerical float value to a specified number of significant figures (default: 4).

    Examples:
    - 0.23755 -> '0.2376'
    - 222.4 -> '222.4'
    - 0.30262 -> '0.3026'
    - 220.0 -> '220.0'
    - None -> '—'
    """
    if val is None or math.isnan(val):
        return "—"
    if val == 0 or val == 0.0:
        return "0"
    s = f"{val:.{sig_figs}g}"
    if "e" not in s and "E" not in s:
        parts = s.split(".")
        int_part = parts[0].lstrip("-").lstrip("0")
        dec_part = parts[1] if len(parts) > 1 else ""
        if not int_part:
            dec_nonzero = dec_part.lstrip("0")
            current_sig_figs = len(dec_nonzero)
        else:
            current_sig_figs = len(int_part) + len(dec_part)
        if current_sig_figs < sig_figs:
            if "." not in s:
                s += "."
            s += "0" * (sig_figs - current_sig_figs)
    return s
