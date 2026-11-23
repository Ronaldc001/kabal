"""2026-11-19: ONE spec, ONE drawing. The Experiment card, the Analyze view, Compare and a Dashboard panel draw the same PlotSpec through
the same code (``cycling_render``), so their traces and layout agree: axis titles, legend entries, line segments (a capacity line is cut at
every current step unless "Connect across steps" is on) and the footer note.

Runs on the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent)."""

from __future__ import annotations

import re
from typing import Any

import plotly.graph_objects as go
import pytest

from kabal.ui import panel_render, spec_capture
from kabal.ui.app_style import AppStyle, styled_copy
from tests.test_current_note import project, real  # noqa: F401  (the real-cell fixture)

KINDS = ("capacity_ce", "profile", "dqdv", "retention")
CARD = {"capacity_ce": "efficiency", "profile": "profiles", "dqdv": "dqdv", "retention": "retention"}
PANE = {"capacity_ce": "_efficiency_pane", "profile": "_profiles_pane", "dqdv": "_dqdv_pane", "retention": "_retention_pane"}


def _title(axis: Any) -> str:
    t = axis.title.text if axis is not None and axis.title is not None else None
    return re.sub(r"<[^>]+>", "", str(t or ""))


def fingerprint(fig: go.Figure, note: str) -> dict[str, Any]:
    """What the user sees of a figure apart from colours and sizes: axis titles, legend entries, line segments, the footer note and
    the automatic ticks at a fixed plot size (2026-11-19)."""
    lay = fig.layout
    shown = styled_copy(fig, AppStyle(), None, None, [800, 500])  # the ticks the automatic rules give at one fixed plot size
    ticks = {
        name: (ax.nticks, ax.dtick, ax.tickformat, ax.tick0, ax.minor.ticks)
        for name, ax in (("x", shown.layout.xaxis), ("y", shown.layout.yaxis))
    }
    drawn =[t for t in fig.data if getattr(t, "x", None) is not None and len([v for v in t.x if v is not None]) > 0]
    return {
        "ticks": ticks,
        "x_title": _title(lay.xaxis),
        "y_title": _title(lay.yaxis),
        "y2_title": _title(getattr(lay, "yaxis2", None)),
        "legend": sorted(re.sub(r"<[^>]+>", "", str(t.name or "")) for t in fig.data if t.showlegend),
        "segments": sorted((len(t.x), round(float(min(v for v in t.x if v is not None)), 9), round(float(max(v for v in t.x if v is not None)), 9)) for t in drawn),
        "step_labels": [str(a.text) for a in lay.annotations if str(a.name or "").startswith("rate-step-") and not str(a.name).endswith("-note")],
        "note": chr(10).join(ln for ln in re.sub(r"<[^>]+>", "", note).strip().splitlines() if ln.startswith("Current")),
    }


def _renderings(catalog: Any, rate_id: str, kind: str) -> dict[str, dict[str, Any]]:
    from kabal.ui.compare_view import CompareView
    from kabal.ui.experiment_view import ExperimentView

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    spec = spec_capture.experiment_spec(view, kind, with_provenance=False)
    out: dict[str, dict[str, Any]] = {}
    out["experiment"] = fingerprint(getattr(view, PANE[kind]).object, view._card_current_lines[CARD[kind]].object)
    view._expand_plot_now(CARD[kind], kind)
    out["analyze"] = fingerprint(view._expanded_plot_pane.object, view._current_note_text)
    view.collapse_expanded_plot()

    cmp_view = CompareView(catalog=catalog)
    cmp_view.set_selected_experiments([rate_id])
    spec_capture.apply_compare(cmp_view, spec)
    cmp_view._one_plot_selector.value = spec_capture.ONE_PLOT_LABEL[kind]
    cmp_view.refresh()
    out["compare"] = fingerprint(cmp_view._one_plot_pane.object, "\n".join(cmp_view._current_note_lines))

    res = panel_render.render_spec(spec, catalog, is_dashboard=True)
    assert res.figure is not None, res.message
    out["dashboard"] = fingerprint(res.figure, "\n".join(res.footnotes))
    return out


@real
@pytest.mark.parametrize("kind", KINDS)
def test_manual_ticks_travel_from_the_experiment_into_compare_and_the_dashboard_spec(project, kind: str) -> None:  # noqa: F811
    """The ticks set in the Style panel for a plot are in its PlotSpec (the star), Compare takes them from the spec, and the same
    figure drawn with the same look gives the same axis settings wherever it is shown."""
    from kabal.ui import app_style
    from kabal.ui.compare_view import CompareView
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    ticks = {"x": {"every": 5.0, "start": 0.0, "format": "0"}, "y": {"minor": True}}
    app_style.set_view_ticks("experiment", kind, ticks)
    try:
        spec = spec_capture.with_view_colors(spec_capture.experiment_spec(view, kind, with_provenance=False), "experiment")
        assert spec.axis_ticks == ticks
        cmp_view = CompareView(catalog=catalog)
        cmp_view.set_selected_experiments([rate_id])
        spec_capture.apply_compare(cmp_view, spec)
        spec_capture.load_view_colors(spec, "compare")  # what Edit panel does with the stored look
        assert app_style.view_look("compare", kind).ticks == ticks
        res = panel_render.render_spec(spec, catalog, is_dashboard=True)
        assert res.figure is not None, res.message
        seen = [
            app_style.styled_copy(f, AppStyle(), None, app_style.PlotLook.of(ticks=spec.axis_ticks))
            for f in (res.figure, getattr(view, PANE[kind]).object)
        ]
        for shown in seen:
            ax = shown.layout.xaxis
            assert (ax.tickmode, ax.dtick, ax.tick0, ax.tickformat) == ("linear", 5.0, 0.0, ".0f")
            assert shown.layout.yaxis.minor.ticks
    finally:
        app_style.clear_view_looks()


@real
@pytest.mark.parametrize("kind", KINDS)
def test_experiment_analyze_compare_and_dashboard_draw_the_same_spec_alike(project, kind: str) -> None:  # noqa: F811
    catalog, rate_id, _other = project
    prints = _renderings(catalog, rate_id, kind)
    base = prints["dashboard"]
    for name, fp in prints.items():
        if kind in ("profile", "dqdv") and name == "compare":
            # Compare cannot colour by cycle (it says so when it loads the spec): it draws the series legend the colour bar replaces
            fp = {**fp, "legend": base["legend"]}
        diff = {k: (str(fp[k])[:300], str(base[k])[:300]) for k in fp if fp[k] != base[k]}
        assert not diff, f"{kind}: {name} differs from the dashboard: {diff}"
    assert base["x_title"] in ("Cycle", "Capacity") or kind in ("profile", "dqdv")
    assert base["note"].startswith("Currents:")


@real
@pytest.mark.parametrize("kind", ["capacity_ce", "retention"])
def test_a_capacity_line_is_cut_at_every_step_unless_connect_across_steps_is_on(project, kind: str) -> None:  # noqa: F811
    from kabal.core import plotspec as ps
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    pane = getattr(view, PANE[kind])
    cut = fingerprint(pane.object, "")["segments"]
    assert len(cut) > 4 or kind == "retention" and len(cut) == 5  # 5 steps: one piece per step, never one line through all of them
    spec = spec_capture.experiment_spec(view, kind, with_provenance=False)
    assert spec.display["connect_steps"] is False and ps.default_display(kind)["connect_steps"] is False
    view.connect_steps = True
    view._rerender_active_plots()
    joined = fingerprint(pane.object, "")["segments"]
    assert len(joined) < len(cut) and (31 in [s[0] for s in joined])  # one piece of 31 cycles per curve
    spec = spec_capture.experiment_spec(view, kind, with_provenance=False)
    assert spec.display["connect_steps"] is True  # stored in the PlotSpec: a starred panel keeps it
    dash = fingerprint(panel_render.render_spec(spec, catalog, is_dashboard=True).figure, "")["segments"]
    assert dash == joined  # ... and draws it like the plot it came from
    cmp = spec_capture.compare_spec(_compare(catalog, rate_id, spec), kind, with_provenance=False)
    assert cmp.display["connect_steps"] is True


def _compare(catalog: Any, rate_id: str, spec: Any) -> Any:
    from kabal.ui.compare_view import CompareView

    view = CompareView(catalog=catalog)
    view.set_selected_experiments([rate_id])
    spec_capture.apply_compare(view, spec)
    return view


@real
@pytest.mark.parametrize("kind", ["capacity_ce", "retention"])
def test_step_labels_above_the_plot_are_one_line_without_role_words_and_the_role_is_in_the_hover(project, kind: str) -> None:  # noqa: F811
    catalog, rate_id, _other = project
    prints = _renderings(catalog, rate_id, kind)
    labels = prints["dashboard"]["step_labels"]
    assert len(labels) == 5 and all(prints[n]["step_labels"] == labels for n in prints)  # the same in all four views
    assert not any(w in lbl.lower() for lbl in labels for w in ("recovery", "post-rate", "formation", "<br>")), labels
    from kabal.ui.experiment_view import ExperimentView

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    notes = {a.name: a.hovertext for a in getattr(view, PANE[kind]).object.layout.annotations if str(a.name or "").startswith("rate-step-")}
    assert "post-rate" in notes["rate-step-5"]  # the role stays in the tooltip (and in the Rate steps table)


def _branch_renderings(catalog: Any, rate_id: str, kind: str) -> dict[str, dict[str, Any]]:
    """The four renderings of the Experiment view's ``kind`` spec with Separate branches (round 1123b): discharge of cycle 1, charge of
    cycle 2. The spec carries the choice into Compare and the Dashboard."""
    from kabal.ui.compare_view import CompareView
    from kabal.ui.experiment_view import ExperimentView

    view = ExperimentView(catalog=catalog)
    view.branch_mode, view.branch_charge, view.branch_discharge = "separate", "2", "1"
    view.set_active_experiment(rate_id)
    spec = spec_capture.experiment_spec(view, kind, with_provenance=False)
    assert spec.analysis["branches"] == {"mode": "separate", "charge": "2", "discharge": "1"}
    out: dict[str, dict[str, Any]] = {}
    out["experiment"] = fingerprint(getattr(view, PANE[kind]).object, view._card_current_lines[CARD[kind]].object)
    view._expand_plot_now(CARD[kind], kind)
    out["analyze"] = fingerprint(view._expanded_plot_pane.object, view._current_note_text)
    view.collapse_expanded_plot()

    cmp_view = CompareView(catalog=catalog)
    cmp_view.set_selected_experiments([rate_id])
    spec_capture.apply_compare(cmp_view, spec)
    assert (cmp_view.branch_mode, cmp_view.branch_charge, cmp_view.branch_discharge) == ("separate", "2", "1")
    cmp_view._one_plot_selector.value = spec_capture.ONE_PLOT_LABEL[kind]
    cmp_view.refresh()
    out["compare"] = fingerprint(cmp_view._one_plot_pane.object, "\n".join(cmp_view._current_note_lines))

    res = panel_render.render_spec(spec, catalog, is_dashboard=True)
    assert res.figure is not None, res.message
    out["dashboard"] = fingerprint(res.figure, "\n".join(res.footnotes))
    return out


@real
@pytest.mark.parametrize("kind", ["dqdv", "profile"])
def test_separate_branches_draw_alike_in_experiment_analyze_compare_and_dashboard(project, kind: str) -> None:  # noqa: F811
    """Round 1123b: "Separate" (discharge 1, charge 2) is one spec and one drawing everywhere: the same branch curves and the same
    legend ("Cycle 1 · discharge", "Cycle 2 · charge"; Compare names the branches too, so no legend exception is needed here)."""
    catalog, rate_id, _other = project
    prints = _branch_renderings(catalog, rate_id, kind)
    base = prints["dashboard"]
    assert sorted(set(base["legend"])) == ["Cycle 1 · discharge", "Cycle 2 · charge"]
    for name, fp in prints.items():
        diff = {k: (str(fp[k])[:300], str(base[k])[:300]) for k in fp if fp[k] != base[k]}
        assert not diff, f"{kind}: {name} differs from the dashboard: {diff}"
