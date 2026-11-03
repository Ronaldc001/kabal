"""Regression: XRD smoothing must reach the plot and the "Active:" line through the real app path (workspace widgets, store, service, figure)."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from kabal.core.xrd.formats import parse_xrd_file
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.ui import figure_cache
from kabal.ui.app import KabalApp
from tests.xrd_fixtures import LOCAL_XRD

REAL = LOCAL_XRD / "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw"


@pytest.fixture()
def app(tmp_path: Path):
    if not REAL.is_file():
        pytest.skip("local XRD sample not available")
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "smooth.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell", batch="B21", cell_id="RC")
    XrdStore(cat).add_scan(parse_xrd_file(REAL), batch="B21", scan_type="ex-situ", experiment_id="EXP-0001")
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _y(fig) -> np.ndarray:
    return np.asarray(fig.data[0].y, dtype=float)


def _flush(sv) -> None:
    """Fire the pending debounced recompute now (the browser would after ~400 ms)."""
    sv.proc._debounce.cancel()
    sv.proc._apply()


def _workspace(app: KabalApp):
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sec.open_workspace()
    return sec, sec.scan_view


def test_smoothing_changes_the_plotted_trace_and_the_active_line(app: KabalApp) -> None:
    sec, sv = _workspace(app)
    sv.tabs.active = 0
    sv.pat_view.value = "processed"
    raw = _y(sv.pattern_plot.object)
    assert "smoothing" not in sv.active_line.object

    sv.proc.smooth.value = True  # the user ticks the box: the default window 11 / order 3 apply at once
    on = _y(sv.pattern_plot.object)
    assert on.shape == raw.shape and not np.allclose(on, raw)
    assert np.std(np.diff(on)) < np.std(np.diff(raw))  # visibly smoother
    assert "smoothing 11/3" in sv.active_line.object

    sv.proc.smooth_window.value = 21
    _flush(sv)
    wider = _y(sv.pattern_plot.object)
    assert not np.allclose(wider, on)
    assert "smoothing 21/3" in sv.active_line.object

    # the card follows when the workspace closes, with the same line
    sec.close_workspace()
    assert "smoothing 21/3" in sec.info.object
    assert not np.allclose(_y(sec.card_plot.object), raw)


def test_an_even_or_too_small_window_is_corrected_and_applied_not_rejected(app: KabalApp) -> None:
    """The bug: an invalid window/order pair was rejected, the old (unsmoothed) processing stayed active and only a small red line far
    below said so. Now the values that Savitzky–Golay can use are applied at once and shown in the fields with a hint."""
    _sec, sv = _workspace(app)
    sv.proc.smooth.value = True
    sv.proc.smooth_window.value = 12
    _flush(sv)
    assert sv.proc.smooth_window.value == 13 and "window 12 → 13" in sv.proc.smooth_hint.object
    assert "smoothing 13/3" in sv.active_line.object and sv.processing.smooth_window == 13
    # a window below 5 becomes 5; a high order is capped at window − 2 and comes back when the window grows again
    sv.proc.smooth_order.value = 5
    sv.proc.smooth_window.value = 3
    _flush(sv)
    assert sv.proc.smooth_window.value == 5 and sv.proc.smooth_order.value == 3 and sv.proc.smooth_order.end == 3
    assert "smoothing 5/3" in sv.active_line.object
    sv.proc.smooth_window.value = 11
    _flush(sv)
    assert sv.proc.smooth_order.value == 5 and "smoothing 11/5" in sv.active_line.object
    assert not sv.proc.smooth_hint.visible


def test_stepping_the_window_from_11_to_21_changes_the_trace_at_every_step(app: KabalApp) -> None:
    _sec, sv = _workspace(app)
    sv.tabs.active = 0
    sv.pat_view.value = "processed"
    sv.proc.smooth.value = True
    prev = _y(sv.pattern_plot.object)
    for w in range(13, 23, 2):
        sv.proc.smooth_window.value = w  # what one arrow click sends (step 2)
        _flush(sv)
        y = _y(sv.pattern_plot.object)
        assert not np.allclose(y, prev), f"window {w}: the trace did not change"
        assert f"smoothing {w}/3" in sv.active_line.object
        prev = y


def test_one_bad_field_never_blocks_the_rest_of_the_processing(app: KabalApp) -> None:
    """A field that cannot be used as typed is brought to its nearest usable value (and shown), the rest applies."""
    _sec, sv = _workspace(app)
    told: list[tuple[str, str]] = []
    sv.ctx.notify = lambda level, msg: told.append((level, msg))
    sv.proc.baseline.value = "snip"
    sv.proc.smooth.value = True
    sv.proc.snip_iter.value = 0  # below 1
    _flush(sv)
    assert sv.proc.snip_iter.value == 1 and "SNIP iterations 0 → 1" in sv.proc.hints["baseline"].object
    assert sv.processing.snip_iterations == 1 and sv.processing.smooth  # the smoothing still applies
    assert "smoothing 11/3" in sv.active_line.object
    assert not told, told


def test_the_processing_preview_shows_the_smoothed_pattern(app: KabalApp) -> None:
    _sec, sv = _workspace(app)
    sv.tabs.active = 1
    assert not any("smoothed" in (t.name or "") for t in sv.baseline_plot.object.data)
    sv.proc.smooth.value = True
    names = [t.name or "" for t in sv.baseline_plot.object.data]
    assert "smoothed (11/3)" in names, names


def test_a_peak_normalisation_without_its_peak_is_explained_and_the_rest_applies(app: KabalApp) -> None:
    _sec, sv = _workspace(app)
    sv.proc.smooth.value = True
    sv.proc.normalise.value = "peak"  # no peak position yet: the pattern stays unnormalised, the smoothing applies
    hint = sv.proc.hints["norm"]
    assert hint.visible and "Enter the peak's 2θ" in hint.object
    assert "normalised" not in sv.active_line.object and "smoothing 11/3" in sv.active_line.object
    sv.proc.norm_peak.value = 30.0
    _flush(sv)
    assert not hint.visible and "normalised" in sv.active_line.object
