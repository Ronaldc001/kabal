"""Synthetic sample plots for the Figures view and the export spike (Phase 8d, steps F0 / F1).

Four small, deterministic plots (a voltage profile, a Nyquist plot, an XRD pattern and a rate-capability plot) built from made-up
numbers, not from any measurement. They carry ``trace.meta`` hints and use ``go.Scatter`` only, so ``figure_style.apply_template``
styles them and they export as vector graphics. Axis titles use ``<sup>`` / ``<sub>`` tags and the real characters
(U+2212 minus, U+2032 prime, U+2009 thin space).
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import plotly.graph_objects as go

THIN = " "
MINUS = "−"
PRIME = "′"
DPRIME = "″"


def _profile_curve(q: np.ndarray, qmax: float, v0: float, v1: float, plateau: float) -> np.ndarray:
    x = q / qmax
    return v0 + (v1 - v0) * x + 0.18 * np.tanh((x - plateau) * 9.0) * (1 - 0.3 * x) - 0.18 * np.tanh(-plateau * 9.0)


def voltage_profile() -> go.Figure:
    """Charge / discharge profiles of three cycles (sequential colours; discharge dashed)."""
    fig = go.Figure()
    for i, (qmax, label) in enumerate(((150.0, "1"), (146.0, "2"), (141.0, "10"))):
        q = np.linspace(0.0, qmax, 160)
        t = i / 2.0
        charge = _profile_curve(q, qmax, 3.35, 3.95, 0.45)
        discharge = _profile_curve(q, qmax, 3.9, 3.3, 0.55)
        fig.add_trace(go.Scatter(x=q, y=charge, mode="lines", name=f"Cycle {label}", meta={"seq": t, "role": "charge"}, legendgroup=label))
        fig.add_trace(
            go.Scatter(x=q, y=discharge, mode="lines", name=f"Cycle {label} discharge", meta={"seq": t, "role": "discharge"},
                       legendgroup=label, showlegend=False)
        )  # fmt: skip
    fig.update_xaxes(title_text=f"Specific capacity{THIN}/{THIN}mAh{THIN}g<sup>{MINUS}1</sup>", range=[0, 160])
    fig.update_yaxes(title_text=f"Potential{THIN}/{THIN}V{THIN}vs{THIN}Li<sup>+</sup>/Li", range=[3.0, 4.5])
    fig.update_layout(showlegend=True)
    return fig


def nyquist() -> go.Figure:
    """Two impedance spectra (semicircle + diffusion tail), equal axes."""
    fig = go.Figure()
    for i, (r0, rct, c) in enumerate(((4.0, 22.0, 0.9), (4.5, 40.0, 0.88))):
        theta = np.linspace(0.0, np.pi, 28)
        re_arc = r0 + rct / 2 * (1 - np.cos(theta))
        im_arc = c * rct / 2 * np.sin(theta)
        tail_re = r0 + rct + np.linspace(0.0, 25.0, 9)[1:]
        tail_im = np.linspace(0.0, 22.0, 9)[1:]
        fig.add_trace(
            go.Scatter(x=np.r_[re_arc, tail_re], y=np.r_[im_arc, tail_im], mode="lines+markers", name=["Pristine", "10 cycles"][i],
                       meta={"series": i})
        )  # fmt: skip
    fig.update_xaxes(title_text=f"Z{PRIME}{THIN}/{THIN}Ω", range=[0, 95], constrain="domain")
    fig.update_yaxes(title_text=f"{MINUS}Z{DPRIME}{THIN}/{THIN}Ω", range=[0, 40], scaleanchor="x", scaleratio=1)
    fig.update_layout(showlegend=True)
    return fig


def xrd_pattern() -> go.Figure:
    """A powder pattern (peaks + noise) with reflection ticks under it. Noise is seeded: the plot is identical on every call."""
    rng = np.random.default_rng(7)
    tt = np.linspace(10.0, 60.0, 1200)
    peaks = ((18.7, 100.0, 0.12), (31.2, 55.0, 0.14), (36.9, 85.0, 0.13), (44.8, 40.0, 0.16), (59.0, 30.0, 0.2))
    y = np.full_like(tt, 12.0)
    for pos, h, w in peaks:
        y += h * np.exp(-0.5 * ((tt - pos) / w) ** 2)
    y += rng.normal(0.0, 1.2, tt.size)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=tt, y=y, mode="lines", name="Measured", meta={"series": 0}))
    ticks = [p[0] for p in peaks]
    fig.add_trace(
        go.Scatter(x=ticks, y=[-8.0] * len(ticks), mode="markers", name="Reference", meta={"role": "ticks"}, marker={"symbol": "line-ns-open"})
    )  # fmt: skip
    fig.update_xaxes(title_text=f"2θ{THIN}/{THIN}°", range=[10, 60])
    fig.update_yaxes(title_text=f"Intensity{THIN}/{THIN}counts", range=[-18, 125])
    fig.update_layout(showlegend=True)
    return fig


def rate_capability() -> go.Figure:
    """Discharge capacity per cycle at five C-rates (one categorical colour each)."""
    fig = go.Figure()
    rates = ("C/10", "C/5", "C/2", "1C", "2C")
    caps = (148.0, 142.0, 131.0, 118.0, 99.0)
    for i, (rate, cap) in enumerate(zip(rates, caps, strict=True)):
        cycles = np.arange(i * 5 + 1, i * 5 + 6)
        values = cap - np.arange(5) * 0.35
        fig.add_trace(go.Scatter(x=cycles, y=values, mode="lines+markers", name=rate, meta={"series": i}))
    fig.update_xaxes(title_text="Cycle number", range=[0, 26])
    fig.update_yaxes(title_text=f"Discharge capacity{THIN}/{THIN}mAh{THIN}g<sup>{MINUS}1</sup>", range=[80, 160])
    fig.update_layout(showlegend=True)
    return fig


#: (key, title, builder) in preview order
SAMPLES: tuple[tuple[str, str, Callable[[], go.Figure]], ...] = (
    ("profile", "Voltage profile", voltage_profile),
    ("nyquist", "Nyquist", nyquist),
    ("xrd", "XRD pattern", xrd_pattern),
    ("rate", "Rate capability", rate_capability),
)
