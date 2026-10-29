"""Phase evolution, two-phase fixture: weak fit, not detected, overlapped and out of range in one figure, rendered in the browser.

The figure is built from synthetic ``PhaseLine`` data (``test_xrd_evolution._fixture_lines``-style) and shown in a bare Plotly page, so
the claims come from the Plotly DOM; the screenshot goes to ``test-artifacts/phase_evolution_fixture.png``."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from kabal.ui import xrd_plots as xp
from tests.test_visual_xrd import ARTIFACTS, configure_page, enforce_test_timeout  # noqa: F401  (autouse fixtures)

pytestmark = [pytest.mark.visual]

NAN = float("nan")


def _lines() -> list[xp.PhaseLine]:
    # six scans in the order measured: discharge, discharge, charge, charge, state unknown, charge
    a = xp.PhaseLine(
        "Li2S",
        "#1f77b4",
        "45.19° {220}",
        [0.03, 0.9, 1.0, 0.0, NAN, NAN],
        [0.06, 0.08, 0.08, 0.0, NAN, NAN],
        ["detected", "detected", "detected", "not_detected", "overlapped", "out_of_range"],
        ["", "", "", "", "VS2", ""],
        [3.0, 90.0, 100.0, 0.0, NAN, NAN],
        [6.0, 8.0, 8.0, 0.0, NAN, NAN],
        ["", "", "", "", "", "reflection 45.19° is outside the measured 2θ range (20.0–40.0°)"],
    )
    b = xp.PhaseLine(
        "VS2",
        "#d62728",
        "15.40° {001}",
        [0.2, 0.35, 0.5, 0.8, 0.7, 1.0],
        [0.04, 0.04, 0.04, 0.05, 0.05, 0.05],
        ["detected"] * 6,
        [""] * 6,
        [20.0, 35.0, 50.0, 80.0, 70.0, 100.0],
        [4.0, 4.0, 4.0, 5.0, 5.0, 5.0],
        [""] * 6,
    )
    return [a, b]


def test_visual_two_phase_fixture_shows_every_kind_of_point(page: Page) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    legs = ["discharge", "discharge", "charge", "charge", "", "charge"]
    fig = xp.build_phase_evolution_figure(
        [3.0, 2.6, 2.2, 2.5, 2.9, 3.3],
        "Potential (V)",
        _lines(),
        "Relative area (largest of each phase = 1)",
        False,
        legs,
    )
    fig.update_layout(width=1100, height=640)
    html = fig.to_html(full_html=True, include_plotlyjs=True, config={"displayModeBar": False})
    try:
        page.set_content(html)
        page.wait_for_selector(".js-plotly-plot .legend", timeout=20000)
        info = page.evaluate(
            """() => {
                const gd = document.querySelector('.js-plotly-plot');
                const yr = gd._fullLayout.yaxis.range;
                return {
                    traces: gd.data.map(d => ({name: d.name, y: d.y ? Array.from(d.y) : []})),
                    yrange: yr,
                    legend: Array.from(gd.querySelectorAll('.legend .legendtext')).map(e => e.textContent),
                    errbars: gd.querySelectorAll('.errorbar').length,
                    below_zero_ticks: Array.from(gd.querySelectorAll('.ytick text')).map(e => e.textContent).filter(t => t.startsWith('-') || t.startsWith('−')),
                };
            }"""
        )
        assert info["yrange"][0] < 0 and not info["below_zero_ticks"], (
            info
        )  # a strip below 0, with no tick labels in it
        legend = " | ".join(info["legend"])
        for key in ("charge", "discharge", "state unknown", "weak fit", "not detected", "overlapped", "out of range"):
            assert key in legend, (key, legend)
        names = [t["name"] for t in info["traces"]]
        assert "Li2S · 45.19° {220} (out of range)" in names and "Li2S · 45.19° {220} (overlapped)" in names
        assert "Li2S · 45.19° {220} (not detected)" in names
        assert info["errbars"] > 0
        page.screenshot(path=str(ARTIFACTS / "phase_evolution_fixture.png"))
    finally:
        page.close()
