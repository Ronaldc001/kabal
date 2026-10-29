"""Reference electrodes: known offsets against Li+/Li, the potential scale shift, and batch / experiment inheritance."""

from __future__ import annotations

import pytest

from kabal.core import reference_electrode as re_


def test_li_in_is_plus_0p62_volts_against_lithium_and_names_are_recognised() -> None:
    assert re_.offset_vs_li("Li-In") == pytest.approx(0.62)
    assert re_.to_li(-0.4, "Li-In") == pytest.approx(0.22)
    assert re_.offset_vs_li("Li+/Li") == 0.0
    for spelling in ("li-in", "Li–In", "LiIn", " Li / In ", "In-Li"):
        assert re_.canonical(spelling) == "Li-In", spelling
    assert re_.canonical("Li/Li+") == "Li+/Li"
    assert re_.canonical("Ag/AgCl") == "Ag/AgCl" and re_.offset_vs_li("Ag/AgCl") is None  # unknown: no conversion
    assert re_.canonical(None) == "" and re_.offset_vs_li("") is None


def test_the_scale_shift_keeps_or_converts_and_always_names_the_scale() -> None:
    keep = re_.shift_for("Li-In", re_.SCALE_REFERENCE)
    assert (keep.offset_V, keep.label, keep.converted) == (0.0, "Li-In", False)
    conv = re_.shift_for("Li-In", re_.SCALE_LI)
    assert (conv.offset_V, conv.label, conv.converted) == (pytest.approx(0.62), "Li+/Li", True)
    already = re_.shift_for("Li+/Li", re_.SCALE_LI)
    assert already.offset_V == 0.0 and already.label == "Li+/Li" and not already.converted
    unknown = re_.shift_for("Ag/AgCl", re_.SCALE_LI)
    assert unknown.offset_V == 0.0 and unknown.label == "Ag/AgCl" and "not known" in unknown.warning
    assert "no reference electrode" in re_.shift_for("", re_.SCALE_LI).warning
    with pytest.raises(ValueError, match="Unknown potential scale"):
        re_.shift_for("Li-In", "bogus")


def test_axis_titles_name_the_scale() -> None:
    assert re_.axis_title("Potential (V)", "Li-In") == "Potential (V vs Li-In)"
    assert re_.axis_title("Voltage (V)", "Li+/Li") == "Voltage (V vs Li+/Li)"
    assert re_.axis_title("Potential (V)", "") == "Potential (V)"
    assert re_.axis_title("E", "Li-In") == "E (V vs Li-In)"
    assert re_.common_label(["Li-In", "", "Li-In"]) == "Li-In"
    assert re_.common_label(["Li-In", "Li+/Li"]) == "mixed references" and re_.common_label([]) == ""


def _catalog(tmp_path):
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase

    db = ProjectDatabase.create_new(tmp_path / "re.batdb")
    return db, CatalogManager(db)


def test_an_experiment_inherits_the_reference_of_its_batch_unless_it_states_its_own(tmp_path) -> None:
    db, cat = _catalog(tmp_path)
    cat.create_experiment(experiment_id="EXP-0001", name="a", batch="V2S3")
    cat.create_experiment(experiment_id="EXP-0002", name="b", batch="V2S3", reference_electrode="Li+/Li")
    cat.create_experiment(experiment_id="EXP-0003", name="c", batch="Other")
    assert cat.effective_reference_electrode("EXP-0001") == ("", "none")
    cat.set_batch_reference_electrode("V2S3", "Li-In")
    assert cat.batch_reference_electrode("V2S3") == "Li-In"
    assert cat.effective_reference_electrode("EXP-0001") == ("Li-In", "batch")
    assert cat.effective_reference_electrode("EXP-0002") == ("Li+/Li", "experiment")  # its own field wins
    assert cat.effective_reference_electrode("EXP-0003") == ("", "none")  # another batch is not touched
    assert cat.effective_reference_electrode(None) == ("", "none")
    cat.set_batch_reference_electrode("V2S3", "")
    assert cat.effective_reference_electrode("EXP-0001") == ("", "none")
    db.close()


def test_a_scan_potential_carries_the_reference_it_is_against(tmp_path) -> None:
    import numpy as np

    from kabal.core.xrd.model import ParsedScan, Wavelength
    from kabal.storage.xrd_service import XrdService

    db, cat = _catalog(tmp_path)
    svc = XrdService(cat)
    cat.create_experiment(experiment_id="EXP-0001", name="a", batch="V2S3")
    x = np.arange(20.0, 40.0, 0.05)
    parsed = ParsedScan(
        name="s", two_theta=x, intensity=np.ones_like(x), wavelength=Wavelength.from_radiation("Cu", "file"),
        format="ascii", source_filename="s.xy", file_hash="reh",
    )  # fmt: skip
    scan = svc.store.add_scan(parsed, potential_V=-0.4, experiment_id="EXP-0001")
    assert svc.potential(svc.store.require_scan(scan.scan_id)).reference == ""
    cat.set_batch_reference_electrode("V2S3", "Li-In")
    pot = svc.potential(svc.store.require_scan(scan.scan_id))
    assert pot.value_V == pytest.approx(-0.4) and pot.reference == "Li-In"
    svc.store.update_scan(scan.scan_id, reference_electrode="Li+/Li")  # a scan that states its own
    assert svc.potential(svc.store.require_scan(scan.scan_id)).reference == "Li+/Li"
    db.close()


def test_the_metadata_editor_shows_the_inherited_reference_and_can_set_it_for_the_whole_batch(tmp_path) -> None:
    from kabal.ui.metadata_editor import MetadataEditor

    db, cat = _catalog(tmp_path)
    editor = MetadataEditor(catalog=cat)
    cat.create_experiment(experiment_id="EXP-0001", name="a", batch="V2S3")
    cat.create_experiment(experiment_id="EXP-0002", name="b", batch="V2S3")
    editor.set_selection("EXP-0001", "experiment")

    def widgets(css: str) -> list:
        return [w for w in editor._panel.select() if css in (getattr(w, "css_classes", None) or [])]

    ref_input = widgets("kabal-ref-electrode-input")[0]
    batch_btn = widgets("kabal-ref-electrode-batch")[0]
    assert ref_input.value == "" and batch_btn.visible and "V2S3" in batch_btn.name
    ref_input.value = "Li-In"  # the experiment's own value
    assert cat.get_experiment("EXP-0001")["reference_electrode"] == "Li-In"
    assert "+0.62 V vs Li+/Li" in widgets("kabal-ref-electrode-hint")[0].object
    batch_btn.clicks += 1  # make it the default of the batch
    assert cat.batch_reference_electrode("V2S3") == "Li-In"
    other = cat.get_experiment("EXP-0002")
    assert other["reference_electrode"] in ("", None) and other["effective_reference_electrode"] == "Li-In"
    assert other["reference_electrode_inherited"] is True
    editor.set_selection("EXP-0002", "experiment")
    ref_input = widgets("kabal-ref-electrode-input")[0]
    assert ref_input.value == "" and "Li-In" in ref_input.placeholder  # inherited, shown as the placeholder
    assert "inherited from batch" in widgets("kabal-ref-electrode-hint")[0].object
    db.close()


def test_a_project_made_before_the_batch_default_still_opens_and_can_get_one(tmp_path) -> None:
    db, cat = _catalog(tmp_path)
    cat.create_experiment(experiment_id="EXP-0001", name="a", batch="V2S3")
    cat.con.execute("ALTER TABLE batches DROP COLUMN reference_electrode")  # the table of an older project
    assert cat.get_experiment("EXP-0001")["effective_reference_electrode"] == ""  # reading does not fail
    cat.set_batch_reference_electrode("V2S3", "Li-In")  # the column is added when the first default is set
    assert cat.effective_reference_electrode("EXP-0001") == ("Li-In", "batch")
    db.close()
