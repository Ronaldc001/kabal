"""Unit tests for core formatting functions."""

from __future__ import annotations

from kabal.core.formatting import format_sig_figs


def test_format_sig_figs():
    """Verify 4 significant figures formatting for capacities."""
    # User examples
    assert format_sig_figs(0.23755, 4) == "0.2376"
    assert format_sig_figs(222.41, 4) == "222.4"
    assert format_sig_figs(0.30262, 4) == "0.3026"

    # Trailing zero preservation for sig figs
    assert format_sig_figs(220.0, 4) == "220.0"
    assert format_sig_figs(2.0, 4) == "2.000"
    assert format_sig_figs(0.05, 4) == "0.05000"

    # Edge cases
    assert format_sig_figs(None) == "—"
    assert format_sig_figs(float("nan")) == "—"
    assert format_sig_figs(0.0) == "0"
