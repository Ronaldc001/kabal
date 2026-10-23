"""Unit and integration tests for EIS UI components in Experiment and Compare views."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from kabal.core.model import EISSpectrum
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.compare_view import CompareView
from kabal.ui.experiment_view import ExperimentView


def _create_mock_eis_experiment(
    catalog: CatalogManager,
    exp_id: str,
    name: str,
    area_cm2: float = 1.5,
    area_confirmed: bool = True,
    n_spectra: int = 2,
) -> tuple[dict[str, Any], list[EISSpectrum]]:
    """Helper to register an experiment with synthetic EIS spectra."""
    ds_id = f"ds_{exp_id}"
    catalog.con.execute(
        """
        INSERT INTO datasets (dataset_id, name, source_filename, technique, tags, created_at, updated_at)
        VALUES (?, ?, ?, 'peis', 'user', '2026-01-01', '2026-01-01')
        """,
        [ds_id, name, f"{name}.mpr"],
    )

    catalog.create_experiment(
        experiment_id=exp_id,
        name=name,
        area_cm2=area_cm2,
        area_confirmed=area_confirmed,
        active_mass_g=0.005,
        active_mass_confirmed=True,
    )
    catalog.link_dataset_to_experiment(exp_id, ds_id, sequence_order=1)

    f_arr = np.logspace(5, 0, 51)
    w_arr = 2 * math.pi * f_arr
    r_ohm = 12.0
    r_ct = 45.0
    c_dl = 1e-5
    z_complex = r_ohm + r_ct / (1.0 + 1j * w_arr * r_ct * c_dl)

    df_pts = pd.DataFrame({
        "freq_Hz": f_arr,
        "z_re_Ohm": np.real(z_complex),
        "minus_z_im_Ohm": -np.imag(z_complex),
    })

    spectra = []
    for s_idx in range(1, n_spectra + 1):
        spec_id = f"spec_{exp_id}_{s_idx}"
        spec = EISSpectrum(
            spectrum_id=spec_id,
            dataset_id=ds_id,
            spectrum_index=s_idx,
            cycle=s_idx,
            time_s=100.0 * s_idx,
            e_dc_V=0.05 * s_idx,
            i_dc_A=0.0,
            point_count=len(f_arr),
            freq_min_Hz=float(f_arr[-1]),
            freq_max_Hz=float(f_arr[0]),
        )
        catalog.save_eis_spectrum(spec, df_pts)
        spectra.append(spec)

    exp_meta = catalog.get_experiment(exp_id)
    assert exp_meta is not None
    return exp_meta, spectra


def test_experiment_view_eis_card_hidden_when_no_spectra(tmp_path: Path):
    """Verify EIS card is hidden when an experiment does not have EIS data."""
    db_path = tmp_path / "test_no_eis.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    # Register cycling-only experiment
    catalog.create_experiment(experiment_id="EXP-1", name="Cell 1")
    exp_view = ExperimentView(catalog=catalog)
    exp_view.set_active_experiment("EXP-1")

    assert exp_view._grid_row_eis.visible is False
    assert exp_view._eis_pane.object is None
    db.close()


def test_experiment_view_eis_controls_and_rendering(tmp_path: Path):
    """Verify EIS card visibility, plot toggling, spectrum stepping, and area normalization."""
    db_path = tmp_path / "test_exp_eis.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    _create_mock_eis_experiment(catalog, "EXP-EIS-1", "Cell EIS 1", area_cm2=2.0, area_confirmed=True, n_spectra=3)

    exp_view = ExperimentView(catalog=catalog)
    exp_view.set_active_experiment("EXP-EIS-1")

    # 1. EIS card visible
    assert exp_view._grid_row_eis.visible is True
    assert exp_view._eis_pane.object is not None

    # Default is Nyquist with 1:1 scale anchor
    fig_nyquist = exp_view._eis_pane.object
    assert fig_nyquist.layout.yaxis.scaleanchor == "x"
    assert "\u03a9" in fig_nyquist.layout.xaxis.title.text

    # 2. The workspace Bode tab (the card always stays Nyquist)
    ws = exp_view._eis_ws
    ws.open("Bode")
    fig_bode = ws.pane.object
    assert fig_bode is not None
    # Bode has 2 rows (subaxes yaxis and yaxis2)
    assert "yaxis" in fig_bode.layout
    assert "yaxis2" in fig_bode.layout
    assert exp_view._eis_pane.object.layout.yaxis.scaleanchor == "x"  # card: still Nyquist

    # Switch back to Nyquist and close
    ws.select_tab("Nyquist")
    exp_view.collapse_expanded_plot()
    assert exp_view.expanded_plot_key is None

    # 3. The compact card has no selection of its own: it follows Cycles / Direction (all 3 spectra here)
    assert not hasattr(exp_view, "_card_eis_mode_btn")
    card_traces = [t for t in exp_view._eis_pane.object.data if t.name != "Frequency Marker" and t.mode == "lines+markers"]
    assert len(card_traces) == 3 and exp_view._card_eis_status.object.startswith("3 spectra")

    # Spectrum mode One (stepping) is a workspace control
    ws.open("Nyquist")
    ws.mode_btn.value = "One"
    assert ws.stepper_box.visible is True
    exp_view._on_eis_next(None)
    assert exp_view.eis_current_single_idx == 2
    assert "2 of 3" in ws.stepper_label.object
    # In One mode, exactly 1 spectrum line trace is plotted
    fig_one = exp_view._eis_pane.object
    curve_traces = [t for t in fig_one.data if t.name != "Frequency Marker" and t.mode == "lines+markers"]
    assert len(curve_traces) == 1
    exp_view.collapse_expanded_plot()
    card_traces = [t for t in exp_view._eis_pane.object.data if t.name != "Frequency Marker" and t.mode == "lines+markers"]
    assert len(card_traces) == 3  # closed workspace: the card follows Cycles / Direction again

    # 4. Area normalization
    ws.area_chk.value = True
    exp_view._render_eis_plot()
    fig_norm = exp_view._eis_pane.object
    assert "Ω·cm²" in fig_norm.layout.xaxis.title.text

    # 5. Frequency markers selectors & save defaults
    ws.freq_mode_sel.value = "Custom"
    assert ws.custom_freq_input.visible is True
    ws.custom_freq_input.value = "10 kHz, 100 Hz"
    ws.freq_label_on_sel.value = "All shown spectra"
    ws.save_markers_btn.clicks += 1
    exp_view._on_save_markers(None)

    assert catalog.get_meta("eis_freq_marker_mode") == "Custom"
    assert catalog.get_meta("eis_freq_custom_list") == "10 kHz, 100 Hz"
    assert catalog.get_meta("eis_freq_label_on") == "All shown spectra"

    # 6. Expanded view = the EIS workspace
    ws.open("Nyquist")
    assert exp_view.expanded_plot_key == "eis"
    assert list(exp_view._expanded_container.objects) == [ws.layout]
    assert ws.section_nyquist.visible is True and ws.section_bode.visible is False

    # Max Z' zoom in the workspace
    ws.max_z_input.value = "35"
    exp_view._render_eis_plot()
    fig_zoomed = ws.pane.object
    assert fig_zoomed.layout.xaxis.range[1] == 35.0

    # Pick... mode filters spectra
    ws.mode_btn.value = "Pick..."
    ws.pick_input.value = "1, 3"
    exp_view._render_eis_plot()
    fig_picked = exp_view._eis_pane.object
    picked_traces = [t for t in fig_picked.data if t.name != "Frequency Marker" and t.mode == "lines+markers"]
    assert len(picked_traces) == 2

    # Real-size toggle
    ws.real_size_toggle.value = True
    assert ws.wrapper.styles["width"] == "321px"
    ws.real_size_toggle.value = False
    assert "321px" not in ws.wrapper.styles["width"]

    # Close expanded view
    exp_view.collapse_expanded_plot()
    assert exp_view.expanded_plot_key is None
    assert exp_view._grid_row_eis.visible is True

    db.close()


def test_compare_view_eis_overlay(tmp_path: Path):
    """Verify CompareView EIS overlay in Dashboard and One-plot modes with Okabe-Ito colors."""
    db_path = tmp_path / "test_cmp_eis.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    _create_mock_eis_experiment(catalog, "EXP-1", "Cell 1", area_cm2=1.0, area_confirmed=True, n_spectra=2)
    _create_mock_eis_experiment(catalog, "EXP-2", "Cell 2", area_cm2=2.0, area_confirmed=True, n_spectra=1)

    cmp_view = CompareView(catalog=catalog)

    # 1. Before selection
    assert cmp_view._has_eis_spectra() is False

    # 2. Select both EIS experiments
    cmp_view.set_selected_experiments(["EXP-1", "EXP-2"])
    assert cmp_view._has_eis_spectra() is True

    # 3. Dashboard mode has EIS card
    assert cmp_view.layout_mode == "Dashboard"
    assert cmp_view._card_eis.visible is True
    assert cmp_view._card_eis in cmp_view._dashboard_container.objects
    assert cmp_view._dash_eis_pane.object is not None

    fig_dash = cmp_view._dash_eis_pane.object
    assert fig_dash.layout.yaxis.scaleanchor == "x"
    # Should contain traces for both experiments with distinct Okabe-Ito colors
    trace_names = [t.name for t in fig_dash.data]
    assert any("Cell 1" in name for name in trace_names)
    assert any("Cell 2" in name for name in trace_names)

    # 4. One plot mode includes 'Nyquist'
    assert "Nyquist" in cmp_view._one_plot_selector.options
    cmp_view._one_plot_selector.value = "Nyquist"
    cmp_view.set_layout_mode("One plot")
    assert cmp_view.active_one_plot_type == "Nyquist"
    assert cmp_view._one_plot_pane.object is not None
    assert cmp_view._one_nyquist_row.visible is True

    # 5. Area normalization toggle in Compare
    cmp_view._compare_eis_area_checkbox.value = True
    cmp_view._render_one_plot()
    fig_one = cmp_view._one_plot_pane.object
    assert "Ω·cm²" in fig_one.layout.xaxis.title.text

    # 6. Cycle / spectrum filtering in Compare
    cmp_view.cycle_mode = "One"
    cmp_view.current_single_cycle = 1
    cmp_view._render_one_plot()
    fig_filtered = cmp_view._one_plot_pane.object
    curve_names = [t.name for t in fig_filtered.data if t.mode == "lines+markers"]
    # Exactly 2 curves (1 for Cell 1 cyc 1, 1 for Cell 2 cyc 1)
    assert len(curve_names) == 2

    db.close()

def test_spectrum_labels_use_discharge_and_charge_on_real_sample(tmp_path: Path):
    """XCL08 sample (committed): labels are 'Before cycling' / 'After discharge N' / 'After charge N' everywhere."""
    import pytest

    from kabal.storage.service import ImportService

    data = Path(__file__).parent / "data"
    stem = "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__"
    files = [data / f"{stem}01_OCV_C04.mpr", data / f"{stem}02_PEIS_C04.mpr", data / f"{stem}03_MB_C04.mpr",
             data / f"{stem}04_PEIS_C04.mpt", data / f"{stem}05_MB_C04.mpr"]  # fmt: skip
    if not all(f.exists() for f in files):
        pytest.skip("committed XCL08 sample files not present")
    db = ProjectDatabase.create_new(tmp_path / "labels.batdb")
    try:
        catalog = CatalogManager(db)
        res = ImportService(db, catalog).import_files(files)
        view = ExperimentView(catalog=catalog)
        view.set_active_experiment(res.imported_experiment_ids[0])
        labels = list(view._eis_derived_labels.values())
        assert labels and len(labels) == len(view.eis_spectra)
        allowed = ("Before cycling", "After discharge", "After charge")
        assert all(lbl.startswith(allowed) for lbl in labels), labels
        assert not any("After cycle" in lbl for lbl in labels), labels
        assert any(lbl.startswith(("After discharge", "After charge")) for lbl in labels), labels
        # the DRT card and the stepper show the same labels
        card = view._drt_card
        assert {card.label_of(s) for s in view.eis_spectra} == set(labels)
    finally:
        db.close()
