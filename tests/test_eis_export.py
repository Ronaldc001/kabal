"""Phase 9b.1 item 6: DRT CSV and spectrum CSV (DRTtools format) exports."""

from __future__ import annotations

import io
import math
import zipfile
from pathlib import Path

import numpy as np
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.compare_view import CompareView
from kabal.ui.experiment_view import ExperimentView
from tests.test_eis_ui import _create_mock_eis_experiment

SHA = "ab" * 32


def _setup(tmp_path: Path, n_spectra: int = 1, outlier: bool = False):
    db = ProjectDatabase.create_new(tmp_path / "exp.batdb")
    catalog = CatalogManager(db)
    _, spectra = _create_mock_eis_experiment(catalog, "EXP-X", "Cell X", n_spectra=n_spectra)
    catalog.con.execute("UPDATE datasets SET file_hash = ?, source_filename = 'run_PEIS_C01.mpr'", [SHA])
    if outlier:
        catalog.con.execute(
            "UPDATE eis_points SET z_re_Ohm = z_re_Ohm * 1.5 WHERE spectrum_id = ? AND point_index = 10",
            [spectra[0].spectrum_id],
        )
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-X")
    return db, catalog, view, spectra


def _split(text: str) -> tuple[list[str], list[str], list[list[str]]]:
    lines = text.strip().split("\n")
    comments = [ln for ln in lines if ln.startswith("#")]
    body = [ln for ln in lines if not ln.startswith("#")]
    return comments, body[:1], [ln.split(",") for ln in body[1:]]


def _spectrum_zip(data: bytes) -> tuple[dict[str, str], dict[str, str]]:
    """(csv files, meta files) of a spectrum export zip."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        texts = {n: zf.read(n).decode("utf-8") for n in zf.namelist()}
    return (
        {n: t for n, t in texts.items() if n.endswith("_spectrum.csv")},
        {n: t for n, t in texts.items() if n.endswith("_spectrum_meta.txt")},
    )


def test_buttons_disabled_until_computed_then_enabled_with_names(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path)
    card = view._drt_card
    try:
        assert card.exports.drt_btn.disabled and card.exports.spec_btn.disabled
        card.compute()
        assert not card.exports.drt_btn.disabled and not card.exports.spec_btn.disabled
        assert card.exports.drt_btn.label == "Export DRT CSV"
        assert card.exports.spec_btn.label == "Export spectrum CSV (DRTtools)"
        assert card.exports.drt_btn.filename.endswith("_drt.csv") and card.exports.spec_btn.filename.endswith(
            "_spectrum.zip"
        )
    finally:
        db.close()


def test_drt_csv_header_and_columns(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path)
    card = view._drt_card
    try:
        card.compute()
        text = card.exports.drt_btn.callback().read().decode("utf-8")
        comments, header, rows = _split(text)
        joined = "\n".join(comments)
        for needle in (
            "tau = 1/(2*pi*f_c)", "source_file: run_PEIS_C01.mpr", f"source_sha256: {SHA}", "lambda:", "lambda_criterion:",
            "series_c0:", "R_inf_Ohm:", "L0_H:", "excluded_points: 0", "kk_exclusion_threshold_pct: none", "kk_settings:",
            "engine: native", "sensitivity", "peak P1:", "rbf_epsilon:", "frequency_range_Hz:",
            "lambda_search_criterion: GCV + 10 % tolerance", "lambda_criterion_constants: none",
            "robust_peak_rule:", ", robust = ",
        ):  # fmt: skip
            assert needle in joined, needle
        assert header == ["tau_s,f_c_Hz,gamma_Ohm,gamma_lambda_div10_Ohm,gamma_lambda_x10_Ohm"]
        assert len(rows) == 400 and all(len(r) == 5 for r in rows)
        tau = np.array([float(r[0]) for r in rows])
        fc = np.array([float(r[1]) for r in rows])
        np.testing.assert_allclose(fc, 1.0 / (2 * math.pi * tau), rtol=1e-8)
        assert all(r[3] != "" and r[4] != "" for r in rows)
        assert np.all(np.array([float(r[2]) for r in rows]) >= 0)
    finally:
        db.close()


def test_spectrum_csv_is_plain_with_sidecar_meta(tmp_path: Path) -> None:
    db, catalog, view, spectra = _setup(tmp_path)
    card = view._drt_card
    try:
        card.compute()
        csvs, metas = _spectrum_zip(card.exports.spec_btn.callback().read())
        assert len(csvs) == 1 and len(metas) == 1
        (csv_name, text), (meta_name, meta) = next(iter(csvs.items())), next(iter(metas.items()))
        assert meta_name == csv_name[:-4] + "_meta.txt"
        lines = text.strip().split("\n")
        assert lines[0] == "freq_Hz,Z'_Ohm,Z''_Ohm"
        assert not any(ln.startswith("#") for ln in lines), "comment lines in the DRTtools csv"
        rows = [ln.split(",") for ln in lines[1:]]
        assert all(len(r) == 3 for r in rows)
        stored = catalog.get_eis_points(spectra[0].spectrum_id)
        assert len(rows) == len(stored)
        im = np.array([float(r[2]) for r in rows])
        assert np.all(im <= 0)  # capacitive spectrum: Z'' = -(-Z'') <= 0
        np.testing.assert_allclose(im, stored["z_im_Ohm"].to_numpy(dtype=np.float64), rtol=1e-9)
        np.testing.assert_allclose(
            [float(r[1]) for r in rows], stored["z_re_Ohm"].to_numpy(dtype=np.float64), rtol=1e-9
        )
        assert "negative for capacitive" in meta and f"source_sha256: {SHA}" in meta
        assert "source_file: run_PEIS_C01.mpr" in meta and "excluded_points: 0" in meta
    finally:
        db.close()


def test_exported_spectrum_is_the_drt_input_after_kk_exclusion(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path, outlier=True)
    card = view._drt_card
    try:
        view._kk_panel.threshold_btn.value = "5 %"
        view._kk_panel.mode_btn.value = "Any point"  # the outlier (point 10) is interior
        view._kk_panel.exclude_chk.value = True
        card.compute()
        entry = next(iter(card.entries.values()))
        assert entry.excluded_count >= 1
        csvs, metas = _spectrum_zip(card.exports.spec_btn.callback().read())
        assert len(next(iter(csvs.values())).strip().split("\n")) - 1 == 51 - entry.excluded_count
        meta = next(iter(metas.values()))
        assert f"excluded_points: {entry.excluded_count}" in meta
        assert "kk_exclusion_threshold_pct: 5" in meta and "removed every flagged point" in meta
        drt_comments, _, _ = _split(card.exports.drt_btn.callback().read().decode("utf-8"))
        assert any(f"excluded_points: {entry.excluded_count}" in c for c in drt_comments)
        assert any("kk_exclusion_threshold_pct: 5" in c for c in drt_comments)
    finally:
        db.close()


def test_several_spectra_give_a_zip_of_self_describing_csvs(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path, n_spectra=2)
    card = view._drt_card
    try:
        card.compute()
        assert card.exports.drt_btn.filename.endswith("_drt.zip")
        data = card.exports.drt_btn.callback().read()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            assert len(names) == 2 and len(set(names)) == 2 and all(n.endswith("_drt.csv") for n in names)
            for n in names:
                assert "# Kabal DRT export" in zf.read(n).decode("utf-8")
    finally:
        db.close()


def test_callback_without_results_raises(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path)
    try:
        with pytest.raises(ValueError, match="compute the DRT first"):
            view._drt_card.exports.drt_btn.callback()
    finally:
        db.close()


def test_compare_card_exports(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "cmp_exp.batdb")
    catalog = CatalogManager(db)
    _create_mock_eis_experiment(catalog, "EXP-1", "Cell 1", n_spectra=1)
    _create_mock_eis_experiment(catalog, "EXP-2", "Cell 2", n_spectra=1)
    view = CompareView(catalog=catalog)
    try:
        view.set_selected_experiments(["EXP-1", "EXP-2"])
        card = view._drt_cmp
        assert card.exports.drt_btn.disabled
        card.compute()
        assert not card.exports.drt_btn.disabled and card.exports.drt_btn.filename == "kabal_compare_drt.zip"
        with zipfile.ZipFile(io.BytesIO(card.exports.drt_btn.callback().read())) as zf:
            assert len(zf.namelist()) == 2
        csvs, metas = _spectrum_zip(card.exports.spec_btn.callback().read())
        assert len(csvs) == 2 and len(metas) == 2
    finally:
        db.close()


def test_mgcv_is_labelled_assumed_default_in_ui_and_csv(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path)
    card = view._drt_card
    try:
        assert not card.criterion_tip.visible
        card.lambda_sel.value = "mGCV"
        assert card.criterion_tip.visible and "assumed defaults" in card.criterion_tip.value
        assert "phi = 2" in card.criterion_tip.value and "rho = 0.3" in card.criterion_tip.value
        card.compute()
        comments, _, _ = _split(card.exports.drt_btn.callback().read().decode("utf-8"))
        assert any("lambda_criterion_constants: mGCV phi = 2 (assumed default" in c for c in comments)
        card.lambda_sel.value = "rGCV"
        card.compute()
        comments, _, _ = _split(card.exports.drt_btn.callback().read().decode("utf-8"))
        assert any("rGCV rho = 0.3 (assumed default" in c for c in comments)
        card.lambda_sel.value = "GCV"
        assert not card.criterion_tip.visible
    finally:
        db.close()
