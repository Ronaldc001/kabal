"""Phase 10b: Compare overlay with the reference phases (CIF / peak list) in lanes under the patterns, as in the cascade.

The patterns share one baseline; each reference gets its own lane below them in its colour. Reflection positions follow the scans'
wavelength; when Cu and Mo scans are compared the axis is d and the reflections are placed by d (valid for both)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd import XrdStore
from kabal.ui import figure_cache
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from kabal.ui.panel_render import RenderResult
from tests.test_xrd_compare_figures import project  # noqa: F401  (fixture)
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
MO = Wavelength.from_radiation("Mo", "file")
MAX = ProcessingParams(normalise="max")


def _lines_on(fig, yaxis: str) -> list:
    return [t for t in fig.data if t.mode == "lines" and (t.yaxis or "y") == yaxis]


def _tt(d: float, lam: float) -> float:
    return float(2.0 * np.degrees(np.arcsin(lam / (2.0 * d))))


def _add_ref(svc, name: str, text: str) -> str:
    return svc.store.add_reference(name, "peaklist", text, f"{name}.csv", hashlib.sha256(text.encode()).hexdigest()).ref_id


def test_overlay_draws_the_reference_in_a_lane_under_patterns_on_one_baseline(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, ref = project
    base = xr.figure_compare(svc, ids, MAX, "2theta")
    out = xr.figure_compare(svc, ids, MAX, "2theta", references=[ref])
    pats = _lines_on(out.figure, "y")
    assert len(pats) == len(_lines_on(base.figure, "y")) == 3
    # one shared baseline: no offset, every normalised pattern peaks at 1 on the same axis
    assert all(float(np.max(t.y)) == pytest.approx(1.0) for t in pats)
    assert [float(np.min(t.y)) for t in pats] == pytest.approx([float(np.min(t.y)) for t in _lines_on(base.figure, "y")])
    sticks = _lines_on(out.figure, "y2")
    assert len(sticks) == 1 and sticks[0].name == "Si list" and sticks[0].line.color == xr.xp.REFERENCE_COLORS[0]
    xs = sorted({round(float(v), 3) for v in sticks[0].x if v is not None})
    assert xs == pytest.approx([_tt(3.1356, CU.ka1), _tt(1.9201, CU.ka1)], abs=2e-3)  # positions for the scans' Cu wavelength
    # the strip is under the patterns (a lower subplot domain) and the lane is named in the phase colour
    assert out.figure.layout.yaxis2.domain[1] < out.figure.layout.yaxis.domain[0]
    assert any(a.text == "Si list" and a.yref == "y2" and a.font.color == xr.xp.REFERENCE_COLORS[0] for a in out.figure.layout.annotations)
    # the legend lists the patterns only
    assert all(t.showlegend is False for t in sticks)


def test_two_references_get_separate_lanes(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, ref = project
    other = _add_ref(svc, "Li2S list", "d,I\n3.30,100\n2.02,80\n")
    out = xr.figure_compare(svc, ids, MAX, "2theta", references=[ref, other])
    a, b = _lines_on(out.figure, "y2")
    ya, yb = [v for v in a.y if v is not None], [v for v in b.y if v is not None]
    assert min(ya) >= max(yb) or min(yb) >= max(ya)  # no overlap between the lanes
    assert min(ya) > min(yb)  # the first reference is the lane right under the patterns
    assert a.line.color != b.line.color


def test_a_missing_reference_is_a_note_and_no_reference_means_no_strip(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, _ref = project
    gone = xr.figure_compare(svc, ids, MAX, "2theta", references=["REF-gone"])
    assert any("no longer in the library" in n for n in gone.notes) and "yaxis2" not in gone.figure.layout
    assert "yaxis2" not in xr.figure_compare(svc, ids, MAX, "2theta").figure.layout


def _mo_scan(name: str) -> ParsedScan:
    x, y, _ = synthetic_pattern([(13.0, 0.08, 0.5, 400.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02)
    return ParsedScan(
        name=name, two_theta=x, intensity=np.random.default_rng(9).poisson(y).astype(float), wavelength=MO,
        format="ascii", source_filename=f"{name}.xy", file_hash="mo1",
    )  # fmt: skip


def test_mixed_wavelengths_place_the_reflections_by_d_and_cover_every_scan(project) -> None:  # noqa: F811
    _db, _cat, svc, ids, ref = project
    mo = svc.store.add_scan(_mo_scan("mo scan")).scan_id
    # d = 1.0 Å is seen only by the Mo scan (2θ 41.5° with Mo; 100.9° with Cu, beyond the Cu scans' 20 - 60°)
    short = _add_ref(svc, "short d", "d,I\n1.0,100\n3.1356,40\n")
    out = xr.figure_compare(svc, [ids[0], mo], MAX, "2theta", references=[ref, short])
    assert out.axis == "d"
    assert any("placed by their d spacing" in n for n in out.notes), out.notes
    by_name = {t.name: sorted({round(float(v), 4) for v in t.x if v is not None}) for t in _lines_on(out.figure, "y2")}
    assert by_name["Si list"] == pytest.approx([1.9201, 3.1356], abs=1e-3)
    assert by_name["short d"] == pytest.approx([1.0, 3.1356], abs=1e-3)  # not cut off by the Cu 2θ range
    # Q works too and does not depend on the wavelength either
    q = xr.figure_compare(svc, [ids[0], mo], MAX, "Q", references=[ref])
    qs = sorted({round(float(v), 3) for v in _lines_on(q.figure, "y2")[0].x if v is not None})
    assert qs == pytest.approx([2 * np.pi / 3.1356, 2 * np.pi / 1.9201], abs=2e-3)


def test_the_overlay_panel_keeps_its_references(project) -> None:  # noqa: F811
    _db, cat, svc, ids, ref = project
    spec = xr.make_spec(svc, "xrd_compare", ids, MAX, {"references": [ref]})
    assert spec.display["references"] == [ref] and spec.display["measured_mode"] == "sticks"
    res = RenderResult(kind=spec.kind)
    xr.render_xrd_spec(spec, cat, res)
    assert [t.name for t in _lines_on(res.figure, "y2")] == ["Si list"]
    old = xr.make_spec(svc, "xrd_compare", ids, MAX, {})  # a panel made before 10b: no references, no strip
    res = RenderResult(kind=old.kind)
    xr.render_xrd_spec(old, cat, res)
    assert res.figure is not None and "yaxis2" not in res.figure.layout


# --------------------------------------------------------------------------------------------------------- the Compare view


@pytest.fixture()
def app(tmp_path: Path):
    from tests.test_xrd_normalisation import _project

    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    _project(tmp_path / "ui.batdb")
    a = KabalApp(initial_db_path=tmp_path / "ui.batdb")
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def test_compare_overlay_shows_the_reference_section_and_draws_the_lanes(app: KabalApp) -> None:
    text = "d,I\n3.1356,100\n1.9201,55\n"
    ref = XrdStore(app.catalog).add_reference("Si list", "peaklist", text, "si.csv", hashlib.sha256(text.encode()).hexdigest()).ref_id
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(["EXP-0001"])
    cv = app.compare_view
    cv.set_selected_experiments(["EXP-0001"])
    cv.refresh()
    cv._one_plot_selector.value = "XRD overlay"
    x = cv._xrd
    assert x._sec_refs.visible
    x._apply_references([ref])
    cv.refresh()
    fig = cv._one_plot_pane.object
    assert [t.name for t in _lines_on(fig, "y2")] == ["Si list"]
    spec = cv.to_plot_spec("xrd_compare")
    assert spec.display["references"] == [ref]
    # the dashboard panel draws the same figure
    res = RenderResult(kind=spec.kind)
    xr.render_xrd_spec(spec, app.catalog, res)
    assert [t.name for t in _lines_on(res.figure, "y2")] == ["Si list"]
