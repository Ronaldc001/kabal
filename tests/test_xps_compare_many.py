"""XPS Compare shows every ticked sample (2026-11-17: it showed at most 3)."""

from __future__ import annotations

import pytest

from kabal.core.xps.calibration import Calibration
from kabal.storage.xps import XpsStore
from kabal.ui import xps_compare_render as xr
from kabal.ui.app import KabalApp
from tests.test_xps_compare import _sample
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)

SPEC = [
    ("B21_prist_01", 160.5, 282.0, "pristine", None),
    ("B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1),
    ("B21_25V_Ch_02", 161.1, 282.6, "charged", 2.5),
    ("B21_-013V_Dch_03", 160.2, 281.6, "discharged", -0.13),
    ("B21_05V_Dch_04", 160.3, 281.7, "discharged", 0.5),
    ("B21_unk_05", 160.4, 281.9, "unknown", None),
    ("B21_unk_06", 160.6, 282.1, "unknown", None),
]


@pytest.fixture()
def many(app: KabalApp) -> tuple[XpsStore, list[str]]:  # noqa: F811
    store = XpsStore(app.catalog)
    ids = [_sample(store, *row) for row in SPEC]
    for i in ids:
        store.set_calibration(i, Calibration("c1s", reference_eV=284.8))
    return store, ids


def test_every_ticked_sample_is_drawn_in_every_view(many, app: KabalApp) -> None:  # noqa: F811
    store, ids = many
    assert len(xr.ordered_entries(store, ids)) == len(ids)
    for stacked in (False, True):
        fig, notes = xr.figure_regions(store, {"samples": ids, "line": "S 2p", "show": "data", "normalise": "none"}, {"offset": 0.3}, stacked)
        assert len(fig.data) == len(ids), notes
    cv = app.compare_view
    cv.catalog = app.catalog
    from kabal.ui.xps_compare import XPS_BUTTON

    cv._plot_buttons.value = XPS_BUTTON
    cv.set_selected_xps(ids)
    assert list(cv._xps.samples.value) == ids
    assert len(cv._one_plot_pane.object.data) == len(ids)


def test_ticking_samples_one_by_one_in_the_library_draws_each(many, app: KabalApp) -> None:  # noqa: F811
    _store, ids = many
    app.mode_switch.value = "Compare"
    cv = app.compare_view
    seen = []
    for n, i in enumerate(ids, start=1):
        app.sidebar.toggle_xps_comparison(i, True)
        fig = cv._one_plot_pane.object
        seen.append((n, list(cv._xps.samples.value).__len__(), len(fig.data)))
    assert [(a, b, c) for a, b, c in seen] == [(n, n, n) for n in range(1, len(ids) + 1)], seen
