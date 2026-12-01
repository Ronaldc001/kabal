"""Round 1123c: the "Vertical scale ×" factor and "Clip at the next trace" of the stacked XRD figures (cascade; "vs state of charge"
in path / acquisition order), the room under the bottom trace, and a label for every trace of the Reaction path.

Written in round 1123c, NOT run in that round (run tonight from ``test-artifacts/logs/2026-11-23/1123c_tonight.txt``)."""

from __future__ import annotations

import json

import numpy as np
import pytest

from kabal.core import plotspec as ps
from kabal.core.xrd import stack_scale as ss
from kabal.core.xrd.model import Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.ui import xrd_plots as xp
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from kabal.ui.panel_render import RenderResult
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)
from tests.test_xrd_path import series  # noqa: F401  (fixture)

TT = np.linspace(10.0, 80.0, 3501)


def _traces(n: int = 4, background: float = 0.0, wavelength: Wavelength | None = None) -> list[xp.Trace]:
    """``n`` normalised patterns (max 1) with seeded noise around ``background`` and one peak each."""
    rng = np.random.default_rng(7)
    out = []
    for i in range(n):
        y = background + 0.02 * rng.standard_normal(TT.size) + np.exp(-((TT - 30.0 - 2 * i) ** 2) / 0.05)
        out.append(xp.Trace(f"scan {i}", TT, y / y.max(), wavelength))
    return out


def _lines(fig) -> list:
    return [t for t in fig.data if t.mode == "lines"]


def _labels(fig) -> list[float]:
    return [a.y for a in fig.layout.annotations if a.name == "kabal-cascade-label"]


def _note(fig) -> list[str]:
    """1123i: the "×k" is shown only with "Show vertical scale factor", appended to the y-axis title ("Reaction path ×5", or "×5"
    alone), never an annotation."""
    import re

    out = []
    for name in ("yaxis", "yaxis2"):
        ax = fig.layout[name] if name in fig.layout.to_plotly_json() or name == "yaxis" else None
        text = str(ax.title.text or "") if ax is not None and ax.title is not None else ""
        m = re.search(r"(?:^|\s)(×[0-9.]+)$", text)
        if m:
            out.append(m.group(1))
    assert not [a for a in fig.layout.annotations if a.name == xp.SCALE_NOTE]
    return out


# ------------------------------------------------------------------------------------------------------------------------ core


def test_clean_scale_tag_and_title() -> None:
    assert ss.clean_scale(None) == 1.0 and ss.clean_scale("") == 1.0 and ss.clean_scale(float("nan")) == 1.0
    assert ss.clean_scale(0.2) == 1.0 and ss.clean_scale(50) == 20.0 and ss.clean_scale("2.5") == 2.5
    assert ss.scale_tag(1) == "" and ss.scale_tag(5) == "×5" and ss.scale_tag(2.5) == "×2.5"
    assert ss.axis_title_with_scale("Intensity (a.u.)", 1.0) == "Intensity (a.u.)"
    assert ss.axis_title_with_scale("Intensity (a.u.)", 4) == "Intensity (a.u.) ×4"


def test_stacked_is_k_times_the_pattern_about_its_baseline_plus_the_offset() -> None:
    y = np.array([0.0, 0.5, 1.0])
    assert ss.stacked(y, 0.0, 5, 2.0) == pytest.approx([2.0, 4.5, 7.0])  # base 0: k × normalised + offset
    assert ss.stacked(y, 0.2, 2, 0.0) == pytest.approx([-0.2, 0.8, 1.8])  # about the baseline
    assert ss.stacked(y, 0.0, 5, 2.0, ceiling=3.0) == pytest.approx([2.0, 3.0, 3.0])  # clipped


# ------------------------------------------------------------------------------------------------------------------------ cascade


@pytest.mark.parametrize("k", [1.0, 3.0, 20.0])
def test_the_factor_scales_every_trace_alike_and_keeps_the_spacing(k: float) -> None:
    traces = _traces()
    one = xp.build_cascade_figure(traces, normalised=True)
    fig = xp.build_cascade_figure(traces, normalised=True, y_scale=k)
    assert _labels(fig) == pytest.approx(_labels(one))  # the baselines (and so the spacing) do not move
    top = fig.layout.yaxis.range[1]
    assert top == pytest.approx(one.layout.yaxis.range[1])  # 1123f: the frame is the one of ×1
    for a, b in zip(_lines(one), _lines(fig), strict=True):
        base = np.percentile(np.asarray(a.y), 5)  # the drawn baseline of that trace (shift included)
        expected = np.minimum(base + k * (np.asarray(a.y) - base), top)  # 1123f: cut at the frame's top edge
        assert np.asarray(b.y) == pytest.approx(expected, abs=1e-6)
        assert list(b.customdata) == pytest.approx(list(a.customdata))  # the hover keeps the values before the factor


def test_the_scale_factor_is_shown_only_when_asked_and_only_in_the_axis_title() -> None:
    traces = _traces()
    assert xp.build_cascade_figure(traces, normalised=True).layout.yaxis.title.text == "Intensity (a.u.) + offset"
    fig = xp.build_cascade_figure(traces, normalised=True, y_scale=5)
    assert fig.layout.yaxis.title.text == "Intensity (a.u.) + offset" and not _note(fig)  # 1123i: off by default
    shown = xp.build_cascade_figure(traces, normalised=True, y_scale=5, show_scale=True)
    assert shown.layout.yaxis.title.text == "Intensity (a.u.) + offset ×5" and _note(shown) == ["×5"]
    ticks = [(f"D {i}.00 V", False) for i in range(4)]
    lab = xp.build_cascade_figure(
        traces, normalised=True, y_scale=5, y_ticks=ticks, y_title="Reaction path", side_labels=False
    )
    assert lab.layout.yaxis.title.text == "Reaction path" and not _note(lab)
    lab = xp.build_cascade_figure(
        traces, normalised=True, y_scale=5, y_ticks=ticks, y_title="Reaction path", side_labels=False, show_scale=True
    )
    assert lab.layout.yaxis.title.text == "Reaction path ×5" and _note(lab) == ["×5"]
    assert not _note(xp.build_cascade_figure(traces, normalised=True, y_ticks=ticks, side_labels=False, show_scale=True))  # ×1


def test_clip_at_the_next_trace_cuts_all_but_the_top_trace() -> None:
    traces = _traces()
    free = xp.build_cascade_figure(traces, normalised=True, y_scale=10, offset=0.5)
    cut = xp.build_cascade_figure(traces, normalised=True, y_scale=10, offset=0.5, clip_next=True)
    lines = _lines(cut)
    for i, tr in enumerate(lines[:-1]):
        base = np.percentile(np.asarray(_lines(free)[i].y), 5)
        assert max(tr.y) <= base + 0.5 + 1e-9  # never above the next trace's baseline
    assert max(lines[-1].y) == pytest.approx(max(_lines(free)[-1].y))  # the top trace has no next trace
    assert xp.build_cascade_figure(traces, normalised=True, offset=0.5).layout.uirevision != cut.layout.uirevision


@pytest.mark.parametrize("axis", ["2theta", "Q", "d"])
def test_every_x_axis(axis: str) -> None:
    wl = Wavelength.from_radiation("Cu", "file")
    fig = xp.build_cascade_figure(_traces(3, wavelength=wl), axis=axis, normalised=True, y_scale=4)
    assert len(_lines(fig)) == 3 and fig.layout.yaxis.title.text == "Intensity (a.u.) + offset"  # 1123i: no scale note


@pytest.mark.parametrize("k", [1.0, 8.0])
def test_the_bottom_trace_never_sits_on_the_axis(k: float) -> None:
    """1123c item 2: the axis used to start 5 % of a spacing under the bottom trace's 5th-percentile baseline, so the lowest 5 % of
    its points were under the axis and its tick sat on the axis line."""
    traces = _traces(7, background=0.1)
    ticks = [(f"D {i}.00 V", False) for i in range(7)]
    fig = xp.build_cascade_figure(
        traces, normalised=True, y_scale=k, y_ticks=ticks, y_title="Reaction path", side_labels=False
    )
    lo, hi = fig.layout.yaxis.range
    bottom = min(_lines(fig)[0].y)
    assert bottom > lo
    assert (bottom - lo) / (hi - lo) > 0.005  # visible room under the lowest point
    assert (min(fig.layout.yaxis.tickvals) - lo) / (hi - lo) > 0.01  # the bottom tick is clear of the x axis
    assert len(fig.layout.yaxis.ticktext) == 7 and all(fig.layout.yaxis.ticktext)


# ------------------------------------------------------------------------------------------------- ordered "vs state of charge"


def _ordered(k: float = 1.0, clip: bool = False) -> object:
    items = [
        xp.OrderedPattern(tr, 0.5 * i, f"D {i}", tick=f"D {i}.00 V") for i, tr in enumerate(_traces(5, background=0.1))
    ]
    return xp.build_soc_ordered_figure(items, None, y_scale=k, clip_next=clip, side_labels=False, show_scale=True)


def test_the_ordered_stack_scales_clips_notes_and_pads() -> None:
    one, five, cut = _ordered(), _ordered(5), _ordered(5, clip=True)
    assert list(one.layout.yaxis.tickvals) == list(five.layout.yaxis.tickvals) == [0, 1, 2, 3, 4]  # rows stay one apart
    a, b = np.asarray(_lines(one)[2].y), np.asarray(_lines(five)[2].y)
    top = five.layout.yaxis.range[1]
    assert top == pytest.approx(one.layout.yaxis.range[1])  # 1123f: the frame of ×1, every pattern cut at its top
    assert b - 2 == pytest.approx(np.minimum(5 * (a - 2) + 2, top) - 2, abs=1e-6)
    assert _note(five) == ["×5"] and not _note(one)
    assert all(max(t.y) <= i + 1 + 1e-9 for i, t in enumerate(_lines(cut)[:-1]))
    lo, hi = five.layout.yaxis.range
    assert min(_lines(five)[0].y) > lo and max(_lines(five)[-1].y) <= hi + 1e-9  # nothing above the frame


# --------------------------------------------------------------------------------------------------------- every trace a label


def test_named_label() -> None:
    assert xr.named_label("?", "V2S3 reagent", 6) == "? V2S3 reagent"
    assert xr.named_label("?", "", 6) == "? #7"
    assert xr.named_label("", "LPSCl", 0) == "LPSCl" and xr.named_label("", "", 2) == "#3"
    assert xr.named_label("D 0.50 V", "x", 0) == "D 0.50 V" and xr.named_label("? 0.80 V", "x", 0) == "? 0.80 V"


def test_a_seventh_scan_without_state_or_potential_is_labelled_at_the_bottom(series) -> None:  # noqa: F811
    svc, ids = series
    from tests.test_xrd_evolution import _add

    extra = _add(svc, "reagent", [(28.44, 30.0)], 9, 0.0)
    svc.store.update_scan(extra, potential_V=None)  # no state set: unknown; no potential
    ids = [*ids, extra]
    out = xr.figure_cascade(
        svc, ids, ProcessingParams(normalise="max"), order="path", y_labels="potential", side_names=False
    )
    ax = out.figure.layout.yaxis
    pairs = sorted(zip(ax.tickvals, ax.ticktext, strict=True))
    # one label per scan, the bottom one included (2026-12-01: the ``series`` fixture holds five scans, so this is the sixth; the test
    # expected 7 labels from a six-scan fixture it no longer has, while every one of the 6 traces is labelled)
    assert len(pairs) == len(ids) == 6 and all(t for _v, t in pairs)
    assert (
        "? reagent" in pairs[0][1]
    )  # read from the top down: the scan with no state is last, at the bottom, and named
    lo, hi = ax.range
    assert (pairs[0][0] - lo) / (hi - lo) > 0.02
    for text in ("potential", "state_potential"):
        assert all(xr.ordered_scans(svc, ids, "path").texts(text))


# ------------------------------------------------------------------------------------------------- normalisations, spec, panels


@pytest.mark.parametrize("norm", ["none", "max", "area"])
def test_every_normalisation(series, norm: str) -> None:  # noqa: F811
    svc, ids = series
    prm = ProcessingParams(normalise=norm)
    one = xr.figure_cascade(svc, ids, prm, order="potential").figure
    six = xr.figure_cascade(svc, ids, prm, order="potential", y_scale=6).figure
    assert _labels(one) == pytest.approx(_labels(six))  # the offsets do not change
    assert "×" not in six.layout.yaxis.title.text  # 1123i: no scale note by default


@pytest.mark.parametrize("order", ["potential", "path", "acquisition"])
def test_every_scan_order(series, order: str) -> None:  # noqa: F811
    svc, ids = series
    fig = xr.figure_cascade(
        svc, ids, ProcessingParams(normalise="max"), order=order, y_labels="potential", y_scale=3, show_scale=True
    ).figure
    assert _note(fig) == ["×3"]


def test_plotspec_round_trip_and_old_panels_default_to_x1() -> None:
    old = ps.parse(json.dumps({"spec_version": ps.SPEC_VERSION, "kind": "xrd_cascade", "experiments": [{"id": "S1"}]}))
    assert old.ok and old.spec.display["y_scale"] == 1.0 and old.spec.display["clip_next"] is False
    new = ps.parse(json.dumps({"spec_version": ps.SPEC_VERSION, "kind": "xrd_soc", "experiments": [{"id": "S1"}],
                               "display": {"y_scale": 7.5, "clip_next": True}}))  # fmt: skip
    assert new.ok and new.spec.display["y_scale"] == 7.5 and new.spec.display["clip_next"] is True
    again = ps.parse(ps.to_json(new.spec))
    assert again.spec == new.spec
    bad = ps.parse(json.dumps({"spec_version": ps.SPEC_VERSION, "kind": "xrd_cascade", "experiments": [{"id": "S1"}],
                               "display": {"y_scale": 50}}))  # fmt: skip
    assert any(i.level == "error" for i in bad.issues)


def test_a_panel_renders_the_same_figure_as_compare(series) -> None:  # noqa: F811
    svc, ids = series
    prm = ProcessingParams(normalise="max")
    display = {"normalise": "max", "order": "path", "y_labels": "potential", "y_scale": 4.0, "clip_next": True, "show_scale": True}
    spec = xr.make_spec(svc, "xrd_cascade", ids, prm, display, {})
    res = RenderResult(kind="xrd_cascade")
    xr.render_xrd_spec(spec, svc.catalog, res)
    a = spec.analysis
    sel = xr.scan_selection(svc, ids, a.get("scan_processing"), xr.processing_from_dict(a.get("processing")), a.get("raw_scans"), "max",
                            norm_window_q=spec.display.get("norm_window_q"))  # fmt: skip
    direct = xr.figure_cascade(svc, ids, sel, order="path", y_labels="potential", y_scale=4.0, clip_next=True).figure
    assert [list(t.y) for t in _lines(res.figure)] == [list(t.y) for t in _lines(direct)]
    assert _note(res.figure) == ["×4"]


def test_the_compare_controls_show_for_stacks_and_travel_in_the_spec(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD cascade"
    assert x.y_scale.visible and x.clip_next.visible
    assert x.y_scale.value == 1.0 and x.clip_next.value is False
    x.y_scale.value, x.clip_next.value = 6.0, True
    spec = x.to_spec(with_provenance=False)
    assert spec.display["y_scale"] == 6.0 and spec.display["clip_next"] is True
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.y_scale.value, x.clip_next.value = 1.0, False
    x.apply_spec(parsed.spec)
    assert x.y_scale.value == 6.0 and x.clip_next.value is True
    cv._one_plot_selector.value = "XRD overlay"
    assert not x.y_scale.visible and not x.clip_next.visible
    cv._one_plot_selector.value = "XRD vs state of charge"
    x.scan_order.value = "potential"
    assert not x.y_scale.visible  # the shared voltage axis is no stack
    x.scan_order.value = "path"
    assert x.y_scale.visible and x.clip_next.visible
