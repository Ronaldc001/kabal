"""Phase 8d step F1: ``apply_template`` (templates -> Plotly layout / traces) and the synthetic sample plots. Values are read from the figure."""

from __future__ import annotations

from dataclasses import replace

import plotly.graph_objects as go
import pytest

from kabal.core import figure_template as ft
from kabal.ui import figure_samples as samples
from kabal.ui.figure_style import apply_template, categorical_color, figure_size_px, sequential_color

SCREEN, SINGLE, DOUBLE, SLIDE, ORIGIN = ft.BUILTIN_TEMPLATES


def _styled(builder, tpl=SINGLE, scale=1.0) -> go.Figure:
    return apply_template(builder(), tpl, scale)


# ------------------------------------------------------------------------------------------------------------ samples


@pytest.mark.parametrize(("key", "title", "builder"), samples.SAMPLES, ids=lambda x: x if isinstance(x, str) else "")
def test_samples_are_vector_only_deterministic_and_labelled(key, title, builder) -> None:
    a, b = builder(), builder()
    assert [t.type for t in a.data] and all(t.type == "scatter" for t in a.data)  # never scattergl: exports stay vector
    assert [list(t.y) for t in a.data] == [list(t.y) for t in b.data]  # seeded: identical on every call
    assert a.layout.xaxis.title.text and a.layout.yaxis.title.text
    assert title and key


def test_sample_axis_titles_use_real_characters_and_html_tags_not_latex() -> None:
    prof = samples.voltage_profile()
    assert "<sup>−1</sup>" in prof.layout.xaxis.title.text and " / " in prof.layout.xaxis.title.text
    assert "<sup>+</sup>" in prof.layout.yaxis.title.text
    nyq = samples.nyquist()
    assert "Z′" in nyq.layout.xaxis.title.text and "−Z″" in nyq.layout.yaxis.title.text
    assert "$" not in prof.layout.xaxis.title.text  # no MathJax: SVG text must stay text
    assert nyq.layout.yaxis.scaleanchor == "x" and nyq.layout.yaxis.scaleratio == 1  # equal axes


# ------------------------------------------------------------------------------------------------------------ layout


def test_figure_size_follows_the_physical_width_and_aspect() -> None:
    w, h = figure_size_px(SINGLE, 1.0)
    assert (w, h) == (321, 241)  # 8.5 cm at 96 dpi, 4:3
    assert figure_size_px(DOUBLE, 1.0)[0] == 661
    sw, sh = figure_size_px(SLIDE, 1.0)
    assert abs(sw / sh - 16 / 9) < 0.01
    half = figure_size_px(SINGLE, 0.5)
    assert half == (161, 120)


def test_text_sizes_are_real_points_converted_to_px_and_scale_with_the_preview() -> None:
    fig = _styled(samples.xrd_pattern, SCREEN)
    assert fig.layout.xaxis.tickfont.size == pytest.approx(ft.pt_to_px(10.5), abs=0.01)  # 14 px
    assert fig.layout.xaxis.title.font.size == pytest.approx(16.0, abs=0.01)  # 12 pt
    assert fig.layout.legend.font.size == pytest.approx(13.0, abs=0.01)  # 9.75 pt
    small = _styled(samples.xrd_pattern, SCREEN, 0.5)
    assert small.layout.xaxis.tickfont.size == pytest.approx(fig.layout.xaxis.tickfont.size / 2, abs=0.01)
    assert fig.layout.font.family == "Arial, Helvetica, sans-serif"


def test_the_template_font_family_reaches_every_text_element() -> None:
    seg = replace(SCREEN, font=replace(SCREEN.font, family="Segoe UI", fallback="Arial, sans-serif"))
    fig = _styled(samples.voltage_profile, seg)
    stack = '"Segoe UI", Arial, sans-serif'
    assert fig.layout.font.family == stack and fig.layout.xaxis.tickfont.family == stack
    assert fig.layout.yaxis.title.font.family == stack and fig.layout.legend.font.family == stack


def test_frame_box_mirrors_axes_and_left_bottom_does_not() -> None:
    box = _styled(samples.xrd_pattern, SCREEN)
    assert box.layout.xaxis.mirror == "ticks" and box.layout.yaxis.mirror == "ticks" and box.layout.xaxis.showline
    lb = _styled(samples.xrd_pattern, replace(SCREEN, frame=replace(SCREEN.frame, mode="left_bottom")))
    assert lb.layout.xaxis.mirror is False and lb.layout.yaxis.mirror is False


def test_tick_direction_length_and_minor_ticks() -> None:
    fig = _styled(samples.xrd_pattern, SCREEN)
    assert fig.layout.xaxis.ticks == "inside" and fig.layout.xaxis.ticklen == pytest.approx(ft.pt_to_px(6.0), abs=0.01)
    assert not fig.layout.xaxis.minor.ticks  # the screen baseline has no minor ticks
    minor = _styled(samples.xrd_pattern, replace(SCREEN, ticks=replace(SCREEN.ticks, minor=True)))
    assert minor.layout.xaxis.minor.ticks == "inside" and minor.layout.xaxis.minor.ticklen == pytest.approx(ft.pt_to_px(2.0), abs=0.01)
    out = _styled(samples.xrd_pattern, replace(SCREEN, ticks=replace(SCREEN.ticks, direction="out", minor=False)))
    assert out.layout.xaxis.ticks == "outside" and not out.layout.xaxis.minor.ticks


def test_grid_is_off_by_default_and_follows_the_template() -> None:
    assert _styled(samples.xrd_pattern, SCREEN).layout.xaxis.showgrid is False
    on = _styled(samples.xrd_pattern, replace(SCREEN, grid=replace(SCREEN.grid, show=True, colour="#AABBCC")))
    assert on.layout.yaxis.showgrid is True and on.layout.yaxis.gridcolor == "#AABBCC"


def test_background_and_legend_frame() -> None:
    grey = replace(SCREEN, figure=replace(SCREEN.figure, background="#F0F0F0"), legend=replace(SCREEN.legend, frame=True, position="below"))
    fig = _styled(samples.rate_capability, grey)
    assert fig.layout.paper_bgcolor == "#F0F0F0" and fig.layout.plot_bgcolor == "#F0F0F0"
    assert fig.layout.legend.borderwidth > 0 and fig.layout.legend.orientation == "h" and fig.layout.legend.yanchor == "top"
    assert _styled(samples.rate_capability, SCREEN).layout.legend.borderwidth == 0


# -------------------------------------------------------------------------------------------------------------- colours


def test_categorical_series_take_the_palette_in_order_and_cycle() -> None:
    fig = _styled(samples.rate_capability, SCREEN)
    cols = [t.line.color for t in fig.data]
    assert cols == [categorical_color(SCREEN, i) for i in range(5)] == list(ft.OKABE_ITO[:5])
    assert [t.marker.color for t in fig.data] == cols  # markers follow the line colour
    two = replace(SCREEN, palette=replace(SCREEN.palette, categorical=("#111111", "#222222")))
    assert [t.line.color for t in _styled(samples.rate_capability, two).data] == ["#111111", "#222222", "#111111", "#222222", "#111111"]


def test_origin_like_template_changes_the_series_colours() -> None:
    fig = _styled(samples.rate_capability, ORIGIN)
    assert [t.line.color for t in fig.data][:3] == ["#000000", "#FF0000", "#0000FF"]


def test_sequential_colours_run_along_the_truncated_ramp() -> None:
    first, last = sequential_color(SCREEN, 0.0), sequential_color(SCREEN, 1.0)
    assert first != last
    rev = replace(SCREEN, palette=replace(SCREEN.palette, seq_reverse=True))
    assert sequential_color(rev, 0.0) == last and sequential_color(rev, 1.0) == first
    full = replace(SCREEN, palette=replace(SCREEN.palette, seq_hi=1.0))
    assert sequential_color(full, 1.0) != last  # the truncation (0.9) is what keeps the last cycle off pale yellow
    plasma = replace(SCREEN, palette=replace(SCREEN.palette, sequential="plasma"))
    assert sequential_color(plasma, 0.0) != first


def test_charge_and_discharge_share_a_colour_and_discharge_is_dashed() -> None:
    fig = _styled(samples.voltage_profile, SCREEN)
    charge, discharge = fig.data[0], fig.data[1]
    assert charge.line.color == discharge.line.color and charge.line.dash in (None, "solid")
    assert discharge.line.dash == "dash"
    dotted = replace(SCREEN, lines=replace(SCREEN.lines, dash_discharge="dot"))
    assert _styled(samples.voltage_profile, dotted).data[1].line.dash == "dot"
    # three cycles -> three different colours; none of them is red/green coded
    assert len({fig.data[i].line.color for i in (0, 2, 4)}) == 3


def test_line_width_and_marker_size_are_points() -> None:
    fig = _styled(samples.rate_capability, SCREEN)
    assert fig.data[0].line.width == pytest.approx(ft.pt_to_px(1.5), abs=0.01)
    assert fig.data[0].marker.size == pytest.approx(ft.pt_to_px(6.0), abs=0.01)
    thick = _styled(samples.rate_capability, ORIGIN)
    assert thick.data[0].line.width == pytest.approx(ft.pt_to_px(1.8), abs=0.01)


def test_reflection_ticks_stay_black_and_are_never_recoloured() -> None:
    fig = _styled(samples.xrd_pattern, ORIGIN)
    ticks = fig.data[1]
    assert ticks.marker.color == "#000000" and ticks.marker.symbol == "line-ns-open"


def test_a_styled_figure_has_only_svg_traces_and_text_labels() -> None:
    for _k, _t, builder in samples.SAMPLES:
        fig = _styled(builder, SLIDE, 0.3)
        assert all(t.type == "scatter" for t in fig.data)
        assert fig.layout.width == figure_size_px(SLIDE, 0.3)[0]
