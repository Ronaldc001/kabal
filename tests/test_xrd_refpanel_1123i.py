"""Round 1123i: the reference phases for visual identification: stick height × / scale / minimum height / panel height, guide lines
through the whole plot, measured references as sticks by default (1123j: the profile is an opt-in), the compact hover, and "Show vertical scale factor".

Written in round 1123i, NOT run in that round (run tonight from ``test-artifacts/logs/2026-11-23/1123hi_tonight.txt``)."""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

from kabal.core import plotspec as ps
from kabal.core.xrd import stick_display as sd
from kabal.core.xrd.phases import StickPattern
from kabal.core.xrd.processing import ProcessingParams
from kabal.ui import xrd_plots as xp
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from kabal.ui.panel_render import RenderResult
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)
from tests.test_xrd_compare_figures import PROFILE, project  # noqa: F401  (fixture)

TT = np.linspace(20.0, 60.0, 2001)
INTEN = np.array([100.0, 40.0, 4.0, 1.0])


def _stick(key: str = "REF-A", name: str = "Alpha") -> StickPattern:
    tt = np.array([28.44, 33.0, 47.30, 56.12])
    d = 1.5406 / (2 * np.sin(np.radians(tt / 2)))
    return StickPattern(name, tt, d, INTEN.copy(), ["111", "200", "220", "311"], 1.5406, "cif", "", key, f"{name}.cif")


def _trace(i: int = 0) -> xp.Trace:
    return xp.Trace(f"scan {i}", TT, 0.05 + np.exp(-((TT - 28.44) ** 2) / 0.005), None)


def _stick_tops(fig) -> list[np.ndarray]:
    """Per reference trace: the heights of its sticks above their base (the y pairs base, top)."""
    out = []
    for t in fig.data:
        if isinstance(t.meta, dict) and t.meta.get("kabal_ref") and len(t.y) % 3 == 0 and t.y[2] is None:
            ys = np.array([v for v in t.y if v is not None], dtype=float).reshape(-1, 2)
            out.append(ys[:, 1] - ys[:, 0])
    return out


def _guides(fig) -> list:
    return [s for s in fig.layout.shapes if str(s.name or "").startswith("kabal-guide|")]


# --------------------------------------------------------------------------------------------------------------------- core


def test_stick_heights_scale_factor_minimum_and_clip() -> None:
    rel = INTEN / 100.0
    assert sd.stick_heights(INTEN, sd.RefDisplay(min_pct=0.0)) == pytest.approx(rel)
    assert sd.stick_heights(INTEN, sd.RefDisplay(scale="sqrt", min_pct=0.0)) == pytest.approx(np.sqrt(rel))
    log = sd.stick_heights(INTEN, sd.RefDisplay(scale="log", min_pct=0.0))
    assert log[0] == pytest.approx(1.0) and np.all(np.diff(log) < 0) and log[3] > rel[3]
    assert sd.stick_heights(INTEN, sd.RefDisplay())[3] == pytest.approx(0.10)  # the 10 % minimum
    tall = sd.stick_heights(INTEN, sd.RefDisplay(height=5.0, min_pct=0.0))
    assert tall.max() == 1.0 and tall[1] == 1.0 and tall[2] == pytest.approx(0.2)  # × 5, clipped to the row
    assert sd.profile_heights(np.array([0.0, 0.25, 1.0]), sd.RefDisplay(scale="sqrt")) == pytest.approx([0.0, 0.5, 1.0])
    assert list(sd.guide_mask(INTEN, 5.0)) == [True, True, False, False]


def test_ref_display_defaults_and_clamps() -> None:
    assert sd.ref_display_of(None) == sd.RefDisplay()
    d = sd.ref_display_of(
        {
            "stick_height": 50,
            "stick_scale": "bogus",
            "stick_min": -3,
            "panel_height": "large",
            "guides": ["R"],
            "guide_pct": 7,
        }
    )
    assert (d.height, d.scale, d.min_pct, d.panel, d.guides, d.guide_pct) == (10.0, "linear", 0.0, "large", ("R",), 7.0)
    assert d.panel_factor == sd.PANEL_FACTOR["large"]


# ------------------------------------------------------------------------------------------------------------------ builders


@pytest.mark.parametrize("builder", ["cascade", "pattern", "ordered"])
def test_the_builders_draw_the_sticks_with_the_chosen_height_and_scale(builder: str) -> None:
    def build(disp: dict) -> object:
        if builder == "cascade":
            return xp.build_cascade_figure([_trace()], sticks=[(_stick(), "#1f77b4")], ref_display=disp)
        if builder == "pattern":
            return xp.build_pattern_figure([_trace()], sticks=[(_stick(), "#1f77b4")], ref_display=disp)
        return xp.build_soc_ordered_figure([xp.OrderedPattern(_trace(), 0.5, "D 0")], None, sticks=[(_stick(), "#1f77b4")],
                                           side_labels=False, ref_display=disp)  # fmt: skip

    lin = _stick_tops(build({"stick_min": 0}))[0]
    sq = _stick_tops(build({"stick_scale": "sqrt", "stick_min": 0}))[0]
    assert lin / lin[0] == pytest.approx(INTEN / 100.0) and sq / sq[0] == pytest.approx(np.sqrt(INTEN / 100.0))
    floor = _stick_tops(build({}))[0]
    assert floor[3] / floor[0] == pytest.approx(0.10)  # minimum height 10 % of the row


def test_the_panel_height_changes_the_reference_rows() -> None:
    small = xp.build_pattern_figure([_trace()], sticks=[(_stick(), "#1f77b4")], ref_display={"panel_height": "small"})
    large = xp.build_pattern_figure([_trace()], sticks=[(_stick(), "#1f77b4")], ref_display={"panel_height": "large"})
    span = lambda f: f.layout.yaxis2.domain[1] - f.layout.yaxis2.domain[0]
    assert span(large) > span(small)
    c_small = xp.build_cascade_figure([_trace()], sticks=[(_stick(), "#1f77b4")], ref_display={"panel_height": "small"})
    c_large = xp.build_cascade_figure([_trace()], sticks=[(_stick(), "#1f77b4")], ref_display={"panel_height": "large"})
    assert c_large.layout.yaxis.range[0] < c_small.layout.yaxis.range[0]  # taller rows reach further down


def test_guide_lines_per_phase_through_the_plot_under_the_traces() -> None:
    sticks = [(_stick("REF-A", "Alpha"), "#1f77b4"), (_stick("REF-B", "Beta"), "#d62728")]
    off = xp.build_cascade_figure([_trace()], sticks=sticks)
    assert not _guides(off)  # off by default
    fig = xp.build_cascade_figure([_trace()], sticks=sticks, ref_display={"guides": ["REF-A"], "guide_pct": 5.0})
    g = _guides(fig)
    assert len(g) == 2 and all(s.name == "kabal-guide|REF-A" for s in g)  # the reflections above 5 % of the strongest
    assert all(
        s.layer == "below" and s.line.dash == "dash" and s.line.color == "#1f77b4" and s.yref == "y domain" for s in g
    )
    assert all(s.y0 == 0.0 and s.y1 == 1.0 for s in g)  # through the whole plot
    both = xp.build_cascade_figure(
        [_trace()], sticks=sticks, ref_display={"guides": ["REF-A", "REF-B"], "guide_pct": 1.0}
    )
    assert len(_guides(both)) == 8
    pat = xp.build_pattern_figure([_trace()], sticks=sticks, ref_display={"guides": ["REF-B"]})
    assert _guides(pat) and all(s.yref == "paper" for s in _guides(pat))
    assert not [a for a in fig.layout.annotations if "guide" in str(a.name or "")]  # shapes, no text


def test_the_compact_hover_of_sticks_and_profiles() -> None:
    fig = xp.build_cascade_figure([_trace()], sticks=[(_stick(), "#1f77b4")], axis="2theta")
    text = next(t for t in fig.data if isinstance(t.meta, dict) and t.meta.get("kabal_ref")).hovertext[0]
    assert (
        text.startswith("<b>Alpha</b>")
        and "(111)" in text
        and "2θ 28.440°" in text
        and "d 3.1" in text
        and "I 100 %" in text
    )
    assert text.endswith("Alpha.cif") and "/" not in text.split("<br>")[-1]
    band = ("Measured", np.linspace(20, 60, 400), np.linspace(0, 1, 400), None, "#2ca02c", "pristine.xy")
    prof = xp.build_cascade_figure([_trace()], bands=[band])
    tr = next(t for t in prof.data if isinstance(t.meta, dict) and t.meta.get("kabal_ref"))
    assert (
        "<b>Measured</b>" in tr.hovertemplate
        and "pristine.xy" in tr.hovertemplate
        and "I %{customdata" in tr.hovertemplate
    )


def test_the_profile_uses_the_height_and_scale_without_a_minimum() -> None:
    band = ("Measured", np.linspace(20, 60, 401), np.linspace(0, 1, 401) ** 2, None, "#2ca02c", "m.xy")
    lin = xp.build_cascade_figure([_trace()], bands=[band], ref_display={"stick_min": 50})
    sq = xp.build_cascade_figure([_trace()], bands=[band], ref_display={"stick_scale": "sqrt"})
    yl = np.asarray(next(t for t in lin.data if t.meta and t.meta.get("kabal_ref")).y, dtype=float)
    ys = np.asarray(next(t for t in sq.data if t.meta and t.meta.get("kabal_ref")).y, dtype=float)
    assert yl[0] == pytest.approx(yl.min())  # no minimum on a profile: it starts at its base
    assert (ys[200] - ys[0]) / (ys[-1] - ys[0]) == pytest.approx(0.5, abs=0.02)  # √ of 0.25


# ------------------------------------------------------------------------------------------------------- the views' figures


def test_measured_references_are_sticks_by_default_and_a_profile_only_when_chosen(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, _ref = project
    measured = "scan:" + ids[0]
    prm = ProcessingParams(normalise="max")
    default = xr.figure_cascade(svc, ids, prm, references=[measured]).figure
    sticks = xr.figure_cascade(svc, ids, prm, references=[measured], measured_mode="pattern").figure
    ref = lambda f: next(t for t in f.data if isinstance(t.meta, dict) and t.meta.get("kabal_ref"))
    assert len(ref(sticks).x) > 10 * len(ref(default).x)  # opted in: a profile; by default a handful of sticks
    assert ps.default_spec("xrd_cascade", [ps.ExperimentRef("S1", "s")]).display["measured_mode"] == "sticks"


def test_views_and_panels_draw_the_reference_panel_alike(project) -> None:  # noqa: F811
    _db, cat, svc, ids, ref = project
    prm = ProcessingParams(normalise="max")
    disp = {
        "stick_height": 2.0,
        "stick_scale": "sqrt",
        "stick_min": 20.0,
        "panel_height": "large",
        "guides": [ref],
        "guide_pct": 5.0,
    }
    direct = xr.figure_cascade(svc, ids, prm, references=[ref], ref_display=disp).figure
    assert _guides(direct)
    spec = xr.make_spec(svc, "xrd_cascade", ids, prm, {"normalise": "max", "references": [ref], **disp}, {})
    res = RenderResult("xrd_cascade")
    xr.render_xrd_spec(spec, cat, res)
    assert np.concatenate(_stick_tops(res.figure)) == pytest.approx(np.concatenate(_stick_tops(direct)))
    assert len(_guides(res.figure)) == len(_guides(direct))
    soc = xr.figure_soc(svc, ids, prm, profile=PROFILE, references=[ref], ref_display=disp).figure
    assert _guides(soc) and all(s.yref.endswith("domain") for s in _guides(soc))


def test_plotspec_round_trip_and_old_panels() -> None:
    fields = {"stick_height": 4.0, "stick_scale": "log", "stick_min": 0.0, "panel_height": "small", "guides": ["REF-1"], "guide_pct": 2.5,
              "show_scale": True}  # fmt: skip
    for kind in ("xrd_cascade", "xrd_soc"):
        got = ps.parse(
            json.dumps(
                {"spec_version": ps.SPEC_VERSION, "kind": kind, "experiments": [{"id": "S1"}], "display": fields}
            )
        )
        assert got.ok, got.issues
        assert {k: got.spec.display[k] for k in fields} == fields
        assert ps.parse(ps.to_json(got.spec)).spec == got.spec
    for kind in ("xrd_pattern", "xrd_compare", "xrd_cascade", "xrd_soc"):
        old = ps.parse(json.dumps({"spec_version": ps.SPEC_VERSION, "kind": kind, "experiments": [{"id": "S1"}]}))
        d = old.spec.display
        assert (d["stick_height"], d["stick_scale"], d["stick_min"], d["panel_height"], d["guides"], d["guide_pct"]) == (
            1.0, "linear", 10.0, "medium", [], 5.0,
        )  # fmt: skip


# ----------------------------------------------------------------------------------------------------------- Compare controls


def test_the_compare_controls_travel_in_the_spec(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    x.reload_references()
    cv._one_plot_selector.value = "XRD cascade"
    ref = next(iter(x.refs.options.values()))
    x.refs.value = [ref]
    rd = x.refdisp
    assert rd.box.visible and rd.scale.value == "linear" and rd.min_height.value == 10.0 and rd.panel.value == "medium"
    assert list(rd.guides.options.values()) == [ref] and rd.guides.value == []
    assert x.meas_mode.value == "sticks" and not x.show_scale.value  # sticks and no scale note by default
    rd.scale.value, rd.height.value, rd.guides.value = "sqrt", 3.0, [ref]
    fig = cv._one_plot_pane.object
    assert _guides(fig)
    x.show_scale.value = True
    spec = x.to_spec(with_provenance=False)
    d = spec.display
    assert d["stick_scale"] == "sqrt" and d["stick_height"] == 3.0 and d["guides"] == [ref] and d["show_scale"] is True
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    rd.scale.value, rd.guides.value, x.show_scale.value = "linear", [], False
    x.apply_spec(parsed.spec)
    assert rd.scale.value == "sqrt" and rd.guides.value == [ref] and x.show_scale.value is True
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert not rd.box.visible


def test_phase_markers_stay_optional_per_phase(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    x.reload_references()
    cv._one_plot_selector.value = "XRD cascade"
    x.refs.value = list(x.refs.options.values())[:1]
    x.identify.enabled.value = True
    assert set(x.identify._phase_toggles) == set(x.refs.value)  # one show / hide toggle per phase (1123d)


def test_stick_pattern_carries_key_and_file_name_only(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, ref = project
    scan = svc.store.require_scan(ids[0])
    st, _color = xr.reference_sticks(svc, [ref], scan, (20.0, 60.0), [])[0]
    assert st.key == ref and st.file == "si.csv" and "/" not in st.file and "\\\\" not in st.file
    st2 = replace(st, file="")
    fig = xp.build_cascade_figure([_trace()], sticks=[(st2, "#000")])
    assert not next(t for t in fig.data if t.meta and t.meta.get("kabal_ref")).hovertext[0].endswith("<br>")


# ------------------------------------------------------------------------------------------------------------- round 1123j


def test_lane_names_have_a_left_padding_inside_the_frame() -> None:
    for fig in (
        xp.build_pattern_figure([_trace()], sticks=[(_stick(), "#1f77b4")]),
        xp.build_cascade_figure([_trace()], sticks=[(_stick(), "#1f77b4")]),
    ):
        lane = [a for a in fig.layout.annotations if str(a.name or "").startswith(xp.REF_LABEL)]
        assert lane and all(
            a.x == xp.REF_LABEL_X and a.xshift == xp.REF_LABEL_PAD_PX > 0 and a.xanchor == "left" for a in lane
        )
        assert all(
            a.xref.endswith("domain") for a in lane
        )  # inside the frame, never over the axis line or the tick labels


def test_todays_saved_panels_with_the_profile_default_are_reset_to_sticks(project) -> None:  # noqa: F811
    from dataclasses import replace

    from kabal.storage.dashboards import DashboardStore, reset_profile_default

    _db, cat, svc, ids, ref = project
    store = DashboardStore(cat)
    d = store.create_dashboard("XRD")
    prm = ProcessingParams(normalise="max")
    base = {"normalise": "max", "references": [ref]}
    profile = xr.make_spec(svc, "xrd_cascade", ids, prm, {**base, "measured_mode": "pattern"}, {})
    keep = xr.make_spec(svc, "xrd_cascade", ids, prm, {**base, "measured_mode": "sticks"}, {})
    p_profile = store.add_panel(d.dashboard_id, profile, w=1, h=1)
    p_keep = store.add_panel(d.dashboard_id, keep, w=1, h=1)
    assert reset_profile_default(store, day="1999-01-01") == 0  # another day: left as the user chose
    assert store.get_panel(p_profile.panel_id).load_spec().spec.display["measured_mode"] == "pattern"
    day = str(p_profile.created_at)[:10]
    assert reset_profile_default(store, day=day) == 1
    assert store.get_panel(p_profile.panel_id).load_spec().spec.display["measured_mode"] == "sticks"
    assert store.get_panel(p_keep.panel_id).load_spec().spec.display["measured_mode"] == "sticks"
    assert replace(profile, title=None).display["measured_mode"] == "pattern"  # the original spec object is untouched
