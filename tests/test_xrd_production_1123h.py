"""Round 1123h: production-plot rules for the XRD figures (no explanatory text in a plot or its legend), weak-peak display, markers of
cut peaks on the frame edge, stable phase symbols / colours, Clean plots never with "✓ Done", and the noise estimate at the peak scale
(no false peak on flat, smoother data).

Written in round 1123h, NOT run in that round (run tonight from ``test-artifacts/logs/2026-11-23/1123h_tonight.txt``)."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import numpy as np
import pytest

from kabal.core.xrd import peaks as pk
from kabal.core.xrd.identify import CU_KA1, IdentifySettings, ObservedPeak, PhaseInput, identify
from kabal.core.xrd.phases import StickPattern
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd_service import XrdService
from kabal.ui import clean_plots as cp
from kabal.ui import xrd_plots as xp
from kabal.ui import xrd_render as xr
from tests.test_xrd_compare_figures import project  # noqa: F401  (fixture)

TT = np.round(np.arange(20.0, 40.0, 0.01), 4)
STYLES = {"A": ("#1f77b4", "circle"), "B": ("#d62728", "triangle-up")}
#: the annotations a production XRD figure may carry: scan names beside the traces, reference-lane names, heatmap colour-bar marks
ALLOWED = ("kabal-cascade-label", "kabal-soc-label", "kabal-phase-label|", "kabal-hm-")


def _trace(i: int = 0) -> xp.Trace:
    y = 0.05 + np.exp(-((TT - 25.0) ** 2) / 0.005) + 0.6 * np.exp(-((TT - 30.0) ** 2) / 0.005)
    return xp.Trace(f"scan {i}", TT, y, None)


def _marks(weak: bool = False) -> list[xp.PeakMark]:
    a = STYLES["A"]
    out = [xp.PeakMark(25.0, [("A", a[0], a[1], False)], "A", keys=["A"])]
    if weak:
        out.append(xp.PeakMark(30.0, [("A", a[0], a[1], True)], "weak: 2.6σ, tracked from 3 of 4 scans", keys=["A"]))
    return out


def _stick() -> StickPattern:
    tt = np.array([25.0, 30.0])
    return StickPattern(
        "A", tt, CU_KA1 / (2 * np.sin(np.radians(tt / 2))), np.array([100.0, 60.0]), ["", ""], CU_KA1, "peaklist"
    )


def _free_text(fig) -> list[str]:
    bad = [str(a.text) for a in fig.layout.annotations if not str(a.name or "").startswith(ALLOWED)]
    if fig.layout.legend.title and fig.layout.legend.title.text:
        bad.append(f"legend title: {fig.layout.legend.title.text}")
    return bad


# ------------------------------------------------------------------------------------------------- no explanatory text in a plot


def test_no_free_text_annotation_in_any_xrd_plot_by_default() -> None:
    trs = [_trace(i) for i in range(3)]
    for tr in trs:
        tr.marks = _marks(weak=True)
    ordered = [xp.OrderedPattern(tr, 0.5 * i, f"D {i}", tick=f"D {i}.00 V") for i, tr in enumerate(trs)]
    figs = {
        "cascade": xp.build_cascade_figure(trs, sticks=[(_stick(), "#1f77b4")], y_scale=5),
        "cascade labels": xp.build_cascade_figure(
            trs, y_ticks=[(f"D {i}", False) for i in range(3)], y_title="Reaction path", y_scale=5, side_labels=False
        ),
        "ordered": xp.build_soc_ordered_figure(ordered, None, sticks=[(_stick(), "#1f77b4")], y_scale=5),
        "pattern": xp.build_pattern_figure(trs[:1], sticks=[(_stick(), "#1f77b4")]),
    }
    for name, fig in figs.items():
        assert _free_text(fig) == [], name


def test_the_peak_track_note_is_under_the_plot_not_in_it() -> None:
    from kabal.core.xrd.operando import track_reflection
    from tests.xrd_fixtures import synthetic_pattern

    pats = [
        synthetic_pattern([(pos, 0.12, 0.5, 400.0)], (50.0, 0.0, 0.0), 20.0, 40.0, 0.02)[:2] for pos in (28.4, 28.5)
    ]
    pats.append((pats[0][0], np.full_like(pats[0][1], 50.0)))
    res = track_reflection(pats, 28.4, wavelength=SimpleNamespace(ka1=CU_KA1, known=True))
    fig = xp.build_peak_track_figure(res, [1, 2, 3], "Scan index")
    assert _free_text(fig) == [] and "without a usable fit" in xp.missing_fit_note(res)


# ---------------------------------------------------------------------------------------------------------------- weak peaks


def test_a_weak_legend_entry_only_when_weak_markers_are_drawn() -> None:
    def listed(fig) -> dict[str, str]:
        return {
            t.name: t.marker.symbol
            for t in fig.data
            if isinstance(t.meta, dict) and "kabal_identify" in t.meta and t.showlegend
        }

    plain, weak = _trace(), _trace()
    plain.marks, weak.marks = _marks(), _marks(weak=True)
    assert listed(xp.build_cascade_figure([plain])) == {"A": "circle"}
    assert listed(xp.build_cascade_figure([weak])) == {
        "A": "circle",
        "A (weak)": "circle-open",
    }  # symbols = the plotted ones


@pytest.mark.parametrize("style", ["hollow", "same", "hide"])
def test_the_weak_peaks_option(style: str) -> None:
    from tests.test_xrd_detect_1123g import TT as T2
    from tests.test_xrd_detect_1123g import _series

    idents, _pats, raw = _series()
    styles = {"REF-A": ("#1f77b4", "circle")}
    out = {sid: (sid, ident) for sid, ident in idents.items()}
    by_scan, patterns = {}, {}
    for sid, (y, _found) in raw.items():
        tr = xp.Trace(sid, T2, y, None)
        tr.marks = xr.identification_marks(idents[sid], styles, show_unknown=False)
        by_scan[sid] = (tr, SimpleNamespace(has_wavelength=True, wavelength=SimpleNamespace(ka1=CU_KA1)))
        patterns[sid] = SimpleNamespace(two_theta=T2, final=y, corrected=y - 20.0, raw=y)
    xr._track_weak(out, by_scan, patterns, {"tolerance_deg": 0.15, "weak_style": style}, styles, set(), None, [])
    assert len(out["S4"][1].weak) == 1  # always counted
    hollow = [mk for mk in by_scan["S4"][0].marks if mk.phases and mk.phases[0][3]]
    fig = xp.build_cascade_figure([by_scan["S4"][0]], normalised=False)
    names = {t.name for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta and t.showlegend}
    if style == "hollow":
        assert len(hollow) == 1 and names == {"Alpha", "Alpha (weak)"}
    else:
        assert not hollow and names == {"Alpha"}
    n_marks = len(by_scan["S4"][0].marks)
    assert n_marks == (
        len(xr.identification_marks(idents["S4"], styles, show_unknown=False)) + (0 if style == "hide" else 1)
    )


# -------------------------------------------------------------------------------------------------------- cut peaks, the frame


def test_markers_of_cut_peaks_sit_on_the_frame_edge() -> None:
    trs = [_trace(i) for i in range(4)]
    for tr in trs:
        tr.marks = _marks()
    for clip in (False, True):
        fig = xp.build_cascade_figure(trs, normalised=True, y_scale=20, clip_next=clip)
        hi = fig.layout.yaxis.range[1]
        marks = [t for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta]
        ys = [y for t in marks for y in t.y]
        assert len(ys) == 4  # every scan keeps its marker
        assert max(ys) == pytest.approx(hi) and all(y <= hi + 1e-9 for y in ys)
        assert all(t.cliponaxis is False for t in marks)
    ordered = [xp.OrderedPattern(tr, 0.5 * i, f"D {i}") for i, tr in enumerate(trs)]
    fig = xp.build_soc_ordered_figure(ordered, None, y_scale=20, side_labels=False)
    marks = [t for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta]
    assert len([y for t in marks for y in t.y]) == 4 and max(y for t in marks for y in t.y) == pytest.approx(
        fig.layout.yaxis.range[1]
    )


# ------------------------------------------------------------------------------------------------------- stable phase styles


def test_each_phase_keeps_its_symbol_and_colour_across_reloads_and_reorderings(project) -> None:  # noqa: F811
    _db, cat, svc, _ids, ref = project
    text = "d,I\n2.50,100\n"
    other = svc.store.add_reference(
        "Other", "peaklist", text, "o.csv", hashlib.sha256(text.encode()).hexdigest()
    ).ref_id
    first = xr.stable_phase_styles(svc, [ref, other])
    assert first[ref] != first[other] and first[ref][0] != first[other][0] and first[ref][1] != first[other][1]
    assert xr.stable_phase_styles(svc, [other, ref]) == first  # another order: the same styles
    assert xr.stable_phase_styles(XrdService(cat), [other]) == {other: first[other]}  # a reload, one phase only
    assert xr.set_phase_style(svc, other, color="#000000", symbol="star") == ("#000000", "star")
    assert xr.stable_phase_styles(XrdService(cat), [ref, other])[other] == ("#000000", "star")
    # the sticks take the phase's own colour too
    scan = svc.store.require_scan(_ids[0])
    sticks = xr.reference_sticks(svc, [other, ref], scan, (20.0, 60.0), [])
    assert {st.name: c for st, c in sticks}["Si list"] == first[ref][0]


def test_the_template_palette_never_recolours_a_phase() -> None:
    from dataclasses import replace

    from kabal.core import figure_template as ft
    from kabal.ui.app_style import AppStyle, restyle

    tr = _trace()
    tr.marks = _marks()
    fig = xp.build_cascade_figure([tr])
    palette = replace(
        ft.SCREEN_BASELINE.palette, categorical=("#ff00ff", "#00ffff", "#ffff00", "#000000", "#888888", "#444444")
    )
    styled = restyle(fig, AppStyle(template=replace(ft.SCREEN_BASELINE, palette=palette)))
    marks = [t for t in styled.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta]
    assert marks and all(t.marker.color == STYLES["A"][0] for t in marks)


# ---------------------------------------------------------------------------------------------------- Clean plots and Done


def test_clean_plots_never_shows_with_done() -> None:
    ended: list[int] = []
    clean = cp.CleanPlots(True)
    clean.end_editing = lambda: (ended.append(1), clean.set_editing(False))
    assert clean.active and clean.toggle.value is True
    clean.set_editing(True)  # a legend in "✎ Edit legend": Clean plots reads OFF while its Done shows
    assert not clean.active and clean.toggle.value is False and clean.menu_item() == cp.MENU_OFF and clean.on
    clean.set(True)  # turned on during the edit: the edit ends first, so Done is never shown with Clean plots on
    assert ended == [1] and clean.active and clean.toggle.value is True
    assert ".js-plotly-plot.kabal-clean .kabal-legend-mode" in cp.CLEAN_CSS  # the Edit legend / Done button itself


def test_exports_carry_no_edit_controls() -> None:
    """The ✎ / ✓ Done button is a page element beside the plot, never part of the figure; the export dialog draws a static plot."""
    import inspect

    from kabal.ui import export_dialog

    src = inspect.getsource(export_dialog)
    assert '"staticPlot": True' in src and "editable" not in src.split("config=")[1][:120]
    tr = _trace()
    tr.marks = _marks(weak=True)
    fig = xp.build_cascade_figure([tr])
    assert "kabal-legend-mode" not in fig.to_json()


# ------------------------------------------------------------------------------------- the noise at the peak scale (false peak)


def _correlated(
    seed: int, step: float = 0.005, window_pts: int = 15, span: tuple[float, float] = (26.0, 32.0)
) -> tuple[np.ndarray, np.ndarray]:
    """Flat data with CORRELATED noise: white noise smoothed by a moving average (a pattern smoothed by its processing, a fine step)."""
    tt = np.round(np.arange(span[0], span[1], step), 5)
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(tt.size + window_pts)
    noise = np.convolve(white, np.ones(window_pts) / window_pts, mode="same")[: tt.size]
    return tt, 100.0 + 5.0 * noise


@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4])
def test_correlated_noise_on_a_flat_region_gives_no_detection(seed: int) -> None:
    tt, y = _correlated(seed)
    assert pk.detect_peaks_noise(tt, y) == []
    fine, scale = np.median(pk.local_noise(tt, y)), np.median(pk.scale_noise(tt, pk.detection_sigma(tt, y)[0], 0.06))
    assert scale > fine  # the point-to-point σ underestimates correlated noise: the peak-scale σ is the one used


def test_a_real_peak_on_correlated_noise_is_still_found_and_edges_are_ignored() -> None:
    tt, y = _correlated(7)
    y = y + 40.0 * np.exp(-4.0 * np.log(2.0) * ((tt - 29.0) / 0.12) ** 2)
    y_edge = y + np.where(
        tt > tt.max() - 0.05, 30.0 * (tt - (tt.max() - 0.05)) / 0.05, 0.0
    )  # a rise right at the range end
    found = pk.detect_peaks_noise(tt, y_edge)
    assert [round(p.two_theta, 1) for p in found] == [29.0]
    assert all(p.fwhm_estimate / 0.005 >= pk.MIN_WIDTH_POINTS for p in found)


def test_markers_sit_at_the_measured_peak_and_the_hover_gives_prominence_and_width() -> None:
    tt = np.array([28.44])
    phase = PhaseInput("REF-A", "Alpha", tt, CU_KA1 / (2 * np.sin(np.radians(tt / 2))), np.array([100.0]), ["111"])
    ident = identify(
        [ObservedPeak(28.52, 1.0, 6.3, 0.12)], [phase], CU_KA1, (20.0, 40.0), IdentifySettings(threshold=0.0)
    )
    marks = xr.identification_marks(ident, {"REF-A": ("#1f77b4", "circle")})
    assert len(marks) == 1 and marks[0].two_theta == pytest.approx(
        28.52
    )  # the measured peak, not the reflection (28.44)
    assert "prominence 6.3σ · FWHM 0.120°" in marks[0].hover and "(measured peak)" in marks[0].hover


def test_the_detection_report(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, _ref = project
    rows = xr.detection_report(svc, ids, ProcessingParams(normalise="max"), None, near=47.3)
    assert len(rows) == len(ids)
    for r in rows:
        assert {"scan", "step_deg", "smoothing", "sigma_fine", "sigma_scale", "sigma_used", "n_peaks", "peak"} <= set(r)
        assert r["sigma_used"] >= max(r["sigma_fine"], 0.0) * 0.999
        assert (
            r["peak"] is not None
            and abs(r["peak"]["two_theta"] - 47.3) < 0.2
            and r["peak"]["significance"] >= pk.DEFAULT_SENSITIVITY
        )
