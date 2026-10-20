"""Unit tests for Phase 9a Items 3 & 4: Nyquist 1:1 aspect ratio, Bode dual subplot, and frequency markers."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from kabal.ui.plot_style import (
    build_bode_figure,
    build_nyquist_figure,
    find_nearest_freq_indices,
    format_freq_label,
    parse_frequency_markers,
)


def test_format_freq_label():
    """Verify frequency formatting with SI prefixes."""
    assert format_freq_label(2.5e9) == "2.5 GHz"
    assert format_freq_label(7e6) == "7 MHz"
    assert format_freq_label(100e3) == "100 kHz"
    assert format_freq_label(1e3) == "1 kHz"
    assert format_freq_label(50.0) == "50 Hz"
    assert format_freq_label(0.05) == "50 mHz"
    assert format_freq_label(1e-5) == "10 µHz"


def test_parse_frequency_markers():
    """Verify parsing frequency marker text and 'every decade' preset."""
    # Preset: every decade
    decades = parse_frequency_markers("every decade", f_min=0.04, f_max=7e6)
    assert len(decades) == 8  # 1e-1, 1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6
    assert 1e6 in decades
    assert 1e3 in decades
    assert 1.0 in decades
    assert 0.1 in decades

    # Custom text with spaces & SI units
    custom1 = parse_frequency_markers("1 MHz, 100 kHz, 1 kHz, 1 Hz, 50 mHz")
    assert len(custom1) == 5
    assert pytest.approx(custom1[0]) == 1e6
    assert pytest.approx(custom1[1]) == 1e5
    assert pytest.approx(custom1[2]) == 1e3
    assert pytest.approx(custom1[3]) == 1.0
    assert pytest.approx(custom1[4]) == 0.05

    # Compact format without spaces
    custom2 = parse_frequency_markers("1MHz, 10kHz, 0.1Hz")
    assert len(custom2) == 3
    assert pytest.approx(custom2[0]) == 1e6
    assert pytest.approx(custom2[1]) == 1e4
    assert pytest.approx(custom2[2]) == 0.1


def test_find_nearest_freq_indices():
    """Verify finding the nearest point in log10 frequency space."""
    # Log-spaced frequencies from 100 kHz to 0.1 Hz (7 decades, 25 pts/decade)
    freqs = np.logspace(5, -1, 151)
    targets = [100e3, 1e3, 1.0, 0.1]
    nearest = find_nearest_freq_indices(freqs, targets)
    assert len(nearest) == 4

    # The first target is 100 kHz (index 0)
    assert nearest[0][0] == 0
    assert pytest.approx(nearest[0][1], rel=1e-3) == 100e3

    # The last target is 0.1 Hz (index 150)
    assert nearest[-1][0] == 150
    assert pytest.approx(nearest[-1][1], rel=1e-3) == 0.1


def test_build_nyquist_figure():
    """Verify Nyquist plot: 1:1 aspect ratio, units, markers, and hover."""
    # Synthetic semicircle impedance data: R_ohm + R_ct / (1 + j w R C)
    f_arr = np.logspace(6, -1, 71)
    w_arr = 2 * math.pi * f_arr
    r_ohm = 10.0
    r_ct = 50.0
    c_dl = 1e-5
    z_complex = r_ohm + r_ct / (1.0 + 1j * w_arr * r_ct * c_dl)

    z_re = np.real(z_complex).astype(np.float32)
    minus_z_im = (-np.imag(z_complex)).astype(np.float32)
    z_mod = np.abs(z_complex).astype(np.float32)
    phase = np.degrees(np.arctan2(np.imag(z_complex), np.real(z_complex))).astype(np.float32)

    df_points = pd.DataFrame({
        "point_index": range(len(f_arr)),
        "freq_Hz": f_arr.astype(np.float32),
        "z_re_Ohm": z_re,
        "minus_z_im_Ohm": minus_z_im,
        "z_mod_Ohm": z_mod,
        "phase_deg": phase,
    })

    spectra_data = [
        {"label": "Cell A - Cycle 1", "points_df": df_points, "color": "#0072B2"}
    ]

    # 1. Default (unnormalized) Nyquist
    fig1 = build_nyquist_figure(
        spectra_data,
        frequency_markers="100 kHz, 1 kHz, 1 Hz",
        show_markers=True,
    )

    # Verify 1:1 scale anchor
    assert fig1.layout.yaxis.scaleanchor == "x"
    assert fig1.layout.yaxis.scaleratio == 1

    # Verify axis units in Ohms
    assert "Ω" in fig1.layout.xaxis.title.text
    assert "Ω·cm²" not in fig1.layout.xaxis.title.text
    assert "−Z″" in fig1.layout.yaxis.title.text

    # Verify annotations for frequency markers
    assert len(fig1.layout.annotations) == 3
    ann_texts = [a.text for a in fig1.layout.annotations]
    assert any("kHz" in t for t in ann_texts)
    assert any("Hz" in t for t in ann_texts)

    # 2. Area-normalized Nyquist
    fig2 = build_nyquist_figure(
        spectra_data,
        area_cm2=2.0,
        area_confirmed=True,
        normalize_area=True,
    )
    assert "Ω·cm²" in fig2.layout.xaxis.title.text
    assert "Ω·cm²" in fig2.layout.yaxis.title.text

    # Unconfirmed area should NOT normalize
    fig3 = build_nyquist_figure(
        spectra_data,
        area_cm2=2.0,
        area_confirmed=False,
        normalize_area=True,
    )
    assert "Ω·cm²" not in fig3.layout.xaxis.title.text


def test_build_bode_figure():
    """Verify Bode plot: dual subplots sharing log10 frequency x-axis."""
    f_arr = np.logspace(6, -1, 51)
    df_points = pd.DataFrame({
        "point_index": range(len(f_arr)),
        "freq_Hz": f_arr.astype(np.float32),
        "z_re_Ohm": np.full(len(f_arr), 50.0, dtype=np.float32),
        "minus_z_im_Ohm": np.full(len(f_arr), 20.0, dtype=np.float32),
        "z_mod_Ohm": np.hypot(50.0, 20.0).astype(np.float32),
        "phase_deg": np.full(len(f_arr), -21.8, dtype=np.float32),
    })

    spectra_data = [
        {"label": "Spec 1", "points_df": df_points, "color": "#0072B2"}
    ]

    fig = build_bode_figure(spectra_data)

    # Verify 2 subplots (2 Scatter traces added: row 1 and row 2)
    assert len(fig.data) == 2
    # Row 1 is |Z| vs freq
    assert fig.layout.yaxis.type == "log"
    assert "|Z|" in fig.layout.yaxis.title.text
    # Row 2 is Phase vs freq
    assert "Phase" in fig.layout.yaxis2.title.text
    # X-axis is log-scale frequency
    assert fig.layout.xaxis2.type == "log"
    assert "Frequency" in fig.layout.xaxis2.title.text
