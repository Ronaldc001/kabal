"""Reference phases in Compare: the library shared with the Experiment Phases tab (upload in either view), and measured references
(a scan of the project used like a CIF phase: drawn as sticks or as its scaled pattern, usable as a peak list)."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from kabal.core.xrd import phases as ph
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.storage.xrd_service import MEASURED_PREFIX, XrdService
from kabal.ui import figure_cache
from kabal.ui.app import KabalApp
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
PEAKS = (28.40, 47.30)
LIST_TEXT = "d,I\n3.1356,100\n1.9201,55\n"


def _scan(name: str, pos: float, seed: int, lam: Wavelength = CU) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(
        name=name,
        two_theta=x,
        intensity=counts,
        wavelength=lam,
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"r{seed}",
    )


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "refs.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    store = XrdStore(cat)
    for i, pot in enumerate((3.0, 3.5)):
        store.add_scan(
            _scan(f"scan{i + 1}", 28.4 + 0.1 * i, i + 1), experiment_id="EXP-0001", potential_V=pot, batch="B21"
        )
    store.add_scan(_scan("pristine reagent", 28.35, 9), scan_type="pristine")  # sample-only
    store.add_scan(_scan("no wavelength", 28.35, 10, Wavelength()), scan_type="pristine", name="no wavelength")
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _sid(app: KabalApp, name: str) -> str:
    return next(s.scan_id for s in XrdStore(app.catalog).list_scans() if s.name == name)


def _compare(app: KabalApp, kind: str = "XRD cascade"):
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(["EXP-0001"])
    cv = app.compare_view
    cv.set_selected_experiments(["EXP-0001"])
    cv._one_plot_selector.value = kind
    cv.refresh()
    return cv


# ---------------------------------------------------------------------------------------------------- the shared library


def test_a_reference_added_in_compare_is_in_the_experiment_tab_and_the_other_way_round(app: KabalApp) -> None:
    cv = _compare(app)
    x = cv._xrd
    pristine = _sid(app, "pristine reagent")
    app.experiment_view.show_sample_scan(pristine)
    tab = app.experiment_view._xrd.scan_view
    assert not x.refs.options and not tab.ph_refs.options
    # upload in Compare: listed at once in Compare and in the Phases tab of the Experiment view
    x.ref_file.filename, x.ref_file.value = "Si.csv", LIST_TEXT.encode()
    x.ref_name.value = "Si list"
    x._add_reference()
    assert any("Si list" in k for k in x.refs.options) and any("Si list" in k for k in tab.ph_refs.options)
    assert [r.name for r in XrdStore(app.catalog).list_references()] == ["Si list"]
    assert "Added" in x.ref_msg.object
    # upload in the Experiment tab: listed in Compare
    tab.ph_file.filename, tab.ph_file.value = "Ge.csv", b"d,I\n3.266,100\n2.0,60\n"
    tab.ph_name.value = "Ge list"
    tab._add_reference()
    assert any("Ge list" in k for k in x.refs.options)
    assert len(x.refs.options) == 2


def test_a_bad_upload_in_compare_says_what_is_wrong_and_adds_nothing(app: KabalApp) -> None:
    x = _compare(app)._xrd
    x._add_reference()
    assert "Choose one or more CIF" in x.ref_msg.object
    x.ref_file.filename, x.ref_file.value = "bad.csv", b"d,I\nx,1\n"
    x._add_reference()
    assert "color:#b91c1c" in x.ref_msg.object and not XrdStore(app.catalog).list_references()


def test_several_files_are_added_at_once_and_a_bad_one_never_stops_the_others(app: KabalApp) -> None:
    """Part 2 (2026-11-19): several CIF / peak-list files chosen at once, in Compare and in the workspace's Phases tab."""
    cv = _compare(app)
    x = cv._xrd
    assert x.ref_file.multiple is True
    x.ref_file.filename = ["Si.csv", "bad.csv", "Ge.csv"]
    x.ref_file.value = [LIST_TEXT.encode(), b"d,I\nx,1\n", b"d,I\n3.266,100\n2.0,60\n"]
    x.ref_name.value = "ignored name"
    x._add_reference()
    assert sorted(r.name for r in XrdStore(app.catalog).list_references()) == ["Ge", "Si"]  # each named after its file
    msg = x.ref_msg.object
    assert "Added 2 references" in msg and "bad.csv" in msg and "color:#b91c1c" in msg and "typed name is for one file" in msg
    assert len(x.refs.options) == 2
    # the workspace's Phases tab takes several files too
    pristine = _sid(app, "pristine reagent")
    app.experiment_view.show_sample_scan(pristine)
    tab = app.experiment_view._xrd.scan_view
    assert tab.ph_file.multiple is True
    tab.ph_file.filename = ["A.csv", "B.csv"]
    tab.ph_file.value = [b"d,I\n3.0,100\n", b"d,I\n2.5,100\n"]
    tab._add_reference()
    assert len(XrdStore(app.catalog).list_references()) == 4 and len(x.refs.options) == 4
    # one file with a typed name keeps the name
    x.ref_file.filename, x.ref_file.value = ["C.csv"], [b"d,I\n2.2,100\n"]
    x.ref_name.value = "Typed C"
    x._add_reference()
    assert "Typed C" in [r.name for r in XrdStore(app.catalog).list_references()]


@pytest.mark.skipif(not ph.cif_available(), reason="optional gemmi not installed")
def test_two_cif_files_at_once(app: KabalApp) -> None:
    from tests.test_xrd_phases import SI_CIF as cif

    x = _compare(app)._xrd
    x.ref_file.filename, x.ref_file.value = ["si_a.cif", "si_b.cif"], [cif.encode(), cif.encode().replace(b"5.43", b"5.66")]
    x._add_reference()
    assert sorted(r.name for r in XrdStore(app.catalog).list_references()) == ["si_a", "si_b"]


@pytest.mark.skipif(not ph.cif_available(), reason="optional gemmi not installed")
def test_a_cif_uploaded_in_compare_is_drawn_below_the_patterns(app: KabalApp) -> None:
    from tests.test_xrd_phases import SI_CIF as cif

    x = _compare(app)._xrd
    x.ref_file.filename, x.ref_file.value = "si.cif", cif.encode()
    x._add_reference()
    x.refs.value = list(x.refs.options.values())
    fig = app.compare_view._one_plot_pane.object
    assert fig.data[-1].name.startswith("si") and len(fig.data) == 3  # two patterns + the CIF band


# ------------------------------------------------------------------------------------------------------ measured references


def test_a_measured_scan_is_a_peak_list_with_the_positions_of_its_peaks(app: KabalApp) -> None:
    svc = XrdService(app.catalog)
    ref = svc.reference(MEASURED_PREFIX + _sid(app, "pristine reagent"))
    assert (
        ref.source == "peaklist"
        and ref.name == "pristine reagent"  # 1123e: the display name, no "(measured)"
        and ref.intensity.max() == pytest.approx(100.0)
    )
    tt = ph.d_to_two_theta(ref.d, CU.ka1)
    for pos in PEAKS:  # the two reflections of the synthetic pattern are among the detected peaks
        assert np.min(np.abs(tt - pos)) < 0.1, (pos, tt)
    stick = svc.stick(MEASURED_PREFIX + _sid(app, "pristine reagent"), CU, (20.0, 60.0))
    assert stick.source == "peaklist" and len(stick.two_theta) == len(ref.d)
    # usable in phase matching like any peak list: it matches the peaks of a scan of the same material
    obs = [28.4, 47.3]
    res = ph.match_phase(obs, stick, (20.0, 60.0), 0.1, "2theta", 10.0)
    assert res.score > 0.5
    assert svc.reference_exists(MEASURED_PREFIX + _sid(app, "scan1")) and not svc.reference_exists(
        MEASURED_PREFIX + "XRD-9999"
    )
    assert svc.reference_name(MEASURED_PREFIX + _sid(app, "scan1")) == "scan1"  # 1123e: the source is said apart
    assert svc.reference_source(MEASURED_PREFIX + _sid(app, "scan1")).startswith("measured pattern")


def test_a_scan_without_wavelength_cannot_be_a_reference_and_says_why(app: KabalApp) -> None:
    svc = XrdService(app.catalog)
    with pytest.raises(ph.PhaseInputError, match="wavelength"):
        svc.reference(MEASURED_PREFIX + _sid(app, "no wavelength"))


def test_the_measured_picker_lists_every_scan_and_several_references_can_be_active(app: KabalApp) -> None:
    x = _compare(app)._xrd
    labels = list(x.meas_combo.options)
    assert (
        len(labels) == 4 and any("sample" in lbl for lbl in labels) and any("pristine reagent" in lbl for lbl in labels)
    )
    x.ref_file.filename, x.ref_file.value = "Si.csv", LIST_TEXT.encode()
    x.ref_name.value = "Si list"
    x._add_reference()
    x.refs.value = list(x.refs.options.values())  # one library phase ...
    for lbl in labels:
        if lbl.startswith("pristine reagent"):
            x.meas_combo.committed = [1, lbl]  # ... and a measured reference
    assert x.measured == [_sid(app, "pristine reagent")]
    assert x.all_refs() == [*x.refs.value, MEASURED_PREFIX + _sid(app, "pristine reagent")]
    sticks = [t for t in app.compare_view._one_plot_pane.object.data if isinstance(t.meta, dict) and t.meta.get("kabal_ref")]
    assert {t.name for t in sticks} == {"Si list", "pristine reagent"}  # both below the patterns, own labels (1123e: no "(measured)")
    assert len(x._pattern_rows.objects) == 1
    x._remove_measured(x.measured[0])
    assert x.measured == [] and len(x.meas_list.objects) == 0


def test_a_measured_reference_drawn_as_a_scaled_pattern_and_in_the_spec(app: KabalApp) -> None:
    cv = _compare(app)
    x = cv._xrd
    pristine = _sid(app, "pristine reagent")
    x.measured = [pristine]
    x.meas_mode.value = "pattern"
    fig = cv._one_plot_pane.object
    band = [t for t in fig.data if isinstance(t.meta, dict) and t.meta.get("kabal_ref")][-1]
    assert band.name == "pristine reagent" and band.mode == "lines" and len(band.x) > 100  # a line, not sticks (1123e: no "(measured)")
    assert np.nanmax(np.asarray(fig.data[0].y, dtype=float)) > np.nanmax(
        np.asarray(band.y, dtype=float)
    )  # sits below the patterns
    spec = cv.to_plot_spec("xrd_cascade")
    assert MEASURED_PREFIX + pristine in spec.display["references"] and spec.display["measured_mode"] == "pattern"
    x.measured, x.meas_mode.value = [], "sticks"
    cv.apply_plot_spec(spec)
    assert x.measured == [pristine] and x.meas_mode.value == "pattern"


def test_phase_evolution_follows_a_measured_reference(app: KabalApp) -> None:
    cv = _compare(app, "XRD phase evolution")
    x = cv._xrd
    x.measured = [_sid(app, "pristine reagent")]
    x._changed()
    fig = cv._one_plot_pane.object
    assert fig.data and fig.data[0].name.startswith("pristine reagent") and "(measured)" not in fig.data[0].name  # 1123e


def test_upload_message_and_reference_window_message_are_two_panes(app: KabalApp) -> None:
    # 2026-11-21: ``ref_msg`` was assigned twice (the upload message went to the Reference peak section)
    x = _compare(app)._xrd
    assert x.ref_msg is not x.ref_win_msg
    x._add_reference()
    assert "Choose one or more CIF" in x.ref_msg.object and "Choose one or more CIF" not in x.ref_win_msg.object
    x.ref_lo.value, x.ref_hi.value = 30.0, 29.0
    x._store_reference_window()
    assert "from &lt; to" in x.ref_win_msg.object and "from &lt; to" not in x.ref_msg.object
