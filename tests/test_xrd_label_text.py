"""2026-11-20 (second round): the "Label text" of the ordered XRD figures (State + potential | Potential only | Display name | Full
name), labels cut with "…" (full text on hover), typeset ticks, and the names right of the plot off by default with Potential labels."""

from __future__ import annotations

import re

from kabal.core import plotspec as ps
from kabal.core.xrd.path import LABEL_MAX_CHARS, fit_label, potential_only_labels
from kabal.core.xrd.processing import ProcessingParams
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)
from tests.test_xrd_path import series  # noqa: F401  (fixture)


def _plain(t: str) -> str:
    return re.sub("<[^>]+>", "", t)


def _top_down(axis) -> list[str]:
    return [t for _v, t in sorted(zip(axis.tickvals, axis.ticktext, strict=True), key=lambda p: -p[0])]


def test_fit_label_and_potential_only() -> None:
    assert fit_label("Pristine") == "Pristine"
    long = "2026_11_16_RC_TiS2Only_B25_Disc_0p50V"
    cut = fit_label(long, 16)
    assert len(cut) == 16 and cut.endswith("…") and long.startswith(cut[:-1])
    assert fit_label("  a   b  ", 16) == "a b"
    assert potential_only_labels(["pristine", "discharged", "charged", "unknown", "pristine"], [None, -0.4, 1.65, None, 1.65]) == [
        "Pristine", "−0.40 V", "1.65 V", "?", "1.65 V",
    ]  # fmt: skip


def test_label_text_modes_cut_typeset_and_hover(series) -> None:  # noqa: F811
    svc, ids = series  # charged 2.0, discharged -0.40, pristine, charged 1.6, discharged -0.13
    prm = ProcessingParams()
    long_name = "V2S3-Li2S 1:1M composite after the first discharge"
    svc.store.update_scan(ids[1], name=long_name)  # the display name; its file name stays "s1.xy"
    hm = lambda text: xr.figure_heatmap(svc, ids, prm, norm={"normalise": "max"}, order="path", y_labels="potential", label_text=text)
    assert [_plain(t) for t in _top_down(hm("state_potential").figure.layout.yaxis)] == ["Pristine", "D −0.13 V", "D −0.40 V", "C 1.60 V", "C 2.00 V"]
    assert [_plain(t) for t in _top_down(hm("potential").figure.layout.yaxis)] == ["Pristine", "−0.13 V", "−0.40 V", "1.60 V", "2.00 V"]
    shown = _top_down(hm("display_name").figure.layout.yaxis)
    assert _plain(shown[2]) == "V2S3-Li2S 1:1M…" and len(_plain(shown[2])) <= LABEL_MAX_CHARS  # cut (the space at the cut dropped)
    assert "V<sub>2</sub>S<sub>3</sub>" in shown[2]  # typeset after the cut
    assert [_plain(t) for t in _top_down(hm("full_name").figure.layout.yaxis)] == ["s2", "s4", "s1", "s3", "s0"]  # the file names
    # the full text is in the hover of the row markers
    fig = hm("display_name").figure
    markers = next(t for t in fig.data if t.name == "scan potentials")
    assert long_name in list(markers.hovertext)
    # the cascade: the hover of the trace carries the full tick text
    cas = xr.figure_cascade(svc, ids, prm, order="path", y_labels="potential", label_text="display_name", side_names=False)
    assert any(long_name in (t.hovertemplate or "") for t in cas.figure.data)
    assert not [a for a in cas.figure.layout.annotations if a.name == "kabal-cascade-label"]  # no names on the right
    with_names = xr.figure_cascade(svc, ids, prm, order="path", y_labels="potential", side_names=True)
    assert len([a for a in with_names.figure.layout.annotations if a.name == "kabal-cascade-label"]) == 5
    # the left margin stays within about 20 % of a 560-px plot even with long names
    assert cas.figure.layout.margin.l <= 7 * LABEL_MAX_CHARS + 40
    soc = xr.figure_soc(svc, ids, prm, order="path", y_labels="potential", label_text="display_name", side_names=False)
    assert not [a for a in soc.figure.layout.annotations if a.name == "kabal-soc-label"]
    assert any(long_name in (t.hovertemplate or "") for t in soc.figure.data)


def test_app_typesetting_reaches_plain_tick_texts() -> None:
    import plotly.graph_objects as go

    from kabal.ui.app_style import apply_typesetting, needs_typesetting

    fig = go.Figure(go.Scatter(x=[0, 1], y=[0, 1]))
    fig.update_yaxes(tickmode="array", tickvals=[0, 1], ticktext=["V2S3", "C04"])
    assert needs_typesetting(fig)
    apply_typesetting(fig)
    assert list(fig.layout.yaxis.ticktext) == ["V<sub>2</sub>S<sub>3</sub>", "C04"]


def test_the_controls_default_and_travel_in_the_plotspec(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD cascade"
    assert x.label_text.value == "state_potential" and x.side_names.value is False
    assert x.label_text.visible and x.side_names.visible  # Potential labels: both offered
    x.y_labels.value = "intensity"
    assert not x.label_text.visible and not x.side_names.visible
    x.y_labels.value = "potential"
    x.label_text.value, x.side_names.value = "full_name", True
    spec = x.to_spec(with_provenance=False)
    assert spec.display["label_text"] == "full_name" and spec.display["side_names"] is True
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.label_text.value, x.side_names.value = "potential", False
    x.apply_spec(parsed.spec)
    assert x.label_text.value == "full_name" and x.side_names.value is True
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    x.scan_order.value = "path"
    assert x.label_text.visible and not x.side_names.visible  # the heatmap has no names on the right
    assert x.to_spec(with_provenance=False).display["label_text"] == "full_name"
