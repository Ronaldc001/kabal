"""2026-11-20: the semi-quantification card under the XRD Compare plot (phase signal share, relative to the internal standard; never
wt%), its settings in the PlotSpec, and the "Load a CIF for <phase> to explain its peaks first" warning. The synthetic scans of
``tests.test_xrd_compare`` carry the Si lines; the "Other" peak list matches nothing."""

from __future__ import annotations

import pytest

from kabal.core import plotspec as ps
from kabal.core.xrd.semiquant import LABEL
from kabal.ui.app import KabalApp
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)
from tests.test_xrd_identify_ui import _refs


def _sq_figure(x):
    return x.sq.plot_box.objects[0].object


def _setup(app_: KabalApp):
    si, other = _refs(app_)
    cv = _to_compare(app_, ["EXP-0001"])
    x = cv._xrd
    x.reload_references()
    cv._one_plot_selector.value = "XRD vs state of charge"
    x.refs.value = [si, other]
    x.identify.enabled.value = True
    return cv, x, si, other


def test_phase_signal_share_under_the_plot(app: KabalApp) -> None:  # noqa: F811
    cv, x, si, _other = _setup(app)
    assert x.below.visible and x.sq.card in x.below.objects
    assert LABEL in x.sq.label.object and "not wt%" in LABEL
    n = len(x.scans.value)
    assert len(cv._xrd._last_out.semiquant) == n  # every scan identified and integrated
    fig = _sq_figure(x)
    traces = [t for t in fig.data if t.meta and t.meta.get("kabal_semiquant")]
    assert [t.meta["kabal_semiquant"] for t in traces] == [si]  # "Other" is below the threshold: it takes no part
    # the only phase: all of the matched signal where it takes part (scan3's Si line is 0.26° off, beyond ±0.15°: Si is below the
    # threshold there, so that scan has no share)
    assert fig.layout.barmode == "stack" and list(traces[0].y) == [100.0, 100.0, None]
    assert "not wt%" in fig.layout.yaxis.title.text  # 2026-11-21: plots have no title; the caveat is on the axis (and in every export)
    assert "kabal-xrd-sq-table" in x.sq.table.object and "100 ± 0 %" in x.sq.table.object  # one phase: exactly all, σ 0
    # against the reaction path: one point per scan with the path labels as ticks, ±1σ error bars
    x.sq.x.value = "path"
    fig = _sq_figure(x)
    tr = next(t for t in fig.data if t.meta and t.meta.get("kabal_semiquant") == si)
    assert tr.type == "scatter" and len(tr.x) == n and list(fig.layout.xaxis.ticktext) and tr.error_y.visible
    x.sq.x.value = "potential"
    fig = _sq_figure(x)
    assert len(next(t for t in fig.data if t.meta and t.meta.get("kabal_semiquant")).x) == n


def test_relative_to_the_internal_standard_and_in_the_plotspec(app: KabalApp) -> None:  # noqa: F811
    _cv, x, si, other = _setup(app)
    assert set(x.identify.standard.options.values()) == {"", si, other}
    x.sq.mode.value = "standard"
    assert "Choose the internal standard" in x.sq.warn.object
    x.identify.standard.value = si
    sig = next(iter(x._last_out.semiquant.values()))
    assert sig.get(si).known  # the internal standard takes its peaks first, like a known phase
    assert "No phase other than the internal standard" in x.sq.warn.object  # Si is the only phase found
    spec = x.to_spec(with_provenance=False)
    ident = spec.analysis["identify"]
    assert ident["internal_standard"] == si and ident["semiquant"] == "standard" and ident["semiquant_x"] == "bars"
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.sq.mode.value = "share"
    x.identify.standard.value = ""
    x.apply_spec(parsed.spec)
    assert x.sq.mode.value == "standard" and x.identify.standard.value == si


def test_a_marked_phase_without_a_loaded_cif_is_warned_about(app: KabalApp) -> None:  # noqa: F811
    _cv, x, si, other = _setup(app)
    x.identify.known.value = [other]
    x.identify.standard.value = other
    x.refs.value = [si]  # "Other" is no longer ticked: it cannot explain any peak
    msg = "Load a CIF for Other to explain its peaks first"
    assert x.identify.known.value == [other] and x.identify.standard.value == other  # still marked ...
    assert msg in x.identify.warn.object and msg in x.notes.object and msg in x.sq.warn.object  # ... and warned about
    assert any(label.endswith("(not loaded)") for label in x.identify.known.options)
    x.refs.value = [si, other]  # ticked again: the warning goes
    assert msg not in x.identify.warn.object


def test_series_values_share_and_ratio() -> None:
    from kabal.core.xrd.semiquant import PhaseSignal, ScanSignals
    from kabal.ui.xrd_semiquant import SqColumn, series_values

    a = ScanSignals([PhaseSignal("std", "LPSCl", 200.0, 10.0, (30.0,), 0, True), PhaseSignal("x", "TiS2", 100.0, 5.0, (15.5,), 0, False)])
    b = ScanSignals([PhaseSignal("std", "LPSCl", 0.0, 0.0, (), 1, True), PhaseSignal("x", "TiS2", 50.0, 5.0, (15.5,), 0, False)])
    cols = [SqColumn("s1", "Pristine", None, a), SqColumn("s2", "D 1.00 V", 1.0, b), SqColumn("s3", "C 2.5 V", 2.5, None)]
    phases, vals = series_values(cols, "share", None)
    assert phases == [("std", "LPSCl"), ("x", "TiS2")]
    assert vals["x"][0][0] == pytest.approx(100.0 / 3) and vals["x"][1][0] == pytest.approx(100.0) and vals["x"][2] is None
    phases, vals = series_values(cols, "standard", "std")
    assert phases == [("x", "TiS2")]  # the standard itself is 1 by definition: left out
    assert vals["x"][0][0] == 0.5 and vals["x"][1] is None  # no standard area in the second scan: no ratio


def test_not_determinable_phase_is_hatched_never_zero_and_the_note_says_so() -> None:
    from kabal.core.xrd.semiquant import PhaseSignal, ScanSignals
    from kabal.ui.xrd_semiquant import (
        ND_TEXT,
        SHARE_NOTE,
        SqColumn,
        build_semiquant_figure,
        series_values,
        table_html,
        undetermined_notes,
    )

    a = ScanSignals([PhaseSignal("lp", "LPSCl", 200.0, 10.0, (30.0,), 0, True), PhaseSignal("v", "V2S3", 100.0, 5.0, (15.5,), 0, False)])
    b = ScanSignals([PhaseSignal("lp", "LPSCl", 0.0, 0.0, (), 3, True, 3), PhaseSignal("v", "V2S3", 50.0, 5.0, (15.5,), 0, False),
                     PhaseSignal("l", "Li2S", 150.0, 5.0, (27.0,), 0, False)])  # fmt: skip
    cols = [SqColumn("s1", "Pristine", None, a), SqColumn("s2", "V2S3-Li2S", 1.0, b)]
    _phases, vals = series_values(cols, "share", None)
    assert vals["lp"][1] is None  # no value: never 0 %
    assert vals["v"][1][0] == pytest.approx(25.0) and vals["l"][1][0] == pytest.approx(75.0)  # over the determinable phases
    fig, _notes = build_semiquant_figure(cols, "share", "bars", {}, None, None)
    nd = [t for t in fig.data if (t.meta or {}).get("kabal_semiquant_nd") == "lp"]
    assert len(nd) == 1 and list(nd[0].y) == [None, 10.0] and nd[0].marker.pattern.shape == "/"
    assert "its peaks are ambiguous" in nd[0].hovertext[1] and nd[0].text[1] == ND_TEXT
    assert list(fig.layout.yaxis.tickvals)[-1] == 100  # the hatched segment is above the 0–100 ticks
    notes = undetermined_notes(cols, "share", None)
    assert any("LPSCl not determinable: its peaks are ambiguous in V2S3-Li2S" in n for n in notes) and notes[-1] == SHARE_NOTE
    tab = table_html(cols, "share", None, None)
    assert ND_TEXT in tab and "its peaks are ambiguous" in tab


def test_a_phase_below_the_threshold_with_only_ambiguous_peaks_is_nd_where_it_takes_part_elsewhere() -> None:
    from kabal.core.xrd.semiquant import PhaseSignal, ScanSignals
    from kabal.ui.xrd_semiquant import SqColumn, series_values, undetermined, undetermined_notes

    a = ScanSignals([PhaseSignal("lp", "LPSCl", 200.0, 10.0, (30.0,), 0, False), PhaseSignal("v", "V2S3", 100.0, 5.0, (15.5,), 0, False)])
    b = ScanSignals([PhaseSignal("lp", "LPSCl", 0.0, 0.0, (), 2, False, 2, True), PhaseSignal("v", "V2S3", 50.0, 5.0, (15.5,), 0, False),
                     PhaseSignal("g", "Ghost", 0.0, 0.0, (), 1, False, 1, True)])  # fmt: skip
    cols = [SqColumn("s1", "Pristine", None, a), SqColumn("s2", "Mix", 1.0, b)]
    phases, vals = series_values(cols, "share", None)
    assert [k for k, _n in phases] == ["lp", "v"]  # Ghost never takes part: not listed
    assert vals["lp"][1] is None and vals["v"][1][0] == pytest.approx(100.0)
    assert undetermined(cols, phases)["lp"] == [None, "not determinable: its peaks are ambiguous"]
    assert any(n.startswith("LPSCl not determinable") and "Mix" in n for n in undetermined_notes(cols, "share", None))
