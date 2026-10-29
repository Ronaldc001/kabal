"""Unit tests for Phase 9a Items 3 & 4: Nyquist 1:1 aspect ratio, Bode dual subplot, and frequency markers."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.eis import (
    derive_eis_spectrum_labels,
    detect_semicircle_apexes,
    format_measured_freq,
    format_nominal_freq,
)
from kabal.core.model import EISSpectrum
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

    df_points = pd.DataFrame(
        {
            "point_index": range(len(f_arr)),
            "freq_Hz": f_arr.astype(np.float32),
            "z_re_Ohm": z_re,
            "minus_z_im_Ohm": minus_z_im,
            "z_mod_Ohm": z_mod,
            "phase_deg": phase,
        }
    )

    spectra_data = [{"label": "Cell A - Cycle 1", "points_df": df_points, "color": "#0072B2"}]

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
    df_points = pd.DataFrame(
        {
            "point_index": range(len(f_arr)),
            "freq_Hz": f_arr.astype(np.float32),
            "z_re_Ohm": np.full(len(f_arr), 50.0, dtype=np.float32),
            "minus_z_im_Ohm": np.full(len(f_arr), 20.0, dtype=np.float32),
            "z_mod_Ohm": np.hypot(50.0, 20.0).astype(np.float32),
            "phase_deg": np.full(len(f_arr), -21.8, dtype=np.float32),
        }
    )

    spectra_data = [{"label": "Spec 1", "points_df": df_points, "color": "#0072B2"}]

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


def test_derive_eis_spectrum_labels_synthetic_timeline():
    """Verify label derivation on a synthetic timeline (PEIS before GCPL, after cycle 1, two spectra after cycle 2)."""
    # 4 synthetic spectra
    specs = [
        EISSpectrum(spectrum_id="spec_pre", dataset_id="ds_peis_0", spectrum_index=0, time_s=50.0, e_dc_V=2.15),
        EISSpectrum(spectrum_id="spec_c1", dataset_id="ds_peis_1", spectrum_index=0, time_s=600.0, e_dc_V=2.15),
        EISSpectrum(spectrum_id="spec_c2_a", dataset_id="ds_peis_2", spectrum_index=0, time_s=1600.0, e_dc_V=2.15),
        EISSpectrum(spectrum_id="spec_c2_b", dataset_id="ds_peis_2", spectrum_index=1, time_s=1700.0, e_dc_V=2.15),
    ]

    # Cycle 1 ends at 500s, Cycle 2 ends at 1500s
    cycle_end_times = {1: 500.0, 2: 1500.0}

    labels = derive_eis_spectrum_labels(specs, cycle_end_times=cycle_end_times)

    # 1. PEIS before GCPL -> "Before cycling · 2.15 V"
    assert labels["spec_pre"] == "Before cycling · 2.15 V"

    # 2. After cycle 1 -> "After cycle 1 · 2.15 V"
    assert labels["spec_c1"] == "After cycle 1 · 2.15 V"

    # 3. Two spectra after cycle 2 -> "After cycle 2 · 2.15 V" and "After cycle 2 · 2.15 V (2)"
    assert labels["spec_c2_a"] == "After cycle 2 · 2.15 V"
    assert labels["spec_c2_b"] == "After cycle 2 · 2.15 V (2)"


def test_nyquist_layout_range_constrained_1to1_axes_and_no_clipping():
    """Verify range-constrained 1:1 aspect ratio, starting at 0, filling the plot area without domain shrinking."""
    f_arr = np.logspace(5, -1, 61)
    w_arr = 2 * math.pi * f_arr
    r_ohm = 15.0
    r_ct = 60.0
    c_dl = 1e-5
    z_complex = r_ohm + r_ct / (1.0 + 1j * w_arr * r_ct * c_dl)

    z_re = np.real(z_complex).astype(np.float32)
    minus_z_im = (-np.imag(z_complex)).astype(np.float32)

    df_points = pd.DataFrame(
        {
            "point_index": range(len(f_arr)),
            "freq_Hz": f_arr.astype(np.float32),
            "z_re_Ohm": z_re,
            "minus_z_im_Ohm": minus_z_im,
        }
    )

    spectra_data = [{"label": "Before cycling · 2.15 V", "points_df": df_points, "color": "#0072B2"}]

    # Default frequency marker mode is None
    fig_def = build_nyquist_figure(spectra_data)
    assert len(fig_def.layout.annotations) == 0

    fig = build_nyquist_figure(spectra_data, frequency_marker_mode="Every decade")

    # 1. Range constraint on both axes with directional constraints to fill area and anchor at origin
    assert fig.layout.xaxis.constrain == "range"
    assert fig.layout.xaxis.constraintoward == "left"
    assert fig.layout.yaxis.constrain == "range"
    assert fig.layout.yaxis.constraintoward == "bottom"
    assert fig.layout.yaxis.scaleanchor == "x"
    assert fig.layout.yaxis.scaleratio == 1

    # 2. Both axes start at 0.0 when data is non-negative
    assert fig.layout.xaxis.range[0] == 0.0
    assert fig.layout.yaxis.range[0] == 0.0

    # 3. Upper range contains all data points without clipping
    max_x_data = float(np.max(z_re))
    max_y_data = float(np.max(minus_z_im))
    assert fig.layout.xaxis.range[1] >= max_x_data
    assert fig.layout.yaxis.range[1] >= max_y_data

    # 4. Legend enabled with auto placement
    assert fig.layout.showlegend is True


def test_nyquist_max_z_zoom():
    """Verify optional Max Z' field zooms on high-frequency part with y adapting 1:1."""
    f_arr = np.logspace(5, -1, 61)
    w_arr = 2 * math.pi * f_arr
    r_ohm = 10.0
    r_ct = 100.0  # max Z' will reach 110 Ohm
    c_dl = 1e-5
    z_complex = r_ohm + r_ct / (1.0 + 1j * w_arr * r_ct * c_dl)

    z_re = np.real(z_complex).astype(np.float32)
    minus_z_im = (-np.imag(z_complex)).astype(np.float32)

    df_points = pd.DataFrame(
        {
            "point_index": range(len(f_arr)),
            "freq_Hz": f_arr.astype(np.float32),
            "z_re_Ohm": z_re,
            "minus_z_im_Ohm": minus_z_im,
        }
    )

    spectra_data = [{"label": "01 · #1 · cyc 1", "points_df": df_points, "color": "#E69F00"}]

    # Zoom at max_z_re = 40.0 Ohm
    fig = build_nyquist_figure(spectra_data, max_z_re=40.0)

    # X-axis range is clamped to [0.0, 40.0]
    assert fig.layout.xaxis.range[0] == 0.0
    assert fig.layout.xaxis.range[1] == 40.0

    # Equal axes (default): y is extended so that Ohm per pixel is equal on both axes (500 px figure: 410 x 420 px plot area)
    x_span = fig.layout.xaxis.range[1] - fig.layout.xaxis.range[0]
    y_span = fig.layout.yaxis.range[1] - fig.layout.yaxis.range[0]
    assert fig.layout.yaxis.range[0] == 0.0
    assert x_span / 410.0 == pytest.approx(y_span / 420.0, rel=1e-9)

    # Equal axes OFF: y adapts to the visible points where z_re <= 40.0
    visible_mask = z_re <= 40.0
    max_visible_y = float(np.max(minus_z_im[visible_mask]))
    fig_free = build_nyquist_figure(spectra_data, max_z_re=40.0, equal_axes=False)
    assert fig_free.layout.xaxis.range[1] == 40.0 and fig_free.layout.yaxis.range[0] == 0.0
    assert max_visible_y <= fig_free.layout.yaxis.range[1] <= max_visible_y * 1.05


def test_nyquist_ranges_follow_the_measured_plot_area_exactly():
    """With the measured plot-area size both ranges give equal Ohm per pixel, also for a Max Z' zoom (x ends at Max Z')."""
    f_arr = np.logspace(5, -1, 61)
    z = 10.0 + 100.0 / (1.0 + 1j * 2 * math.pi * f_arr * 100.0 * 1e-5)
    df = pd.DataFrame(
        {
            "point_index": range(len(f_arr)),
            "freq_Hz": f_arr.astype(np.float32),
            "z_re_Ohm": np.real(z).astype(np.float32),
            "minus_z_im_Ohm": (-np.imag(z)).astype(np.float32),
        }
    )
    data = [{"label": "a", "points_df": df, "color": "#E69F00"}]
    for inner in ((410.0, 420.0), (700.0, 650.0), (300.0, 520.0)):
        for max_z in (None, 40.0):
            fig = build_nyquist_figure(data, max_z_re=max_z, inner_px=inner)
            xr, yr = fig.layout.xaxis.range, fig.layout.yaxis.range
            assert (xr[1] - xr[0]) / inner[0] == pytest.approx((yr[1] - yr[0]) / inner[1], rel=1e-6), (inner, max_z)
            if max_z is not None:
                assert xr[0] == 0.0 and xr[1] == 40.0
            else:
                assert xr[1] >= float(np.max(np.real(z)))  # all data covered


def test_apex_detection_synthetic_two_rc():
    """Verify apex detection on a synthetic two-RC circuit returns both characteristic frequencies within one point."""
    # Two-RC circuit:
    # R0 = 10 Ohm
    # Arc 1: R1 = 40 Ohm, f1 = 1000 Hz -> C1 = 1 / (2 * pi * 40 * 1000)
    # Arc 2: R2 = 60 Ohm, f2 = 1 Hz -> C2 = 1 / (2 * pi * 60 * 1)
    f1_target = 1000.0
    f2_target = 1.0
    r0 = 10.0
    r1 = 40.0
    c1 = 1.0 / (2.0 * math.pi * r1 * f1_target)
    r2 = 60.0
    c2 = 1.0 / (2.0 * math.pi * r2 * f2_target)

    # 25 points per decade from 100 kHz down to 0.01 Hz
    freqs = np.logspace(5, -2, 176)
    w = 2.0 * math.pi * freqs
    z_complex = r0 + r1 / (1.0 + 1j * w * r1 * c1) + r2 / (1.0 + 1j * w * r2 * c2)
    minus_z_im = -np.imag(z_complex)

    apexes = detect_semicircle_apexes(freqs, minus_z_im)

    # Must detect both characteristic semicircle apexes
    assert len(apexes) == 2

    # Verify detected frequencies are within one point index of theoretical values
    idx_target_1 = int(np.argmin(np.abs(np.log10(freqs) - math.log10(f1_target))))
    idx_target_2 = int(np.argmin(np.abs(np.log10(freqs) - math.log10(f2_target))))

    detected_indices = [idx for idx, _f in apexes]
    assert any(abs(idx - idx_target_1) <= 1 for idx in detected_indices)
    assert any(abs(idx - idx_target_2) <= 1 for idx in detected_indices)

    # Peak frequencies should match targets closely
    detected_freqs = sorted([f for _idx, f in apexes])
    assert pytest.approx(detected_freqs[0], rel=0.15) == f2_target
    assert pytest.approx(detected_freqs[1], rel=0.15) == f1_target


def test_nominal_vs_measured_labels():
    """Verify nominal label text for Every decade / Custom and 2-sig-digit measured text for Semicircle tops."""
    # Format functions
    assert format_nominal_freq(1e6) == "1 MHz"
    assert format_nominal_freq(1e3) == "1 kHz"
    assert format_nominal_freq(100.0) == "100 Hz"
    assert format_nominal_freq(1.0) == "1 Hz"
    assert format_nominal_freq(0.1) == "0.1 Hz"

    assert format_measured_freq(4.123) == "4.1 Hz"
    assert format_measured_freq(4.0) == "4 Hz"
    assert format_measured_freq(95.4) == "95 Hz"
    assert format_measured_freq(0.0954) == "95 mHz"
    assert format_measured_freq(1234.0) == "1.2 kHz"
    assert format_measured_freq(1045.0) == "1 kHz"
    assert format_measured_freq(25400.0) == "25 kHz"

    f_arr = np.logspace(5, -1, 61)
    w_arr = 2 * math.pi * f_arr
    z_complex = 10.0 + 50.0 / (1.0 + 1j * w_arr * 50.0 * 1e-4)  # apex at ~31.8 Hz
    df_pts = pd.DataFrame(
        {
            "point_index": range(len(f_arr)),
            "freq_Hz": f_arr.astype(np.float32),
            "z_re_Ohm": np.real(z_complex).astype(np.float32),
            "minus_z_im_Ohm": (-np.imag(z_complex)).astype(np.float32),
        }
    )
    spectra = [{"label": "Cell A", "points_df": df_pts, "color": "#009E73"}]

    # 1. Default mode is None -> no annotations
    fig_default = build_nyquist_figure(spectra)
    assert len(fig_default.layout.annotations) == 0

    # 2. Every decade: at most 6 labels, font size equal to tick labels
    fig_dec = build_nyquist_figure(spectra, frequency_marker_mode="Every decade")
    assert len(fig_dec.layout.annotations) <= 6
    dec_texts = [a.text for a in fig_dec.layout.annotations]
    assert any(t in ["100 kHz", "10 kHz", "1 kHz", "100 Hz", "10 Hz", "1 Hz"] for t in dec_texts)
    # Check style: showarrow is False, transparent background, font size equals tick font size
    tick_size = fig_dec.layout.xaxis.tickfont.size
    for ann in fig_dec.layout.annotations:
        assert ann.showarrow is False
        assert ann.bgcolor.replace(" ", "") == "rgba(0,0,0,0)"
        assert ann.font.color == "#009E73"
        assert ann.font.size == tick_size

    # 3. Semicircle tops: label shows measured text with 2 significant digits
    fig_tops = build_nyquist_figure(spectra, frequency_marker_mode="Semicircle tops")
    assert len(fig_tops.layout.annotations) == 1
    top_text = fig_tops.layout.annotations[0].text
    assert "Hz" in top_text
    assert top_text in ["31 Hz", "32 Hz", "30 Hz"]


def test_frequency_label_collision_avoidance_and_filtering():
    """Verify label filtering (First spectrum only vs All shown spectra) and bounds collision avoidance."""
    f_arr = np.logspace(4, 0, 41)
    w_arr = 2 * math.pi * f_arr
    z1 = 10.0 + 40.0 / (1.0 + 1j * w_arr * 40.0 * 1e-4)
    z2 = 20.0 + 40.0 / (1.0 + 1j * w_arr * 40.0 * 1e-4)

    df1 = pd.DataFrame(
        {
            "point_index": range(len(f_arr)),
            "freq_Hz": f_arr.astype(np.float32),
            "z_re_Ohm": np.real(z1).astype(np.float32),
            "minus_z_im_Ohm": (-np.imag(z1)).astype(np.float32),
        }
    )
    df2 = pd.DataFrame(
        {
            "point_index": range(len(f_arr)),
            "freq_Hz": f_arr.astype(np.float32),
            "z_re_Ohm": np.real(z2).astype(np.float32),
            "minus_z_im_Ohm": (-np.imag(z2)).astype(np.float32),
        }
    )

    spectra = [
        {"label": "01 · #1 · cyc 1", "points_df": df1, "color": "#0072B2"},
        {"label": "02 · #2 · cyc 2", "points_df": df2, "color": "#D55E00"},
    ]

    # Mode: First spectrum only
    fig_first = build_nyquist_figure(
        spectra,
        frequency_marker_mode="Every decade",
        frequency_label_on="First spectrum only",
    )
    # Annotations should only belong to first curve color
    for ann in fig_first.layout.annotations:
        assert ann.font.color == "#0072B2"

    # Mode: All shown spectra
    fig_all = build_nyquist_figure(
        spectra,
        frequency_marker_mode="Every decade",
        frequency_label_on="All shown spectra",
    )
    colors = {ann.font.color for ann in fig_all.layout.annotations}
    assert "#0072B2" in colors
    assert "#D55E00" in colors

    # Verify all annotations are strictly inside data / axis ranges
    for ann in fig_all.layout.annotations:
        assert ann.x >= fig_all.layout.xaxis.range[0]
        assert ann.x <= fig_all.layout.xaxis.range[1]
        assert ann.y >= fig_all.layout.yaxis.range[0]
        assert ann.y <= fig_all.layout.yaxis.range[1]


def test_nyquist_equal_axes_on_and_off_and_no_clipping():
    """Verify that Equal axes ON extends range without clipping (e.g. 770 Ohm peak), and OFF fits independently."""
    # Data spans x: [10, 1150], y: [0, 770]
    x_data = np.linspace(10.0, 1150.0, 100)
    y_data = 770.0 * np.sin(np.pi * (x_data - 10.0) / 1140.0)

    df_pts = pd.DataFrame(
        {
            "point_index": range(len(x_data)),
            "freq_Hz": np.logspace(6, -1, len(x_data)).astype(np.float32),
            "z_re_Ohm": x_data.astype(np.float32),
            "minus_z_im_Ohm": y_data.astype(np.float32),
        }
    )
    spectra = [{"label": "T01 Spectrum", "points_df": df_pts}]

    # 1. Equal axes = True (Default)
    fig_eq = build_nyquist_figure(spectra, equal_axes=True, show_markers=False)
    x_rng = fig_eq.layout.xaxis.range
    y_rng = fig_eq.layout.yaxis.range

    assert x_rng[0] == 0.0
    assert y_rng[0] == 0.0
    # Both axes cover full data without clipping
    assert x_rng[1] >= 1150.0
    assert y_rng[1] >= 770.0, f"Expected y_rng[1] >= 770.0 (no clipping), got {y_rng[1]}"
    assert fig_eq.layout.yaxis.scaleanchor == "x"
    assert fig_eq.layout.yaxis.scaleratio == 1

    # Check 1:1 pixel aspect within 1% based on computed layout spans and default inner dimensions
    # Inner dimensions for 500x500: w = 500 - 90 = 410, h = 500 - 80 = 420
    px_x = 410.0 / (x_rng[1] - x_rng[0])
    px_y = 420.0 / (y_rng[1] - y_rng[0])
    assert pytest.approx(px_x / px_y, rel=0.01) == 1.0

    # 2. Equal axes = False
    fig_indep = build_nyquist_figure(spectra, equal_axes=False, show_markers=False)
    x_indep = fig_indep.layout.xaxis.range
    y_indep = fig_indep.layout.yaxis.range

    assert x_indep[0] == 0.0
    assert y_indep[0] == 0.0
    # Each axis fits its own required data + 3% pad
    assert x_indep[1] == pytest.approx(1150.0 * 1.03, rel=0.01)
    assert y_indep[1] == pytest.approx(770.0 * 1.03, rel=0.01)
    assert fig_indep.layout.yaxis.scaleanchor is None


def test_nyquist_exclude_negative_z_re_toggle():
    """Verify that Exclude Z' < 0 toggle ignores negative outliers when computing auto ranges."""
    x_data = np.array([-1100.0, 20.0, 50.0, 200.0, 600.0])
    y_data = np.array([1020.0, 10.0, 50.0, 150.0, 0.0])

    df_pts = pd.DataFrame(
        {
            "point_index": range(len(x_data)),
            "freq_Hz": np.array([4.4e6, 1e5, 1e4, 1e2, 1.0], dtype=np.float32),
            "z_re_Ohm": x_data.astype(np.float32),
            "minus_z_im_Ohm": y_data.astype(np.float32),
        }
    )
    spectra = [{"label": "Outlier Spectrum", "points_df": df_pts}]

    # When Exclude Z' < 0 is OFF (default): range accommodates negative data
    fig_keep = build_nyquist_figure(spectra, exclude_negative_z_re=False, equal_axes=False)
    assert fig_keep.layout.xaxis.range[0] < -1100.0

    # When Exclude Z' < 0 is ON: range starts at 0, ignoring negative data for bounds
    fig_excl = build_nyquist_figure(spectra, exclude_negative_z_re=True, equal_axes=False)
    assert fig_excl.layout.xaxis.range[0] == 0.0
    assert fig_excl.layout.xaxis.range[1] == pytest.approx(600.0 * 1.03, rel=0.01)


def test_eis_spectrum_timeline_labels_gcpl_steps():
    """Verify label derivation with GCPL step ends (discharge and charge) on timeline."""
    specs = [
        EISSpectrum(
            spectrum_id="s0",
            dataset_id="d1",
            spectrum_index=0,
            cycle=1,
            time_s=57602.0,
            e_dc_V=1.67,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s1",
            dataset_id="d2",
            spectrum_index=0,
            cycle=1,
            time_s=149822.0,
            e_dc_V=-0.54,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s2",
            dataset_id="d3",
            spectrum_index=0,
            cycle=1,
            time_s=253575.0,
            e_dc_V=2.18,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s3",
            dataset_id="d2",
            spectrum_index=1,
            cycle=2,
            time_s=357728.0,
            e_dc_V=-0.54,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s4",
            dataset_id="d3",
            spectrum_index=1,
            cycle=2,
            time_s=460611.0,
            e_dc_V=2.18,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
    ]

    # Cycle step ends: first active step of cycle 1 ends at 146219 s, second step of cycle 1 at 249973 s
    # first step of cycle 2 at 354125 s, second step of cycle 2 at 457008 s
    cycle_step_ends = {
        1: 146219.0,
        2: 354125.0,
    }

    labels = derive_eis_spectrum_labels(
        spectra=specs,
        cycle_end_times=cycle_step_ends,
    )

    assert labels["s0"] == "Before cycling · 1.67 V"
    assert labels["s1"] == "After cycle 1 · -0.54 V"
    assert labels["s2"] == "After cycle 1 · 2.18 V"
    assert labels["s3"] == "After cycle 2 · -0.54 V"
    assert labels["s4"] == "After cycle 2 · 2.18 V"


def test_eis_spectrum_labels_after_discharge_and_charge():
    """With half-cycle ends the labels name the last completed half-cycle: After discharge N / After charge N."""
    specs = [
        EISSpectrum(
            spectrum_id="s0",
            dataset_id="d1",
            spectrum_index=0,
            cycle=1,
            time_s=57602.0,
            e_dc_V=1.67,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s1",
            dataset_id="d2",
            spectrum_index=0,
            cycle=1,
            time_s=149822.0,
            e_dc_V=-0.54,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s2",
            dataset_id="d3",
            spectrum_index=0,
            cycle=1,
            time_s=253575.0,
            e_dc_V=2.18,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s3",
            dataset_id="d2",
            spectrum_index=1,
            cycle=2,
            time_s=357728.0,
            e_dc_V=-0.54,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s4",
            dataset_id="d3",
            spectrum_index=1,
            cycle=2,
            time_s=460611.0,
            e_dc_V=2.18,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="s5",
            dataset_id="d3",
            spectrum_index=2,
            cycle=2,
            time_s=460700.0,
            e_dc_V=2.18,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
    ]
    ends = [(146219.0, "discharge", 1), (249973.0, "charge", 1), (354125.0, "discharge", 2), (457008.0, "charge", 2)]
    labels = derive_eis_spectrum_labels(spectra=specs, half_cycle_ends=ends)
    assert labels["s0"] == "Before cycling · 1.67 V"
    assert labels["s1"] == "After discharge 1 · -0.54 V"
    assert labels["s2"] == "After charge 1 · 2.18 V"
    assert labels["s3"] == "After discharge 2 · -0.54 V"
    assert labels["s4"] == "After charge 2 · 2.18 V"
    assert labels["s5"] == "After charge 2 · 2.18 V (2)"  # same state twice -> numbered


def test_half_cycle_end_times_from_timeseries():
    from kabal.core.analysis.eis import half_cycle_end_times

    ts = pd.DataFrame(
        {
            "time_s": [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0],
            "half_cycle": [0, 1, 1, 2, 2, 3, 3],
            "step_type": ["rest", "cc_discharge", "cc_discharge", "cc_charge", "cc_charge", "rest", "rest"],
            "cycle": [0, 1, 1, 1, 1, 2, 2],
        }
    )
    assert half_cycle_end_times(ts) == [(20.0, "discharge", 1), (40.0, "charge", 1)]
    assert half_cycle_end_times(pd.DataFrame()) == []
    assert half_cycle_end_times(None) == []


def test_half_cycle_direction_from_current_sign_discharge_first():
    """Direction is the current sign, not step_type or parity: a discharge-first protocol (-0.6..2.4 V)."""
    from kabal.core.analysis.eis import half_cycle_end_times

    t = np.arange(0.0, 100.0, 10.0)
    ts = pd.DataFrame(
        {
            "time_s": t,
            "half_cycle": [0, 1, 1, 2, 2, 3, 3, 4, 4, 4],
            "current_A": [0.0, -1e-3, -1e-3, 1e-3, 1e-3, -1e-3, -1e-3, 1e-3, 1e-3, 0.0],
            # step_type deliberately wrong/uninformative: the current sign must win
            "step_type": ["rest"] * 10,
            "cycle": [0, 1, 1, 1, 1, 2, 2, 2, 2, 2],
        }
    )
    ends = half_cycle_end_times(ts)
    assert ends == [
        (20.0, "discharge", 1),
        (40.0, "charge", 1),
        (60.0, "discharge", 2),
        (80.0, "charge", 2),
    ]  # trailing rest row at t=90 is not part of the end

    specs = [
        EISSpectrum(
            spectrum_id="a",
            dataset_id="d",
            spectrum_index=0,
            cycle=1,
            time_s=5.0,
            e_dc_V=1.9,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="b",
            dataset_id="d",
            spectrum_index=1,
            cycle=1,
            time_s=25.0,
            e_dc_V=-0.54,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="c",
            dataset_id="d",
            spectrum_index=2,
            cycle=1,
            time_s=45.0,
            e_dc_V=2.0,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
        EISSpectrum(
            spectrum_id="e",
            dataset_id="d",
            spectrum_index=3,
            cycle=2,
            time_s=65.0,
            e_dc_V=-0.55,
            point_count=10,
            freq_min_Hz=1,
            freq_max_Hz=10,
        ),
    ]
    labels = derive_eis_spectrum_labels(spectra=specs, half_cycle_ends=ends)
    assert labels["a"] == "Before cycling · 1.90 V"
    assert labels["b"] == "After discharge 1 · -0.54 V"
    assert labels["c"] == "After charge 1 · 2.00 V"
    assert labels["e"] == "After discharge 2 · -0.55 V"
