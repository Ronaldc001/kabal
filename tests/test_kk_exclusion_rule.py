"""2026-12-02: the explicit, editable "Exclude KK-flagged points" rule (threshold, "Only from the ends" | "Any point")."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core import plotspec as ps
from kabal.core.analysis.lin_kk import exclusion_mask
from kabal.core.model import DatasetMetadata, EISSpectrum
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.eis_analysis import EISAnalysisService, KKOptions
from kabal.ui.eis_render import kk_options_of
from kabal.ui.kk_panel import exclusion_counts_html, format_threshold

F = np.logspace(5, -1, 41)  # descending, like the instrument files


# ------------------------------------------------------------------------------------------------------------ core rule


def test_ends_only_takes_the_runs_at_both_ends_and_never_an_interior_point() -> None:
    f = np.logspace(5, -1, 10)  # index 0 = highest frequency
    flags = np.array([1, 1, 0, 1, 0, 0, 1, 0, 1, 1], dtype=bool)
    ends = exclusion_mask(flags, f, "ends")
    assert ends.tolist() == [True, True, False, False, False, False, False, False, True, True]
    assert exclusion_mask(flags, f, "any").tolist() == flags.tolist()


def test_ends_only_follows_the_frequency_order_not_the_file_order() -> None:
    rng = np.random.default_rng(3)
    f_sorted = np.logspace(-1, 5, 12)  # ascending
    flags_sorted = np.array([1, 1, 1, 0, 1, 0, 1, 0, 0, 1, 0, 1], dtype=bool)
    perm = rng.permutation(12)
    mask = exclusion_mask(flags_sorted[perm], f_sorted[perm], "ends")
    back = np.empty(12, dtype=bool)
    back[perm] = mask
    assert back.tolist() == [True, True, True] + [False] * 8 + [True]


@pytest.mark.parametrize("seed", range(20))
def test_ends_only_never_removes_an_interior_point_random(seed: int) -> None:
    rng = np.random.default_rng(seed)
    n = int(rng.integers(3, 40))
    f = rng.permutation(np.logspace(-2, 6, n))
    flags = rng.random(n) < 0.4
    mask = exclusion_mask(flags, f, "ends")
    order = np.argsort(f)
    m_sorted, fl_sorted = mask[order], flags[order]
    assert not (mask & ~flags).any()  # only flagged points
    for k in np.flatnonzero(m_sorted):  # every excluded point is joined to an end by excluded points only
        assert m_sorted[:k].all() or m_sorted[k + 1 :].all()
    for k in range(n):  # an interior flagged point (unflagged on each side) is kept
        if fl_sorted[k] and (~fl_sorted[:k]).any() and (~fl_sorted[k + 1 :]).any():
            assert not m_sorted[k]


def test_all_flagged_and_unknown_mode() -> None:
    assert exclusion_mask(np.ones(5, bool), np.arange(1.0, 6.0), "ends").all()
    assert not exclusion_mask(np.zeros(0, bool), np.zeros(0), "ends").any()
    with pytest.raises(ValueError):
        exclusion_mask(np.ones(3, bool), np.arange(3.0), "middle")
    with pytest.raises(ValueError):
        KKOptions(exclude_mode="middle")


# ------------------------------------------------------------------------------------------------------------ service


def _points(bad: dict[int, float]) -> pd.DataFrame:
    w = 2 * np.pi * F
    z = 10.0 + 40.0 / (1 + 1j * w * 0.002)
    z_re = z.real.copy()
    for i, factor in bad.items():
        z_re[i] *= factor
    return pd.DataFrame(
        {
            "point_index": range(len(F)), "freq_Hz": F, "z_re_Ohm": z_re, "minus_z_im_Ohm": -z.imag,
            "z_we_ce_re": z_re, "minus_z_we_ce_im": -z.imag,
        }
    )  # fmt: skip


@pytest.fixture()
def service(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "rule.batdb")
    catalog = CatalogManager(db)
    catalog.create_dataset(DatasetMetadata(dataset_id="ds", name="PEIS", technique="peis", instrument="biologic"))
    # ds_0: the two highest frequencies and one interior point (20) broken; ds_1: clean
    for i, bad in enumerate([{0: 1.4, 1: 1.25, 20: 1.4}, {}]):
        spec = EISSpectrum(
            spectrum_id=f"ds_{i}", dataset_id="ds", spectrum_index=i, cycle=1, time_s=float(i),
            e_dc_V=3.0, i_dc_A=0.0, point_count=len(F), freq_min_Hz=float(F.min()), freq_max_Hz=float(F.max()),
        )  # fmt: skip
        catalog.save_eis_spectrum(spec, _points(bad))
    yield EISAnalysisService(catalog)
    db.close()


def test_threshold_changes_the_count(service: EISAnalysisService) -> None:
    kk = service.kk("ds_0", KKOptions(c0_mode="off"))
    worst = float(np.max(np.maximum(np.abs(kk.res_re_pct), np.abs(kk.res_im_pct))))
    counts = []
    for thr in (0.5, 2.0, worst * 0.99, worst * 1.01):
        opts = KKOptions(c0_mode="off", threshold_pct=thr, exclude_flagged=True, exclude_mode="any")
        n = int(service.excluded("ds_0", opts).sum())
        # the criterion is the larger of |Re| and |Im|
        larger = np.maximum(np.abs(kk.res_re_pct), np.abs(kk.res_im_pct))
        assert n == int((larger > thr).sum())
        counts.append(n)
    assert counts == sorted(counts, reverse=True) and counts[0] > counts[-1] and counts[-2] >= 1 and counts[-1] == 0
    assert service.drt_input("ds_0", KKOptions(c0_mode="off", threshold_pct=0.5, exclude_flagged=True, exclude_mode="any")).excluded_count == counts[0]


def test_ends_mode_keeps_the_interior_outlier_and_counts_per_spectrum(service: EISAnalysisService) -> None:
    thr = 5.0
    flags = service.flagged("ds_0", KKOptions(c0_mode="off", threshold_pct=thr))
    assert flags[0] and flags[20]  # the broken points are flagged
    ends = service.excluded("ds_0", KKOptions(c0_mode="off", threshold_pct=thr, exclude_flagged=True))
    anyp = service.excluded("ds_0", KKOptions(c0_mode="off", threshold_pct=thr, exclude_flagged=True, exclude_mode="any"))
    assert ends[0] and not ends[20] and anyp[20] and ends.sum() < anyp.sum()
    assert not service.excluded("ds_0", KKOptions(c0_mode="off", threshold_pct=thr)).any()  # exclusion off
    rows = []
    for sid in ("ds_0", "ds_1"):
        m = service.excluded(sid, KKOptions(c0_mode="off", threshold_pct=thr, exclude_flagged=True))
        rows.append({"label": sid, "n_excluded": int(m.sum()), "n_total": len(m)})
    assert rows[1]["n_excluded"] == 0 and rows[0]["n_excluded"] == int(ends.sum())
    text = exclusion_counts_html(rows)
    assert f"ds_0: excluded {int(ends.sum())} of 41" in text and "ds_1: excluded 0 of 41" in text
    assert exclusion_counts_html(rows[:1]) == f"Excluded {int(ends.sum())} of 41 points"


# ------------------------------------------------------------------------------------------------------------ PlotSpec


@pytest.mark.parametrize("mode", ["ends", "any"])
def test_plotspec_round_trip_of_the_rule(mode: str) -> None:
    opts = KKOptions(threshold_pct=2.5, exclude_flagged=True, exclude_mode=mode, c0_mode="on")
    analysis = ps.default_analysis("nyquist")
    analysis["kk"] |= {"threshold_pct": opts.threshold_pct, "exclude_flagged": True, "exclude_mode": mode, "c0_mode": "on"}
    spec = ps.PlotSpec(kind="nyquist", experiments=(ps.ExperimentRef("E1", "E1"),), analysis=analysis)
    parsed = ps.parse(ps.to_json(spec))
    assert parsed.ok, parsed
    assert parsed.spec.analysis["kk"]["exclude_mode"] == mode
    assert kk_options_of(parsed.spec) == opts


def test_plotspec_without_the_mode_reads_as_ends() -> None:
    analysis = ps.default_analysis("nyquist")
    del analysis["kk"]["exclude_mode"]  # a spec saved before 2026-12-02
    spec = ps.PlotSpec(kind="nyquist", experiments=(ps.ExperimentRef("E1", "E1"),), analysis=analysis)
    assert kk_options_of(spec).exclude_mode == "ends"


def test_threshold_field_format() -> None:
    assert (format_threshold(1.0), format_threshold(0.5), format_threshold(2.25)) == ("1.0", "0.5", "2.25")


# ------------------------------------------------------------------------------------------------------------ UI


def test_experiment_threshold_field_presets_and_outdated_drt(tmp_path: Path) -> None:
    from tests.test_kk_ui import _setup as kk_setup

    db, catalog, view, _ = kk_setup(tmp_path)
    try:
        panel = view._kk_panel
        assert panel.custom_input.value == "1.0" and panel.threshold_btn.value == "1 %"
        panel.custom_input.value = "2"  # a preset value typed in the field: the preset button follows
        assert panel.opts.threshold_pct == 2.0 and panel.threshold_btn.value == "2 %"
        panel.custom_input.value = "2.5"
        assert panel.opts.threshold_pct == 2.5 and panel.threshold_btn.value == "Custom"
        assert catalog.get_kk_threshold_pct() == 2.5
        panel.threshold_btn.value = "5 %"  # a preset fills the field in
        assert panel.custom_input.value == "5.0" and panel.opts.threshold_pct == 5.0
        assert not panel.mode_row.visible and not panel.count_pane.visible
        card = view._drt_card
        card.compute()
        assert card.entries
        panel.exclude_chk.value = True
        assert panel.mode_row.visible and panel.count_pane.visible
        # "Only from the ends" keeps the interior outlier: same DRT input, the cached result is still valid
        assert "cached" in card.status.object and "outdated" not in card.status.object
        panel.mode_btn.value = "Any point"
        assert "outdated" in card.status.object  # the DRT input changed: marked, never recomputed silently
        panel.custom_input.value = "4"
        assert "outdated" in card.status.object and panel.opts.threshold_pct == 4.0
    finally:
        db.close()


def test_compare_lists_the_excluded_counts_per_spectrum(tmp_path: Path) -> None:
    from tests.test_compare_drt import _setup as cmp_setup

    db, catalog, view = cmp_setup(tmp_path)
    try:
        card = view._drt_cmp
        card.refresh()
        assert len(card.selection) == 3 and not card.count_pane.visible
        card.threshold_input.value = "0.0001"  # every point flagged
        assert catalog.get_kk_threshold_pct() == pytest.approx(0.0001)
        card.exclude_chk.value = True
        assert card.mode_row.visible and card.count_pane.visible
        text = card.count_pane.object
        for sel in card.selection:
            n = len(card.service().arrays(sel["spectrum_id"])[0])
            assert f"{sel['label']}: excluded {n} of {n}" in text  # all flagged: the end runs cover every point
        card.threshold_input.value = "abc"
        assert card.kk_error.visible and card.kk_options().threshold_pct == pytest.approx(0.0001)
        view._one_plot_selector.value = "Nyquist"
        fig = view._one_plot_pane.object
        sym = fig.data[0].marker.symbol
        assert sym is not None and not isinstance(sym, str) and set(sym) == {"circle-open"}  # excluded = hollow
    finally:
        db.close()
