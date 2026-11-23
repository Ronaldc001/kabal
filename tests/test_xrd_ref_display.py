"""Round 1123e, how the reference phases are shown on the XRD figures:

1. "Reference sticks: Show | Hide" (default Show, stored in the PlotSpec): hidden, the reference lanes are not drawn and the patterns take
   their height; the identification symbols and their legend stay.
2. The lane names are inside the frame, left-aligned just above their sticks, at about 0.8 × the tick-label size, on a translucent
   white; no right margin is kept for them.
3. No "(measured)" in any displayed phase name (legend, lanes, the markers' hover title): the source (measured pattern / CIF, file,
   lattice) is only in the hover (and the phase list); a name typed in "Edit legend" reaches the lane name too.
4. ☆ panels draw what the view draws.

Written in round 1123e, NOT run in that round (run tonight from ``test-artifacts/logs/2026-11-23/1123e_tonight.txt``)."""

from __future__ import annotations

import json

import numpy as np
import pytest

from kabal.core import plotspec as ps
from kabal.core.xrd.phases import StickPattern
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd_service import cif_lattice_text
from kabal.ui import xrd_plots as xp
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from kabal.ui.app_style import apply_legend_names
from kabal.ui.panel_render import RenderResult
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)
from tests.test_xrd_compare_figures import PROFILE, project  # noqa: F401  (fixture)

IDENTIFY = {"enabled": True, "show_unidentified": False}


def _refs(fig) -> list:
    return [t for t in fig.data if isinstance(t.meta, dict) and t.meta.get("kabal_ref")]


def _lane_names(fig) -> list:
    return [a for a in fig.layout.annotations if str(a.name or "").startswith(xp.REF_LABEL)]


def _marks(fig) -> list:
    return [t for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta]


def _stick(name: str = "Si list", info: str = "") -> StickPattern:
    tt = np.array([28.44, 47.30, 56.12])
    return StickPattern(name, tt, 1.5406 / (2 * np.sin(np.radians(tt / 2))), np.array([100.0, 55.0, 30.0]), ["111", "220", "311"], 1.5406,
                        "peaklist", info)  # fmt: skip


def _trace(i: int = 0) -> xp.Trace:
    tt = np.linspace(20.0, 60.0, 2001)
    return xp.Trace(
        f"scan {i}", tt, 0.05 + np.exp(-((tt - 28.44) ** 2) / 0.01) + 0.5 * np.exp(-((tt - 47.3) ** 2) / 0.01), None
    )


# ------------------------------------------------------------------------------------------------------------ the builders


def test_the_pattern_figure_without_sticks_has_no_ref_panel_and_the_traces_take_the_full_height() -> None:
    shown = xp.build_pattern_figure([_trace()], sticks=[(_stick(), "#1f77b4")])
    hidden = xp.build_pattern_figure([_trace()], sticks=None)
    assert "yaxis2" in shown.layout.to_plotly_json() and shown.layout.yaxis2.title.text == "ref."
    assert shown.layout.yaxis.domain[0] > 0.05  # the patterns sit above the ref. panel
    assert "yaxis2" not in hidden.layout.to_plotly_json() and list(hidden.layout.yaxis.domain or [0.0, 1.0]) == [
        0.0,
        1.0,
    ]
    assert not _refs(hidden) and not _lane_names(hidden)


def test_lane_names_are_inside_the_frame_small_and_translucent() -> None:
    fig = xp.build_pattern_figure([_trace()], sticks=[(_stick(), "#1f77b4"), (_stick("Li2S"), "#d62728")])
    names = _lane_names(fig)
    assert {a.text for a in names} == {"Si list", "Li2S"}
    for a in names:
        assert (
            a.xref == "x2 domain"
            and a.yref == "y2"
            and a.xanchor == "left"
            and 0.0 <= a.x < 0.05
            and a.yanchor == "bottom"
        )
        assert a.font.size == xp.REF_LABEL_SIZE and "rgba" in str(a.bgcolor)
    assert fig.layout.margin.r <= 40  # nothing kept at the right for them


@pytest.mark.parametrize("side_labels", [False, True])
def test_the_cascade_keeps_no_right_margin_for_lane_names(side_labels: bool) -> None:
    ticks = None if side_labels else [("A", False), ("B", False)]
    fig = xp.build_cascade_figure(
        [_trace(0), _trace(1)], sticks=[(_stick(), "#1f77b4")], y_ticks=ticks, side_labels=side_labels
    )
    lane = _lane_names(fig)
    assert len(lane) == 1 and lane[0].xref == "x domain" and lane[0].x < 0.05 and lane[0].xanchor == "left"
    assert fig.layout.margin.r == (190 if side_labels else 40)  # only the scans' own names may use the right margin
    assert not [a for a in fig.layout.annotations if a.text == "Si list" and a.xref == "paper"]


def test_the_ordered_stack_keeps_no_right_margin_for_lane_names() -> None:
    items = [xp.OrderedPattern(_trace(i), 0.5 * i, f"D {i}", tick=f"D {i}.00 V") for i in range(3)]
    fig = xp.build_soc_ordered_figure(items, None, sticks=[(_stick(), "#1f77b4")], side_labels=False)
    assert fig.layout.margin.r == 40 and _lane_names(fig)[0].xanchor == "left"


def test_the_stick_hover_is_compact_name_hkl_position_intensity_file() -> None:
    from dataclasses import replace

    st = replace(_stick("LPSCl", "CIF · LPSCl.cif · a = 9.86 Å"), file="LPSCl.cif")
    fig = xp.build_cascade_figure([_trace()], sticks=[(st, "#1f77b4")])
    tr = _refs(fig)[0]
    text = tr.hovertext[0]  # 1123i: compact: name, hkl, position (and d), relative intensity, file name only
    assert tr.name == "LPSCl" and "<b>LPSCl</b>" in text and "(111)" in text and "2θ 28.440°" in text and "I 100 %" in text
    assert "LPSCl.cif" in text and "a = 9.86" not in text and "CIF ·" not in text


def test_edit_legend_renames_the_phase_everywhere() -> None:
    tr = _trace()
    tr.marks = [xp.PeakMark(28.44, [("Si list", "#1f77b4", "circle", False)], "2θ 28.440°", keys=["REF-1"])]
    fig = xp.build_cascade_figure([tr], sticks=[(_stick(), "#1f77b4")])
    apply_legend_names(fig, {xp.phase_key("Si list"): "Silicon"})
    assert [t.name for t in _marks(fig)] == ["Silicon"] and [t.name for t in _refs(fig)] == ["Silicon"]
    assert [a.text for a in _lane_names(fig)] == ["Silicon"]


def test_cif_lattice_text() -> None:
    assert (
        cif_lattice_text("_cell_length_a 5.4309(2)\n_cell_length_b 5.4309\n_cell_length_c 5.4309\n") == "a = 5.4309 Å"
    )
    assert (
        cif_lattice_text("_cell_length_a 3.2\n_cell_length_b 4.1\n_cell_length_c 5.0\n")
        == "a = 3.2, b = 4.1, c = 5.0 Å"
    )
    assert cif_lattice_text("data_x\n") == ""


# --------------------------------------------------------------------------------------------------- the views' figures


def test_hidden_sticks_keep_the_phase_markers_and_their_legend(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, ref = project
    prm = ProcessingParams(normalise="max")
    for fn in (
        lambda show: xr.figure_compare(svc, ids, prm, references=[ref], show_sticks=show),
        lambda show: xr.figure_cascade(svc, ids, prm, references=[ref], identify=IDENTIFY, show_sticks=show),
        lambda show: xr.figure_soc(
            svc, ids, prm, profile=PROFILE, references=[ref], identify=IDENTIFY, show_sticks=show
        ),
        lambda show: xr.figure_soc(svc, ids, prm, references=[ref], order="path", identify=IDENTIFY, show_sticks=show),
    ):
        on, off = fn(True).figure, fn(False).figure
        assert _refs(on) and _lane_names(on)
        assert not _refs(off) and not _lane_names(off)
    cas = xr.figure_cascade(svc, ids, prm, references=[ref], identify=IDENTIFY, show_sticks=False).figure
    assert _marks(cas) and any(t.showlegend for t in _marks(cas)) and cas.layout.showlegend is True
    pat = xr.figure_pattern(svc, ids[0], prm, references=[ref], identify=IDENTIFY, show_sticks=False).figure
    assert "yaxis2" not in pat.layout.to_plotly_json() and _marks(pat)


def test_no_measured_suffix_in_any_label(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, ref = project
    measured = "scan:" + ids[0]
    prm = ProcessingParams(normalise="max")
    figs = [
        xr.figure_cascade(svc, ids, prm, references=[ref, measured], identify=IDENTIFY).figure,
        xr.figure_cascade(svc, ids, prm, references=[measured], measured_mode="pattern").figure,
        xr.figure_compare(svc, ids, prm, references=[ref, measured]).figure,
        xr.figure_soc(svc, ids, prm, profile=PROFILE, references=[measured], identify=IDENTIFY).figure,
    ]
    for fig in figs:
        texts = [t.name or "" for t in fig.data] + [a.text or "" for a in fig.layout.annotations]
        texts += [str(t.hovertemplate or "").split("<extra>")[-1] for t in fig.data]  # the hover titles
        assert not [t for t in texts if "(measured)" in t or "(CIF)" in t], texts
    scan_name = svc.store.require_scan(ids[0]).name
    # 1123j: sticks by default; the profile (opted in above, figs[1]) and the sticks both name the file in their compact hover
    file = svc.reference_file(measured)
    assert any(t.name == scan_name and file in t.hovertext[0] for t in _refs(figs[0]))  # sticks (the default)
    assert any(t.name == scan_name and file in t.hovertemplate for t in _refs(figs[1]))  # the opted-in profile
    assert svc.reference_name(measured) == scan_name and svc.reference_source(measured).startswith("measured pattern")
    assert svc.reference_source(ref).startswith("peak list")


# ------------------------------------------------------------------------------------------------------- PlotSpec and panels


def test_plotspec_round_trip_and_old_panels_show_the_sticks() -> None:
    for kind in ("xrd_pattern", "xrd_compare", "xrd_cascade", "xrd_soc"):
        old = ps.parse(json.dumps({"spec_version": ps.SPEC_VERSION, "kind": kind, "experiments": [{"id": "S1"}]}))
        assert old.ok and old.spec.display["show_sticks"] is True, kind
        new = ps.parse(json.dumps({"spec_version": ps.SPEC_VERSION, "kind": kind, "experiments": [{"id": "S1"}],
                                   "display": {"show_sticks": False}}))  # fmt: skip
        assert new.ok and new.spec.display["show_sticks"] is False
        assert ps.parse(ps.to_json(new.spec)).spec == new.spec


def test_a_panel_draws_the_sticks_as_its_spec_says(project) -> None:  # noqa: F811
    _db, cat, svc, ids, ref = project
    for show in (True, False):
        spec = xr.make_spec(svc, "xrd_cascade", ids, ProcessingParams(normalise="max"),
                            {"normalise": "max", "references": [ref], "show_sticks": show}, {})  # fmt: skip
        res = RenderResult("xrd_cascade")
        xr.render_xrd_spec(spec, cat, res)
        assert bool(_refs(res.figure)) is show and bool(_lane_names(res.figure)) is show


def test_the_compare_toggle_shows_for_figures_with_lanes_and_travels_in_the_spec(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    x.reload_references()
    cv._one_plot_selector.value = "XRD cascade"
    x.refs.value = list(x.refs.options.values())[:1]
    assert x.show_sticks.visible and x.show_sticks.value is True
    assert _refs(cv._one_plot_pane.object)
    x.show_sticks.value = False
    assert not _refs(cv._one_plot_pane.object)
    spec = x.to_spec(with_provenance=False)
    assert spec.display["show_sticks"] is False
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.show_sticks.value = True
    x.apply_spec(parsed.spec)
    assert x.show_sticks.value is False
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert not x.show_sticks.visible
