"""2026-11-21: "✎ Edit legend" on every Plotly plot of the app (XPS, XRD, EIS, DRT, cycling; Experiment, Analyze, Compare, Dashboard).

The toggle is placed by one bridge under the legend of every :class:`~kabal.ui.app_style.StyledPlotly`; a legend dragged or renamed is
stored in the view's look (``style_group`` + kind) or handed to the Dashboard panel (``on_look_edited``). So every interactive plot must
be a ``StyledPlotly`` with a group and a kind, or have ``on_look_edited`` wired; these tests check the sources and the panes."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from kabal.core.xrd.semiquant import PhaseSignal, ScanSignals
from kabal.ui import app_style
from kabal.ui.app_style import StyledPlotly

UI = Path(__file__).parents[1] / "src" / "kabal" / "ui"
#: plain Plotly panes that are not interactive plots of the app: the export previews (a picture of the file to save)
PLAIN_ALLOWED = {"export_dialog.py", "figures_view.py"}
#: StyledPlotly without a ``style_group`` keyword, and why the legend edit still lands somewhere
NO_GROUP_ALLOWED = {
    "dashboard_present.py": "the Dashboard's expanded / presented panel: on_look_edited is set to the panel shown (dashboard_view)",
    "xrd_view.py": "plot_pane(): style_group is 'experiment' whenever a kind is given, and every caller gives one (checked below)",
    # the legacy tabs: built but never placed in the canvas (KabalApp._legacy_tabs_shown), so never on screen
    "profiles_view.py": "legacy tab, not shown", "dqdv_view.py": "legacy tab, not shown", "efficiency_view.py": "legacy tab, not shown",
}


def _calls(name: str) -> list[tuple[str, ast.Call]]:
    out = []
    for f in sorted(UI.glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                fn = node.func
                full = ast.unparse(fn)
                if full == name or full.endswith("." + name) and name != "StyledPlotly":
                    out.append((f.name, node))
    return out


def test_every_interactive_plot_is_a_styled_pane() -> None:
    plain = sorted({f for f, _n in _calls("pn.pane.Plotly")} - PLAIN_ALLOWED)
    assert not plain, f"plain pn.pane.Plotly (no ✎ Edit legend) in {plain}"


def test_every_styled_pane_names_its_view_and_kind() -> None:
    missing = []
    for f, node in _calls("StyledPlotly"):
        kws = {k.arg for k in node.keywords}
        if "style_group" not in kws and f not in NO_GROUP_ALLOWED:
            missing.append(f"{f}:{node.lineno}")
        if "style_group" in kws and not ({"style_kind", "kind_fn"} & kws) and f not in NO_GROUP_ALLOWED:
            missing.append(f"{f}:{node.lineno} (no kind)")
    assert not missing, f"StyledPlotly without a view / kind (its legend edits would be lost): {missing}"
    # xrd_view.plot_pane: every call passes a kind
    for f, node in _calls("plot_pane"):
        if f == "xrd_view.py":
            assert any(k.arg == "kind" for k in node.keywords), f"plot_pane without a kind at {f}:{node.lineno}"


@pytest.fixture
def clean_looks():
    app_style.clear_view_looks()
    yield
    app_style.clear_view_looks()


def _columns():
    from kabal.ui.xrd_semiquant import SqColumn

    a = ScanSignals([PhaseSignal("lp", "LPSCl", 200.0, 10.0, (30.0,), 0, True), PhaseSignal("v", "V2S3", 100.0, 5.0, (15.5,), 0, False)])
    b = ScanSignals([PhaseSignal("lp", "LPSCl", 0.0, 0.0, (), 2, True, 2), PhaseSignal("v", "V2S3", 50.0, 5.0, (15.5,), 0, False)])
    return [SqColumn("s1", "Pristine", None, a), SqColumn("s2", "D 0.50 V", 0.5, b)]


def test_the_xrd_semiquant_legend_is_editable_and_stored_in_the_compare_look(clean_looks) -> None:
    from kabal.ui.xrd_semiquant import STYLE_KIND, SemiQuantCard

    card = SemiQuantCard(lambda: None)
    card.show(_columns(), {}, None, None, [])
    pane = card.plot_box.objects[0]
    assert isinstance(pane, StyledPlotly) and (pane.style_group, pane.style_kind) == ("compare", STYLE_KIND)
    pane.legend_edit = True
    assert pane.config["edits"] == {"legendPosition": True, "legendText": True, "axisTitleText": True}
    i = next(k for k, t in enumerate(pane.object.data) if (t.meta or {}).get("kabal_semiquant") == "v")
    pane.restyle_data = [{"name": ["V₂S₃ (host)"]}, [i]]
    assert "V₂S₃ (host)" in app_style.view_look("compare", STYLE_KIND).legends.values()
    shown = pane._to_figure(pane.object)
    assert "V₂S₃ (host)" in [t.name for t in shown.data]
    # a redraw of the card keeps the edit mode and the name
    card.show(_columns(), {}, None, None, [])
    again = card.plot_box.objects[0]
    assert again is not pane and again.legend_edit
    assert "V₂S₃ (host)" in [t.name for t in again._to_figure(again.object).data]


def test_the_dashboard_overlay_hands_a_legend_edit_to_the_panel_shown(monkeypatch) -> None:
    from kabal.ui import dashboard_view

    src = Path(dashboard_view.__file__).read_text(encoding="utf-8")
    assert "self.overlay.plot.on_look_edited = lambda look, pid=panel_id: self._panel_look_edited(pid, look)" in src
