"""Phase 14a golden tests on the user's PHI files (``tests/data/xps/``, git-ignored; skipped when absent).

There is no MultiPak export to compare against (the user's decision of 2026-11-15), so the reader is validated by internal consistency
and physics (``docs/phase_14_xps_design.md`` section 1.6):

* file facts read from the headers: regions, points, energy ranges, pass energies, cycles, position ids, tables;
* byte accounting (the reader refuses any file whose blocks do not end exactly at the file size);
* doublet splittings measured on real peaks: S 2p ≈ 1.18 eV, Ti 2p 5.7–6.1 eV, V 2p 7.3–7.6 eV (where one species dominates);
* calibration: one shift per acquisition moves every region alike (C 1s reference and an internal S 2p reference agree);
* the depth profile: the C 1s signal falls over the sputter cycles while the S 2p / Cl 2p positions stay put.

The intensities are also pinned by a checksum snapshot in ``tests/_golden_local/xps_checksums.json`` (write it with
``KABAL_GOLDEN=write``; without it the test compares and skips when the snapshot is absent).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest
from scipy.optimize import least_squares
from scipy.signal import savgol_filter

from kabal.core.xps.calibration import Calibration, compute_shift, measure_peak
from kabal.core.xps.filename import tokens_for_file
from kabal.core.xps.formats_phi import parse_phi_file

DATA = Path(__file__).parent / "data" / "xps"
GOLDEN = Path(os.environ.get("KABAL_GOLDEN_DIR") or Path(__file__).parent / "_golden_local") / "xps_checksums.json"

pytestmark = pytest.mark.skipif(not DATA.is_dir() or not any(DATA.glob("*.spe")), reason="user XPS files not present")

N201 = (201, -0.1)
#: file -> (file type, cycles, position id, [(region, points, start eV, end eV, pass energy)])  -- read from the headers in this session
FACTS = {
    "Ronal_01_120_14_B25_035V_Dch_01.spe": ("SPECTRUM", 1, 14, [("Su1s", 1376, 1100, 0, 224), ("C1s", 201, 298, 278, 55)]),
    "Ronal_01_149_12_B25_prist_01.spe": ("SPECTRUM", 1, 12, [
        ("Su1s", 1376, 1100, 0, 224), ("Li1s", 201, 70, 50, 27), ("P2p", 201, 143, 123, 27), ("S2p", 201, 175, 155, 27),
        ("Cl2p", 201, 213, 193, 27), ("C1s", 201, 296, 276, 27), ("Ti2p", 201, 469, 449, 27), ("O1s", 201, 543, 523, 27)]),
    "Ronal_01_151_14_B25_035V_Dch_01.spe": ("SPECTRUM", 1, 14, [
        ("Su1s", 1376, 1100, 0, 224), ("Li1s", 201, 70, 50, 27), ("P2p", 201, 143, 123, 27), ("S2p", 201, 175, 155, 27),
        ("Cl2p", 201, 213, 193, 27), ("C1s", 201, 296, 276, 27), ("Ti2p", 201, 469, 449, 27), ("O1s", 201, 543, 523, 27)]),
    "Ronal_01_155_3_B21_prist_01.spe": ("SPECTRUM", 1, 3, [
        ("Su1s", 1376, 1100, 0, 224), ("Li1s", 201, 70, 50, 27), ("P2p", 201, 143, 123, 27), ("S2p", 201, 175, 155, 27),
        ("Cl2p", 201, 213, 193, 27), ("C1s", 201, 296, 276, 27), ("O1s", 331, 540, 507, 27)]),
    "Ronal_01_162_16_B21_21V_Ch_01.spe": ("SPECTRUM", 1, 16, [
        ("Su1s", 1376, 1100, 0, 224), ("Li1s", 201, 70, 50, 27), ("P2p", 201, 143, 123, 27), ("S2p", 201, 175, 155, 27),
        ("Cl2p", 201, 213, 193, 27), ("C1s", 201, 296, 276, 27), ("O1s", 331, 540, 507, 27)]),
    "Ronal_01_172_19_B21_-013V_Dch_03.spe": ("SPECTRUM", 1, 19, [("Su1s", 1376, 1100, 0, 224), ("C1s", 201, 296, 276, 27)]),
    "Ronal_01_163_17_B21_05V_Dch_02_1.pro": ("DEPTHPRO", 4, 17, [
        ("Su1s", 1376, 1100, 0, 224), ("C1s", 201, 296, 276, 55), ("O1s", 331, 540, 507, 55), ("S2p", 201, 175, 155, 55),
        ("Cl2p", 201, 213, 193, 55), ("P2p", 201, 143, 123, 55)]),
    "Ronal_01_164_13_B25_05V_Dch_01_1.pro": ("DEPTHPRO", 3, 13, [
        ("Su1s", 1376, 1100, 0, 224), ("Ti2p", 201, 469, 449, 55), ("C1s", 201, 296, 276, 55), ("Ti2p", 201, 469, 449, 55),
        ("Cl2p", 201, 213, 193, 55), ("Ti2p", 201, 469, 449, 55)]),
}  # fmt: skip


def _read(name: str):
    path = DATA / name
    if not path.exists():
        pytest.skip(f"{name} not present")
    return parse_phi_file(path)


def _region(x, name: str, nth: int = 0):
    return [r for r in x.regions if r.name == name][nth]


# --------------------------------------------------------------------------------------------------- analysis helpers


def _shirley(be: np.ndarray, y: np.ndarray, n_avg: int = 3, iterations: int = 50) -> np.ndarray:
    """Iterative Shirley background on a decreasing binding-energy axis (be[0] = highest)."""
    hi, lo = y[:n_avg].mean(), y[-n_avg:].mean()
    b = np.full_like(y, lo)
    de = np.abs(np.diff(be))
    for _ in range(iterations):
        s = y - b
        # area from each point down to the low-binding-energy end
        seg = (s[1:] + s[:-1]) / 2 * de
        cum = np.concatenate([np.cumsum(seg[::-1])[::-1], [0.0]])
        new = lo + (hi - lo) * cum / (cum[0] if cum[0] else 1.0)
        if np.max(np.abs(new - b)) < 1e-6 * max(abs(hi - lo), 1e-12):
            return new
        b = new
    return b


def _gl(x: np.ndarray, c: float, f: float, m: float = 0.3) -> np.ndarray:
    return np.exp(-4 * np.log(2) * (1 - m) * (x - c) ** 2 / f**2) / (1 + 4 * m * (x - c) ** 2 / f**2)


def _doublet_splitting(be: np.ndarray, y: np.ndarray, delta0: float, shared_fwhm: bool) -> float:
    """Splitting of a two-peak GL(30) fit (j=3/2 at low BE, area 2:1, splitting free) on a Shirley-subtracted region."""
    s = y - _shirley(be, y)
    c0 = be[int(np.argmax(savgol_filter(y, 7, 2)))]

    def model(p: np.ndarray) -> np.ndarray:
        c, d, h, f1 = p[:4]
        f2 = f1 if shared_fwhm else p[4]
        return h * _gl(be, c, f1) + h * 0.5 * (f1 / f2) * _gl(be, c + d, f2)

    p0 = [c0, delta0, s.max(), 1.2] + ([] if shared_fwhm else [1.6])
    lb = [c0 - 2, delta0 * 0.5, 0, 0.3] + ([] if shared_fwhm else [0.3])
    ub = [c0 + 2, delta0 * 1.6, s.max() * 3, 4.0] + ([] if shared_fwhm else [5.0])
    return float(least_squares(lambda p: model(p) - s, p0, bounds=(lb, ub)).x[1])


def _maxima_distance(be: np.ndarray, y: np.ndarray, low: tuple[float, float], high: tuple[float, float]) -> float:
    ys = savgol_filter(y, 11, 3)
    pos = []
    for a, b in (low, high):
        m = (be >= a) & (be < b)
        pos.append(be[m][int(np.argmax(ys[m]))])
    return float(pos[1] - pos[0])


# ------------------------------------------------------------------------------------------------------------ file facts


@pytest.mark.parametrize("name", sorted(FACTS))
def test_file_facts_and_byte_accounting(name: str) -> None:
    x = _read(name)  # parse_phi_file refuses any file whose blocks do not end exactly at the file size
    file_type, cycles, pos_id, regions = FACTS[name]
    assert (x.file_type, x.n_cycles, x.position_id) == (file_type, cycles, pos_id)
    assert x.photon_energy_eV == pytest.approx(1486.6)
    assert [(r.name, r.n_points, r.start_eV, r.end_eV, r.pass_energy_eV) for r in x.regions] == [
        (n, p, float(s), float(e), float(pe)) for n, p, s, e, pe in regions
    ]
    for r in x.regions:
        assert r.intensity.shape == (cycles, r.n_points)
        assert np.all(r.intensity >= 0)  # counts per second (the survey of profile 163 has points at 0 c/s)
        assert r.binding_energy[-1] == pytest.approx(r.end_eV)
    if file_type == "DEPTHPRO":
        assert set(x.tables) == {"s", "c/s * eV"} and x.tables["s"].shape == (len(regions), cycles)
    else:
        assert x.tables == {}


def test_intensity_checksums_snapshot() -> None:
    sums = {}
    for name in sorted(FACTS):
        x = _read(name)
        sums[name] = {
            f"{r.index}:{r.name}": hashlib.sha256(r.intensity.astype("<f4").tobytes()).hexdigest()[:16] for r in x.regions
        }
    if os.environ.get("KABAL_GOLDEN") == "write":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(sums, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    if not GOLDEN.exists():
        pytest.skip("golden snapshot xps_checksums.json not written (KABAL_GOLDEN=write)")
    assert sums == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_file_name_tokens_of_the_users_files() -> None:
    expect = {
        "Ronal_01_120_14_B25_035V_Dch_01.spe": ("B25", 0.35, "discharged"),
        "Ronal_01_149_12_B25_prist_01.spe": ("B25", None, "pristine"),
        "Ronal_01_162_16_B21_21V_Ch_01.spe": ("B21", 2.1, "charged"),
        "Ronal_01_172_19_B21_-013V_Dch_03.spe": ("B21", -0.13, "discharged"),
        "Ronal_01_163_17_B21_05V_Dch_02_1.pro": ("B21", 0.5, "discharged"),
    }
    for name, (batch, pot, state) in expect.items():
        x = _read(name)
        t = tokens_for_file(name, x.position_name)
        assert t.batch == batch and t.state == state
        assert (t.potential_V is None) if pot is None else t.potential_V == pytest.approx(pot)


# --------------------------------------------------------------------------------------------------------------- physics


def test_s2p_splitting_where_one_species_dominates() -> None:
    s = _region(_read("Ronal_01_155_3_B21_prist_01.spe"), "S2p")
    assert 1.15 <= _doublet_splitting(s.binding_energy, s.intensity[0], 1.2, shared_fwhm=True) <= 1.21
    p = _region(_read("Ronal_01_163_17_B21_05V_Dch_02_1.pro"), "S2p")
    for cycle in (0, 1, 2):
        assert 1.15 <= _doublet_splitting(p.binding_energy, p.intensity[cycle], 1.2, shared_fwhm=True) <= 1.21


def test_ti2p_splitting() -> None:
    t = _region(_read("Ronal_01_149_12_B25_prist_01.spe"), "Ti2p")
    assert 5.7 <= _doublet_splitting(t.binding_energy, t.intensity[0], 5.9, shared_fwhm=False) <= 6.1
    assert 5.7 <= _maxima_distance(t.binding_energy, t.intensity[0], (450, 458.5), (458.5, 466)) <= 6.1


def test_v2p_splitting_in_the_joint_v2p_o1s_region() -> None:
    # 0.1 eV grid: the distance between maxima is good to about one step, hence the user's 7.3-7.6 eV range +- 0.15 eV
    for name in ("Ronal_01_155_3_B21_prist_01.spe", "Ronal_01_162_16_B21_21V_Ch_01.spe"):
        o = _region(_read(name), "O1s")
        assert o.start_eV == 540 and o.end_eV == 507
        assert 7.15 <= _maxima_distance(o.binding_energy, o.intensity[0], (507, 518), (518, 525.5)) <= 7.75


def test_c1s_and_internal_reference_agree() -> None:
    """Calibrate with C 1s; put the S 2p maximum found on that scale as an internal reference: C 1s must land at 284.8 eV again."""
    for name in ("Ronal_01_149_12_B25_prist_01.spe", "Ronal_01_155_3_B21_prist_01.spe", "Ronal_01_162_16_B21_21V_Ch_01.spe"):
        x = _read(name)
        regs = [(r.index, r.name, r.atomic_number) for r in x.regions]
        data = {r.index: (r.binding_energy, r.intensity[0]) for r in x.regions}
        c1s = compute_shift(Calibration("c1s"), regs, data)
        assert c1s.ok
        s2p = _region(x, "S2p")
        s_cal = measure_peak(s2p.binding_energy, s2p.intensity[0]) + c1s.shift_eV
        internal = compute_shift(Calibration("internal", reference_eV=s_cal, region_index=s2p.index), regs, data)
        assert internal.shift_eV == pytest.approx(c1s.shift_eV, abs=1e-9)
        c = _region(x, "C1s")
        assert measure_peak(c.binding_energy + internal.shift_eV, c.intensity[0]) == pytest.approx(284.8, abs=1e-6)


def test_depth_profile_trend() -> None:
    x = _read("Ronal_01_163_17_B21_05V_Dch_02_1.pro")
    names = [r.name for r in x.regions]
    c = _region(x, "C1s")
    areas = x.tables["c/s * eV"][names.index("C1s")]
    assert np.all(np.diff(areas) < 0), "MultiPak's C 1s area must fall over the sputter cycles"
    be = c.binding_energy
    own = [np.trapezoid(y - np.linspace(y[0], y[-1], y.size), -be) for y in c.intensity]
    assert own[-1] < own[0]
    assert np.all(x.tables["s"] == x.tables["s"][0])  # every region has the same cycle times
    assert list(x.tables["s"][0]) == [90.0, 180.0, 270.0, 360.0]
    # S 2p and Cl 2p stay put on the uncorrected axis; C 1s moves after cycle 0
    for name in ("S2p", "Cl2p"):
        r = _region(x, name)
        pos = [measure_peak(r.binding_energy, y) for y in r.intensity]
        assert max(pos) - min(pos) < 0.35
    c_pos = [measure_peak(be, y) for y in c.intensity]
    assert c_pos[0] - max(c_pos[1:]) > 0.8


def test_no_sputter_profile_times_increase() -> None:
    x = _read("Ronal_01_164_13_B25_05V_Dch_01_1.pro")
    assert x.sputter_mode == "NoSputter"
    t = x.tables["s"]  # (regions, cycles): acquisition order is region by region inside a cycle, then the next cycle
    order = t.T.ravel()
    assert np.all(np.diff(order) > 0)


def test_profiles_ion_source_kind_and_unverified_times() -> None:
    from kabal.core.xps.profile import cycle_tick_labels, cycle_times, profile_note, sample_kind, sputter_info

    a = _read("Ronal_01_163_17_B21_05V_Dch_02_1.pro")
    info = sputter_info(a.header)
    assert info.source_text == "Ar+ '2kV2x2_1myA'" and profile_note(info) is not None  # monatomic Ar+ (user's answer 11)
    assert sample_kind(a.file_type, info.mode) == "sputtered"
    assert cycle_tick_labels(a.n_cycles, cycle_times(a.tables, info.mode))[0] == "0 · 90 s (unverified)"
    b = _read("Ronal_01_164_13_B25_05V_Dch_01_1.pro")
    info_b = sputter_info(b.header)
    assert info_b.source_text == "Ar+ 'PREVIOUS'" and info_b.mode == "NoSputter"
    assert sample_kind(b.file_type, info_b.mode) == "surface-only" and cycle_times(b.tables, info_b.mode) is None
    for name in FACTS:
        if name.endswith(".spe"):
            x = _read(name)
            assert sample_kind(x.file_type, x.sputter_mode) == "surface-only"


#: the sample entries the user's six spectra make (review of 2026-11-16): files with the same batch and position name are ONE sample.
#: 120 (Survey + C 1s, pass energy 55 eV) and 151 (eight regions, 27 eV) are both B25_035V_Dch_01.
EXPECTED_GROUPS = {
    "B25_035V_Dch_01": ["Ronal_01_120_14_B25_035V_Dch_01.spe", "Ronal_01_151_14_B25_035V_Dch_01.spe"],
    "B25_prist_01": ["Ronal_01_149_12_B25_prist_01.spe"],
    "B21_prist_01": ["Ronal_01_155_3_B21_prist_01.spe"],
    "B21_21V_Ch_01": ["Ronal_01_162_16_B21_21V_Ch_01.spe"],
    "B21_-013V_Dch_03": ["Ronal_01_172_19_B21_-013V_Dch_03.spe"],
}


def test_imported_files_are_grouped_by_sample_and_every_region_is_offered(tmp_path: Path) -> None:
    """User's review of 2026-11-16 (and the bug report of 2026-11-15): the files of one sample are one entry, the card lists the union
    of their regions (survey first, every copy of a line kept with its file and pass energy) and every narrow region can hold the
    calibration peak."""
    from kabal.core.xps.lines import region_labels
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xps import XpsStore
    from kabal.ui.xps_import_section import XpsImportSection
    from kabal.ui.xps_section import XpsSection, region_options

    db = ProjectDatabase.create_new(tmp_path / "real.batdb")
    try:
        cat = CatalogManager(db)
        imp = XpsImportSection(lambda: cat)
        imp.reset()
        spe = sorted(DATA.glob("*.spe"))
        for p in spe:
            imp.add(p)
        imp.card()
        ids, errors, notes = imp.ingest()
        assert errors == [] and len(ids) == len(spe)
        store = XpsStore(cat)
        entries = store.list_acquisitions()
        groups = {e.name: [m.source_filename for m in store.members(e.acq_id)] for e in entries}
        assert groups == EXPECTED_GROUPS
        assert any("joined" in n and "B25_035V_Dch_01" in n for n in notes)
        sec = XpsSection(get_catalog=lambda: cat)
        for e in entries:
            lines: list[str] = []
            for m in store.members(e.acq_id):
                x = _read(m.source_filename)
                lines += region_labels([r.name for r in x.regions], [r.atomic_number for r in x.regions])
            expected_lines = ["Survey"] + list(dict.fromkeys(lbl for lbl in lines if lbl != "Survey"))
            sec.set_acquisition(e.acq_id)  # the same card, switched from one entry to the next
            every = region_options(sec.regions)
            assert len(every) == len(lines), e.name  # every copy of every region
            assert list(sec.region_select.options) == expected_lines, e.name  # one chip per line, the survey first
            narrow = {k: v for k, v in every.items() if not k.startswith("Survey")}
            assert sec.ref_region.options == narrow, e.name  # every narrow region can hold the calibration peak, never the survey
            for label, key in every.items():  # every region (every copy) draws
                sec.select_region_label(label)
                traces = [d for d in sec.plot.object.data if d.name != "Peak labels"]  # the survey also carries its labels (17.13)
                assert sec.current_region == key and len(traces) == 1
        sec.set_acquisition(store.find_entry("B25", "B25_035V_Dch_01").acq_id)
        opts = list(region_options(sec.regions))
        assert "C 1s · file 120 · PE 55 eV" in opts and "C 1s · file 151 · PE 27 eV" in opts  # the copy keeps its file and pass energy
        assert "Cl 2p" in opts and "Ti 2p" in opts
        with_cl = [e.name for e in entries if any(r.line == "Cl 2p" for r in store.sample_regions(e.acq_id))]
        assert sorted(with_cl) == ["B21_21V_Ch_01", "B21_prist_01", "B25_035V_Dch_01", "B25_prist_01"]
    finally:
        db.close()


#: computed in this session (2026-11-16) with Shirley over each FULL narrow window (both ends typed at the window edges), after the
#: "not above the data" rule: these fit. On the others no Shirley step reaches the high-BE end, the only one hugs the data, or it lies
#: above the data beyond the noise (120 C 1s, 149 S 2p, 151 C 1s, 155 Li 1s / P 2p / O 1s, 162 P 2p / O 1s).
SHIRLEY_FITS_FULL_WINDOW = {
    ("149", "Li1s"), ("149", "P2p"), ("149", "C1s"), ("149", "Ti2p"), ("149", "O1s"), ("151", "P2p"), ("155", "C1s"), ("162", "C1s"),
    ("172", "C1s"),
}  # fmt: skip
#: the default (automatic) range of every narrow window, computed in this session: ends at the side minima of the main peak, the high
#: end beyond the doublet partner for 2p lines. (file, region) -> (lo, hi) in eV, as measured
AUTO_RANGES = {
    ("149", "Ti2p"): (450.0, 468.7), ("151", "Ti2p"): (449.1, 464.5), ("155", "S2p"): (155.0, 164.4), ("155", "O1s"): (507.0, 535.1),
    ("162", "O1s"): (508.5, 533.9),
}  # fmt: skip


def test_backgrounds_on_every_narrow_region_of_the_real_files() -> None:
    """Phase 14b on the user's spectra: over the FULL window Shirley fits 9 of 28 and says why not on the rest; on the default
    (automatic) range it fits all 28 and never lies above the data; Linear fits everything; the B21 O1s windows (507–540 eV, V 2p and
    O 1s together) take ONE joint background."""
    from kabal.core.xps.background import BackgroundSpec, above_data, compute_background, noise_sigma
    from kabal.core.xps.doublets import doublet_for
    from kabal.core.xps.lines import region_line

    full_fits, n_regions = set(), 0
    for name in sorted(p.name for p in DATA.glob("*.spe")):
        x = _read(name)
        number = name.split("_")[2]
        for r in x.regions:
            if r.is_survey:
                continue
            n_regions += 1
            be, y = np.asarray(r.binding_energy), np.asarray(r.intensity[0], dtype=float)
            line = region_line(r.name, r.atomic_number).label
            partner = doublet_for(line)
            full = compute_background(BackgroundSpec("shirley", lo_eV=float(be.min()), hi_eV=float(be.max())), be, y)
            if full.ok:
                full_fits.add((number, r.name))
            else:
                assert "narrow the range" in full.message and "Linear or Tougaard" in full.message, (name, r.name)
            res = compute_background(BackgroundSpec("shirley"), be, y, partner.search_offset_eV if partner else None)
            assert res.ok and res.lo_auto and res.hi_auto, (name, r.name, res.message)
            m = ~np.isnan(res.background)
            assert above_data(be[m], y[m], res.background[m], noise_sigma(y)) is None
            if (number, r.name) in AUTO_RANGES:
                assert (res.lo_eV, res.hi_eV) == pytest.approx(AUTO_RANGES[(number, r.name)], abs=0.01)
            assert compute_background(BackgroundSpec("linear"), be, y).ok
            if line == "O 1s" and "B21" in name and r.n_points == 331:
                assert len(res.segments) == 1  # one joint background over V 2p and O 1s
    assert n_regions == 28 and full_fits == SHIRLEY_FITS_FULL_WINDOW


#: Phase 14c on the user's S 2p and Ti 2p (default Shirley on the automatic range, "Detect peaks"), computed in this session (2026-11-16):
#: (file, region) -> (number of components, centre of the largest component as measured, eV)
DETECTED = {
    ("149", "S2p"): (3, 161.254), ("151", "S2p"): (2, 158.527), ("155", "S2p"): (3, 160.012), ("162", "S2p"): (3, 159.611),
    ("149", "Ti2p"): (2, 456.104), ("151", "Ti2p"): (1, 452.860),
}  # fmt: skip


def _subtracted(r):
    from kabal.core.xps.background import BackgroundSpec, compute_background
    from kabal.core.xps.doublets import doublet_for
    from kabal.core.xps.lines import region_line

    d = doublet_for(region_line(r.name, r.atomic_number).label)
    be, y = np.asarray(r.binding_energy), np.asarray(r.intensity[0], dtype=float)
    bg = compute_background(BackgroundSpec("shirley"), be, y, d.search_offset_eV)
    m = ~np.isnan(bg.background)
    return be[m], (y - bg.background)[m], d


def test_fits_of_the_real_s2p_and_ti2p() -> None:
    """14c on the user's spectra. The S 2p windows hold 2–3 sulfur species (doublets at the fixed 1.18 eV) with residuals near the noise
    (Abbe ≥ 0.5); one Ti 2p doublet on 149 gives back the splitting and the broader 2p1/2 measured independently in section 1.6
    (5.953 eV, FWHM 1.90 / 2.71 eV with another background); 151 Ti 2p is too weak (the fit runs to its FWHM bound and says so)."""
    from kabal.core.xps.fit import Component, FitModel, detect_and_fit, fit_region
    from kabal.core.xps.lines import region_line

    seen = set()
    for name in sorted(p.name for p in DATA.glob("*.spe")):
        number = name.split("_")[2]
        for r in _read(name).regions:
            if (number, r.name) not in DETECTED:
                continue
            seen.add((number, r.name))
            e, y, d = _subtracted(r)
            res = detect_and_fit(e, y, region_line(r.name, r.atomic_number).label, d)
            n, centre = DETECTED[(number, r.name)]
            main = max(res.model.components, key=lambda c: c.total_area if r.name == "S2p" else c.area)
            assert res.ok and len(res.model.components) == n, (name, r.name, res.message)
            if r.name == "S2p":
                assert main.center == pytest.approx(centre, abs=0.01)
                assert all(c.doublet and c.splitting == 1.18 and c.ratio == 0.5 for c in res.model.components)
                assert res.metrics["r2"] > 0.999 and res.metrics["abbe"] > 0.5 and res.metrics["rms"] < 1.5 * res.metrics["noise"]
            else:
                assert any(c.center == pytest.approx(centre, abs=0.01) for c in res.model.components)
            if (number, r.name) == ("151", "Ti2p"):
                assert res.metrics["r2"] < 0.5 and any("FWHM of Ti 2p #1 is at its bound" in w for w in res.warnings)
            assert all(c.kept for c in res.candidates[:n]) and all(not c.kept for c in res.candidates[n:])
            assert all(c.dbic < 0 for c in res.candidates[1:n])  # every component kept lowered the BIC
            # 14d: the shares add to 1 and the fitted areas match the integrated data minus background (S 2p within 1 %)
            from kabal.core.xps.quant import integrated_area, state_shares

            shares = state_shares(res.model.components, res.area_cov)
            assert sum(s.fraction for s in shares) == pytest.approx(1.0) and all(s.sigma is not None for s in shares)
            if r.name == "S2p":
                assert sum(c.total_area for c in res.model.components) == pytest.approx(integrated_area(e, y), rel=0.01)
            if (number, r.name) == ("149", "S2p"):
                assert shares[0].fraction == pytest.approx(0.745, abs=0.001) and shares[0].sigma == pytest.approx(0.013, abs=0.001)
            if (number, r.name) == ("149", "Ti2p"):  # areas correlated (ρ ≈ −0.97): about ±1.5 % on each share
                assert [s.fraction for s in shares] == pytest.approx([0.465, 0.535], abs=0.001)
                assert shares[0].sigma == pytest.approx(0.015, abs=0.001)
            if (number, r.name) == ("149", "Ti2p"):  # the user's question: 1 or 2 doublets (BIC printed in the report)
                one_bic, two_bic = res.candidates[0].bic, res.candidates[1].bic
                assert one_bic == pytest.approx(1913.9, abs=0.1) and two_bic == pytest.approx(1408.4, abs=0.1)
                i = int(np.argmax(y))
                start = Component("c1", "Ti 2p #1", float(e[i]), 1.5, 30.0, 10000.0).apply_doublet(d)
                one = fit_region(e, y, FitModel([start])).model.components[0]
                assert one.splitting == pytest.approx(5.947, abs=0.01) and 5.7 < one.splitting < 6.1
                assert one.fwhm == pytest.approx(1.94, abs=0.02) and one.fwhm * one.fwhm_ratio == pytest.approx(2.79, abs=0.03)
    assert seen == set(DETECTED)


def test_weighted_detect_and_weak_signal_on_the_real_s2p_and_ti2p() -> None:
    """Review of 14d (B, C): fits weighted for counting noise keep the same number of components as the unweighted ones with
    χ²/dof 1.3–3.3; 149 Ti 2p prefers 2 doublets (BIC); on 151 Ti 2p the Weak signal option finds the 451 and 455.7 eV doublets
    that the normal threshold merges into one doublet stuck at its 6 eV FWHM bound, and a peak placed at the 452.6 eV shoulder
    brings χ²/dof to about 1 (values computed in this session, docs/phase_14_xps_design.md 17.12)."""
    from kabal.core.xps.fit import WEAK, FitModel, detect_and_fit, fit_region, place_component, poisson_sigma
    from kabal.core.xps.lines import region_line

    seen = set()
    for name in sorted(p.name for p in DATA.glob("*.spe")):
        number = name.split("_")[2]
        for r in _read(name).regions:
            if (number, r.name) not in DETECTED:
                continue
            seen.add((number, r.name))
            e, y, d = _subtracted(r)
            be, raw = np.asarray(r.binding_energy), np.asarray(r.intensity[0], dtype=float)
            o = np.argsort(be)
            sig = np.interp(e, be[o], poisson_sigma(raw[o]))
            label = region_line(r.name, r.atomic_number).label
            res = detect_and_fit(e, y, label, d, sigma=sig)
            assert res.ok and len(res.model.components) == DETECTED[(number, r.name)][0], (name, r.name)
            assert res.metrics["weighted"] == 1.0 and 1.0 < res.metrics["chi2_red"] < 3.5
            if (number, r.name) == ("149", "Ti2p"):
                assert [round(c.bic, 1) for c in res.candidates[:2]] == pytest.approx([8012.3, 585.1], abs=0.2)
            if (number, r.name) == ("151", "Ti2p"):
                assert any("FWHM of Ti 2p #1 is at its bound (6)" in w for w in res.warnings)  # before
                weak = detect_and_fit(e, y, label, d, sigma=sig, settings=WEAK)
                centres = sorted(c.center for c in weak.model.components)
                assert len(centres) == 2 and centres == pytest.approx([451.52, 455.63], abs=0.05)
                assert weak.metrics["r2"] == pytest.approx(0.716, abs=0.005) and weak.metrics["chi2_red"] == pytest.approx(1.50, abs=0.02)
                placed = place_component(e, y, weak.model, 452.6, label, d)
                three = fit_region(e, y, FitModel([*weak.model.components, placed]), sigma=sig)
                assert three.metrics["chi2_red"] == pytest.approx(1.05, abs=0.02) and three.metrics["bic"] < weak.metrics["bic"]
    assert seen == set(DETECTED)


def test_survey_labels_on_the_real_149_survey() -> None:
    """E: on the 149 survey (as measured) the peaks inside its narrow regions take their lines; the others are candidates ("S 2s?",
    "Ti 2s?" for measured elements) or "?" (computed in this session, design 17.13)."""
    from kabal.core.xps.identify import find_survey_peaks, identify_peaks, label_measured_lines
    from kabal.core.xps.lines import region_line

    x = _read("Ronal_01_149_12_B25_prist_01.spe")
    sv = _region(x, "Su1s")
    narrow = [r for r in x.regions if r.name != "Su1s"]
    windows = [(region_line(r.name, r.atomic_number).label, min(r.binding_energy), max(r.binding_energy)) for r in narrow]
    elements = {region_line(r.name, r.atomic_number).element for r in narrow}
    found = identify_peaks(find_survey_peaks(sv.binding_energy, sv.intensity[0]), elements, regions=windows)
    labels = {round(p.energy_eV, 1): p.label for p in found}
    assert labels == {161.6: "S 2p", 225.6: "S 2s?", 284.8: "C 1s", 456.8: "Ti 2p", 530.4: "O 1s", 562.4: "Ti 2s?"}
    # answer of 2026-11-17: every measured line is labelled, below the threshold too (at the survey maximum in its window)
    every = label_measured_lines(found, sv.binding_energy, sv.intensity[0], windows, elements)
    extra = {p.label: round(p.energy_eV, 1) for p in every if p.below_threshold}
    assert extra == {"Li 1s": 60.0, "P 2p": 132.0, "Cl 2p": 199.2}


def test_profiles_imported_as_series_entries(tmp_path: Path) -> None:
    """Phase 14e on the user's two .pro files (values computed 2026-11-17, design 17.19): each is ONE sample entry with every cycle;
    the line areas over the cycles (Shirley on the automatic range of each cycle) and one C 1s shift per cycle."""
    from kabal.core.xps.profile import MONATOMIC_AR_NOTE
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xps import XpsStore

    db = ProjectDatabase.create_new(tmp_path / "p.batdb")
    try:
        store = XpsStore(CatalogManager(db))
        ids = {}
        for name, batch in (("Ronal_01_163_17_B21_05V_Dch_02_1.pro", "B21"), ("Ronal_01_164_13_B25_05V_Dch_01_1.pro", "B25")):
            f = DATA / name
            ids[name[9:12]] = store.add_acquisition(parse_phi_file(f), f.read_bytes(), batch=batch, group=False).acq_id
        a, b = ids["163"], ids["164"]
        ia, ib = store.profile_info(a), store.profile_info(b)
        assert ia["n_cycles"] == 4 and ia["sputtered"] and ia["note"] == MONATOMIC_AR_NOTE and ia["times_s"] == [90, 180, 270, 360]
        assert ib["n_cycles"] == 3 and not ib["sputtered"] and ib["note"] is None and ib["tick_labels"] == ["0", "1", "2"]
        rel = {r["line"]: r["relative"] for r in store.profile_areas(a)["lines"]}
        assert list(rel) == ["C 1s", "O 1s", "S 2p", "Cl 2p", "P 2p"] and all(None not in v for v in rel.values())
        assert np.all(np.diff(rel["C 1s"]) < 0) and rel["C 1s"][-1] == pytest.approx(0.745, abs=0.005)  # adventitious C sputtered away
        assert rel["S 2p"] == pytest.approx([1.0, 1.071, 1.132, 1.021], abs=0.005)
        rel_b = {r["line"]: r["relative"] for r in store.profile_areas(b)["lines"]}
        assert rel_b["C 1s"] == pytest.approx([1.0, 1.074, 1.106], abs=0.005)  # no sputtering: no drop
        for aid in (a, b):
            store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
        sa = [r.shift_eV for r in store.cycle_calibrations(a)]
        assert sa == pytest.approx([-0.71, 0.25, 0.29, 0.27], abs=0.01)  # the C 1s maximum moves after cycle 0 (design 1.6)
        assert [r.shift_eV for r in store.cycle_calibrations(b)] == pytest.approx([3.10, 3.11, 3.12], abs=0.01)
    finally:
        db.close()
