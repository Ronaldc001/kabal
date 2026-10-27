"""Phase 11d visual tests (XRD UX round): the cards of the Experiment view follow the data of the CURRENT experiment, and the other
user-reported sequences. Claims are read from the DOM; screenshots go to ``test-artifacts/`` (xrd_ux_*.png)."""

from __future__ import annotations

import math
from collections.abc import Generator
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from playwright.sync_api import Page

from kabal.core.model import EISSpectrum
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)
from tests.xrd_fixtures import synthetic_pattern

pytestmark = [pytest.mark.visual]

CU = Wavelength.from_radiation("Cu", "file")
CARD_TITLES = ["Voltage profile", "dQ/dV", "Capacity & efficiency", "Retention vs cycle 1", "Electrochemical Impedance (EIS)", "X-ray diffraction (XRD)"]


def _cycling(cat: CatalogManager, exp: str, ds: str, name: str, with_eis: bool = False) -> None:
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES (?, ?, 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')", [ds, ds],
    )  # fmt: skip
    cat.create_experiment(experiment_id=exp, name=name, batch="B21", cell_id=name.split()[0] + "1", active_mass_g=0.005, active_mass_confirmed=True, area_cm2=1.0, area_confirmed=True)
    cat.link_dataset_to_experiment(exp, ds, sequence_order=1)
    t = np.arange(0, 7201, 60.0)
    cat.store_timeseries(ds, pd.DataFrame({"time_s": t, "voltage_V": 2.0 + 2.0 * t / 7200.0, "current_A": 1e-3, "capacity_Ah": 1e-3 * t / 3600.0,
                                           "step_index": 1, "step_type": "cc_charge", "half_cycle": 1, "cycle": 1, "temperature_C": 25.0}))  # fmt: skip
    if with_eis:
        eds = f"{ds}_eis"
        cat.con.execute(
            "INSERT INTO datasets (dataset_id, name, source_filename, technique, tags, created_at, updated_at) VALUES (?, ?, 'e.mpr', 'peis', 'user', '2026-01-01', '2026-01-01')",
            [eds, eds],
        )  # fmt: skip
        cat.link_dataset_to_experiment(exp, eds, sequence_order=2)
        f = np.logspace(5, 0, 41)
        z = 12.0 + 45.0 / (1.0 + 1j * 2 * math.pi * f * 45.0 * 1e-5)
        pts = pd.DataFrame({"freq_Hz": f, "z_re_Ohm": z.real, "minus_z_im_Ohm": -z.imag})
        for i in (1, 2):
            cat.save_eis_spectrum(EISSpectrum(spectrum_id=f"sp_{exp}_{i}", dataset_id=eds, spectrum_index=i, cycle=i, time_s=100.0 * i, e_dc_V=0.5 * i,
                                              i_dc_A=0.0, point_count=len(f), freq_min_Hz=float(f[-1]), freq_max_Hz=float(f[0])), pts)  # fmt: skip


def _xrd_scan(name: str, pos: float, seed: int, e: float | None = None, **kw: object) -> tuple[ParsedScan, dict]:
    x, y, _ = synthetic_pattern([(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02)
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    parsed = ParsedScan(name=name, two_theta=x, intensity=counts, wavelength=CU, format="ascii", source_filename=f"{name}.xy", file_hash=f"ux{seed}")
    return parsed, {"potential_V": e, **kw}


def _ux_project(tmp_path: Path) -> Path:
    db_file = tmp_path / "ux.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    _cycling(cat, "EXP-0001", "d1", "AAA cycling and EIS", with_eis=True)
    cat.create_experiment(experiment_id="EXP-0002", name="BBB xrd only", batch="B22", cell_id="BBB1")
    _cycling(cat, "EXP-0003", "d3", "CCC cycling only")
    svc = XrdService(cat)
    for i, e in enumerate((0.1, 0.9, 1.5)):
        parsed, kw = _xrd_scan(f"x{i}", 28.4 + 0.1 * i, 20 + i, e)
        svc.store.add_scan(parsed, batch="B22", scan_type="ex-situ", experiment_id="EXP-0002", **kw)
    db.close()
    return db_file


@pytest.fixture()
def ux_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_ux_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _open_row(page: Page, text: str) -> None:
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text=text).first.locator("button").first.click()
    visual_wait.idle(page)


def _visible_cards(page: Page) -> list[str]:
    """Titles of the plot cards that are really displayed (a hidden card has no layout box)."""
    return [t for t in CARD_TITLES if any(loc.is_visible() for loc in page.locator(".kabal-plot-card-title", has_text=t).all())]


def test_visual_cards_follow_the_current_experiment(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    cyc = ["Voltage profile", "dQ/dV", "Capacity & efficiency", "Retention vs cycle 1"]
    _open_row(page, "AAA1")
    _wait_count(page, ".js-plotly-plot", 4)
    got = _visible_cards(page)
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_cards_1_gcpl_eis.png"), full_page=True)
    assert got == cyc + ["Electrochemical Impedance (EIS)"], got
    _open_row(page, "BBB1")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    assert _visible_cards(page) == ["X-ray diffraction (XRD)"], _visible_cards(page)
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_cards_2_xrd_only.png"), full_page=True)
    _open_row(page, "CCC1")
    page.wait_for_timeout(300)
    visual_wait.idle(page)
    got = _visible_cards(page)
    assert got == cyc, got  # no EIS card with empty axes, no XRD card
    page.screenshot(path=str(ARTIFACTS / "xrd_ux_cards_3_gcpl_only.png"), full_page=True)
    _open_row(page, "AAA1")
    visual_wait.idle(page)
    assert _visible_cards(page) == cyc + ["Electrochemical Impedance (EIS)"], _visible_cards(page)
    _open_row(page, "BBB1")
    visual_wait.idle(page)
    assert _visible_cards(page) == ["X-ray diffraction (XRD)"], _visible_cards(page)
