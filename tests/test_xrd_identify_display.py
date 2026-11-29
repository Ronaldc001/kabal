"""Round 1123d: what "Identify peaks" draws.

The bug: with two reference phases loaded only one phase's markers were drawn, and removing it made the other's appear. Cause (not the
drawing): a symbol was drawn only for the phases "shown" by score (score ≥ threshold, known, or "Always show"), and the score of the
second phase is lowered while the first is loaded: a known phase / internal standard takes its peaks first (the other is matched only
on the rest) and shared peaks count 1/n. Now every phase with a reflection within the tolerance of a peak is drawn there; a peak of
several phases is ambiguous (symbols side by side; hover: each candidate's Δ2θ and score). The table and the semi-quantification keep
the claiming rules; the table flags ambiguous peaks and says "no match" for a phase without any matched peak.

Written in round 1123d, NOT run in that round (run tonight from ``test-artifacts/logs/2026-11-23/1123d_tonight.txt``)."""

from __future__ import annotations

import json

import numpy as np
import pytest

from kabal.core import plotspec as ps
from kabal.core.xrd.geometry import d_to_two_theta
from kabal.core.xrd.identify import NO_MATCH, IdentifySettings, ObservedPeak, identify, match_rows, rows_to_csv
from kabal.ui import xrd_plots as xp
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)
from tests.test_xrd_identify import CU, _peaks, _phase

STYLES = {"A": ("#1f77b4", "circle"), "B": ("#d62728", "triangle-up")}


def _identified(fig) -> dict[str, list]:
    """``{phase name (or "?"): its traces}`` of a figure's identification symbols."""
    out: dict[str, list] = {}
    for t in fig.data:
        if isinstance(t.meta, dict) and "kabal_identify" in t.meta:
            out.setdefault(t.meta["kabal_identify"], []).append(t)
    return out


def _cascade(marks_per_trace: list[list[xp.PeakMark]]) -> object:
    tt = np.linspace(10.0, 70.0, 3001)
    traces = []
    for i, marks in enumerate(marks_per_trace):
        y = np.full(tt.size, 0.05)
        for mk in marks:
            y = y + np.exp(-((tt - mk.two_theta) ** 2) / 0.01)
        tr = xp.Trace(f"scan {i}", tt, y, None)
        tr.marks = marks
        traces.append(tr)
    return xp.build_cascade_figure(traces, normalised=True)


# ----------------------------------------------------------------------------------------------------------- the diagnosis


def test_the_second_phase_used_to_be_hidden_while_the_first_was_loaded_and_is_now_drawn() -> None:
    """A is the internal standard (matched first); B has three lines in the pattern, two of them on A's lines."""
    a = _phase("A", [3.40, 2.95, 2.08, 1.78, 1.70], [100, 80, 60, 40, 30], CU, known=True)
    b = _phase(
        "B", [2.95, 2.08, 2.30, 1.60, 1.40], [100, 80, 60, 40, 30], CU
    )  # 2.95 and 2.08 are on A's lines; 2.30 is its own
    peaks = _peaks([3.40, 2.95, 2.08, 1.78, 1.70, 2.30], [100, 80, 60, 40, 30, 50], CU)
    ident = identify(peaks, [a, b], CU, (10.0, 70.0))
    sb = {s.key: s for s in ident.phases}["B"]
    assert not sb.shown and sb.score < 0.5  # the claiming rules (kept for the table): B lost its shared lines to A
    marks = xr.identification_marks(ident, STYLES, show_unknown=False)
    drawn_b = [mk for mk in marks if any(name == "B" for name, *_ in mk.phases)]
    # round 1128 (replaces 1123d's "B drawn on the two shared peaks too"): B is not present, so the two peaks on A's lines stay A's;
    # B is still drawn (never hidden) on its own line, as a possible phase, and named in the hover of the shared peaks
    assert [round(mk.two_theta, 3) for mk in drawn_b] == [round(float(d_to_two_theta(2.30, CU)), 3)]
    shared = [mk for mk in marks if {name for name, *_ in mk.phases} == {"A"} and "B (" in mk.hover]
    assert len(shared) == 2 and not any(mk.ambiguous for mk in shared)
    alone = identify(peaks, [b], CU, (10.0, 70.0))  # A removed: B is present and drawn on its three peaks
    assert {s.key: s for s in alone.phases}["B"].shown
    assert len(xr.identification_marks(alone, STYLES, show_unknown=False)) == 3


# ----------------------------------------------------------------------------------------------------------------- drawing


def test_two_phases_with_distinct_peaks_are_both_drawn_with_their_own_symbol_and_colour() -> None:
    a = _phase("A", [3.40, 2.95, 2.08], [100, 80, 60], CU)
    b = _phase("B", [4.10, 2.50, 1.95], [100, 50, 30], CU)
    ident = identify(
        _peaks([3.40, 2.95, 2.08, 4.10, 2.50, 1.95], [100, 80, 60, 90, 50, 30], CU), [a, b], CU, (10.0, 70.0)
    )
    fig = _cascade([xr.identification_marks(ident, STYLES)])
    got = _identified(fig)
    assert set(got) == {"A", "B"}
    assert len(got["A"][0].x) == 3 and len(got["B"][0].x) == 3
    assert got["A"][0].marker.color == "#1f77b4" and got["B"][0].marker.color == "#d62728"
    # 1123f: one symbol per trace (the legend draws exactly the plotted marker)
    assert got["A"][0].marker.symbol == "circle" and got["B"][0].marker.symbol == "triangle-up"


def test_a_shared_peak_is_ambiguous_symbols_side_by_side_and_every_candidate_in_the_hover() -> None:
    a = _phase("A", [3.10, 2.40, 1.90], [100, 70, 50], CU)
    b = _phase("B", [3.10, 2.65, 1.55], [100, 70, 50], CU)
    ident = identify(_peaks([3.10, 2.40, 1.90, 2.65, 1.55], [100, 70, 50, 70, 50], CU), [a, b], CU, (10.0, 70.0))
    shared_tt = float(d_to_two_theta(3.10, CU))
    lab = next(lab for lab in ident.labels if abs(lab.two_theta - shared_tt) < 1e-6)
    assert lab.ambiguous and {c.key for c in lab.matches} == {"A", "B"}
    marks = xr.identification_marks(ident, STYLES)
    mk = next(m for m in marks if abs(m.two_theta - shared_tt) < 1e-6)
    assert mk.ambiguous and "A (Δ2θ" in mk.hover and "B (Δ2θ" in mk.hover and "score" in mk.hover
    fig = _cascade([marks])
    got = _identified(fig)
    # 1123f: each phase has a filled and a hollow (ambiguous) trace; the points of both together
    pts = {k: [(x, y) for t in got[k] for x, y in zip(t.x, t.y, strict=True)] for k in ("A", "B")}
    xa = [x for x, _y in pts["A"] if abs(x - shared_tt) < 0.5]
    xb = [x for x, _y in pts["B"] if abs(x - shared_tt) < 0.5]
    ya = [y for x, y in pts["A"] if abs(x - shared_tt) < 0.5]
    yb = [y for x, y in pts["B"] if abs(x - shared_tt) < 0.5]
    assert len(xa) == len(xb) == 1 and xa[0] != xb[0]  # side by side …
    assert abs(xa[0] - shared_tt) == pytest.approx(xp.AMBIGUOUS_DX_DEG / 2) and abs(xb[0] - shared_tt) == pytest.approx(
        xp.AMBIGUOUS_DX_DEG / 2
    )
    assert ya == pytest.approx(yb)  # … at one height
    assert all(t.marker.symbol == "circle" for t in got["A"])  # 1123g: an ambiguous peak is filled (hollow now means weak)


def test_the_toggles_hide_a_phase_and_the_question_marks() -> None:
    a = _phase("A", [3.40, 2.95, 2.08], [100, 80, 60], CU)
    b = _phase("B", [4.10, 2.50, 1.95], [100, 50, 30], CU)
    peaks = [*_peaks([3.40, 2.95, 2.08, 4.10, 2.50], [100, 80, 60, 90, 50], CU), ObservedPeak(33.33, 12.0)]
    ident = identify(peaks, [a, b], CU, (10.0, 70.0))
    assert set(_identified(_cascade([xr.identification_marks(ident, STYLES, show_unknown=False)]))) == {"A", "B"}
    assert set(_identified(_cascade([xr.identification_marks(ident, STYLES, {"B"}, show_unknown=False)]))) == {"A"}
    with_q = _identified(_cascade([xr.identification_marks(ident, STYLES, {"A", "B"}, show_unknown=True)]))
    assert set(with_q) == {"?"} and with_q["?"][0].name == xp.UNIDENTIFIED_NAME


def test_the_legend_lists_each_phase_symbol_once_and_the_question_mark_when_shown() -> None:
    a = _phase("A", [3.40, 2.95, 2.08], [100, 80, 60], CU)
    b = _phase("B", [4.10, 2.50, 1.95], [100, 50, 30], CU)
    peaks = [*_peaks([3.40, 2.95, 2.08, 4.10, 2.50], [100, 80, 60, 90, 50], CU), ObservedPeak(33.33, 12.0)]
    ident = identify(peaks, [a, b], CU, (10.0, 70.0))
    marks = xr.identification_marks(ident, STYLES, show_unknown=True)
    fig = _cascade([marks, marks, marks])  # three scans with the same phases
    listed = [t.name for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta and t.showlegend]
    assert sorted(listed) == sorted(["A", "B", xp.UNIDENTIFIED_NAME])
    assert fig.layout.showlegend is True and fig.layout.legend.orientation == "h"
    plain = xp.build_cascade_figure([xp.Trace("s", np.linspace(10, 70, 50), np.ones(50), None)])
    assert plain.layout.showlegend is False  # no symbols: no legend


def test_settings_defaults_of_each_place() -> None:
    assert xr.show_unidentified({}, "xrd_cascade") is False and xr.show_unidentified({}, "xrd_soc") is False
    assert xr.show_unidentified({}, "xrd_pattern") is True  # the workspace's identification step
    assert xr.show_unidentified({"show_unidentified": True}, "xrd_cascade") is True
    assert xr.show_unidentified({"show_unidentified": False}, "xrd_pattern") is False
    assert xr.hidden_phases({"hidden": ["REF-1"]}) == {"REF-1"} and xr.hidden_phases(None) == set()


# ------------------------------------------------------------------------------------------------------------------- table


def test_the_table_flags_ambiguous_peaks_and_says_no_match() -> None:
    a = _phase("A", [3.10, 2.40, 1.90], [100, 70, 50], CU)
    b = _phase("B", [3.10, 2.65, 1.55], [100, 70, 50], CU)
    c = _phase("C", [4.50, 3.70], [100, 50], CU)  # no line in the pattern
    ident = identify(_peaks([3.10, 2.40, 1.90, 2.65, 1.55], [100, 70, 50, 70, 50], CU), [a, b, c], CU, (10.0, 70.0),
                     IdentifySettings(threshold=0.0))  # fmt: skip
    rows = match_rows(ident)
    shared = [r for r in rows if r["two_theta_obs"] == round(float(d_to_two_theta(3.10, CU)), 4)]
    assert {r["phase"] for r in shared} == {"A", "B"}
    assert all(r["ambiguous"] and str(r["note"]).startswith("ambiguous: ") and "A (Δ2θ" in str(r["note"]) and "B (Δ2θ" in str(r["note"])
               for r in shared)  # fmt: skip
    no = [r for r in rows if r["phase"] == "C"]
    assert len(no) == 1 and no[0]["note"] == NO_MATCH and no[0]["two_theta_obs"] is None
    csv = rows_to_csv(rows)
    assert "two_theta_obs,two_theta_ref,delta,hkl,phase,score,ambiguous,shown,known,note" in csv and "no match" in csv
    assert xr.identification_marks(ident, {**STYLES, "C": ("#2ca02c", "square")})  # C draws nothing
    assert not [
        mk
        for mk in xr.identification_marks(ident, {**STYLES, "C": ("#2ca02c", "square")})
        if any(n == "C" for n, *_ in mk.phases)
    ]


# --------------------------------------------------------------------------------------------------------------- PlotSpec


def test_plotspec_round_trip_and_old_panels() -> None:
    raw = {"spec_version": ps.SPEC_VERSION, "kind": "xrd_cascade", "experiments": [{"id": "S1"}],
           "analysis": {"identify": {"enabled": True, "show_unidentified": True, "hidden": ["REF-ab12cd34"]}}}  # fmt: skip
    got = ps.parse(json.dumps(raw))
    assert got.ok, got.issues
    ident = got.spec.analysis["identify"]
    assert ident["show_unidentified"] is True and ident["hidden"] == ["REF-ab12cd34"]
    again = ps.parse(ps.to_json(got.spec))
    assert again.spec == got.spec
    old = ps.parse(json.dumps({"spec_version": ps.SPEC_VERSION, "kind": "xrd_soc", "experiments": [{"id": "S1"}],
                               "analysis": {"identify": {"enabled": True}}}))  # fmt: skip
    assert (
        old.ok
        and old.spec.analysis["identify"]["show_unidentified"] is None
        and old.spec.analysis["identify"]["hidden"] == []
    )


# ------------------------------------------------------------------------------------------------------------ Compare (app)

SI = b"d,I\n3.1356,100\n1.6375,30\n"  # the 28.44 deg line of the test scans (and one not in them)
BETA = b"d,I\n1.9201,100\n4.05,40\n"  # the 47.3 deg line of the test scans


def _two_refs(app_: KabalApp) -> tuple[str, str]:
    from kabal.storage.xrd import XrdStore
    from kabal.storage.xrd_service import XrdService

    svc = XrdService(app_.catalog)
    svc.add_reference_file("Alpha.csv", SI)
    svc.add_reference_file("Beta.csv", BETA)
    ids = {r.name: r.ref_id for r in XrdStore(app_.catalog).list_references()}
    return ids["Alpha"], ids["Beta"]


def test_compare_draws_both_phases_toggles_them_and_saves_the_choice(app: KabalApp) -> None:  # noqa: F811
    alpha, beta = _two_refs(app)
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    x.reload_references()
    cv._one_plot_selector.value = "XRD cascade"
    x.refs.value = [alpha, beta]
    x.identify.enabled.value = True
    got = _identified(cv._one_plot_pane.object)
    assert {"Alpha", "Beta"} <= set(got) and "?" not in got  # both phases; "?" off by default in Compare
    assert set(x.identify._phase_toggles) == {alpha, beta}
    x.identify._phase_toggles[alpha].value = False  # hide Alpha
    assert "Alpha" not in _identified(cv._one_plot_pane.object) and "Beta" in _identified(cv._one_plot_pane.object)
    x.identify.show_unknown.value = True
    spec = x.to_spec(with_provenance=False)
    assert spec.analysis["identify"]["hidden"] == [alpha] and spec.analysis["identify"]["show_unidentified"] is True
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.identify._phase_toggles[alpha].value = True
    x.identify.show_unknown.value = False
    x.apply_spec(parsed.spec)
    assert x.identify._phase_toggles[alpha].value is False and x.identify.show_unknown.value is True
    # the ☆ panel draws what the spec says
    from kabal.ui.panel_render import RenderResult

    result = RenderResult(spec.kind)
    xr.render_xrd_spec(parsed.spec, app.catalog, result)
    assert "Alpha" not in _identified(result.figure) and "Beta" in _identified(result.figure)


def test_the_controls_one_toggle_per_phase_with_its_symbol_and_colour() -> None:
    from kabal.ui.xrd_identify import IdentifyControls

    calls: list[int] = []
    compare = IdentifyControls(lambda: calls.append(1))
    workspace = IdentifyControls(lambda: None, unidentified_default=True)
    assert compare.show_unknown.value is False and workspace.show_unknown.value is True
    compare.set_phases({"Alpha": "REF-a", "Beta": "REF-b"})
    styles = xr.phase_styles(["REF-a", "REF-b"])
    assert list(compare._phase_toggles) == ["REF-a", "REF-b"]
    html_rows = [str(row.objects[0].object) for row in compare.phase_box.objects]
    assert styles["REF-a"][0] in html_rows[0] and styles["REF-b"][0] in html_rows[1] and html_rows[0] != html_rows[1]
    compare._phase_toggles["REF-b"].value = False
    assert compare.settings()["hidden"] == ["REF-b"] and calls
    compare.apply({"enabled": True})  # a panel saved before 1123d: every phase drawn, "?" as the place's default
    assert compare.settings()["hidden"] == [] and compare.settings()["show_unidentified"] is False
    assert all(t.value for t in compare._phase_toggles.values())
