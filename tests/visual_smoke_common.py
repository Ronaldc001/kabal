"""Shared fixtures and helpers of the visual smoke files (split from ``test_visual_smoke.py`` on 2026-11-15, user's request:
``test_visual_smoke_import_library.py``, ``test_visual_smoke_experiment_compare.py``, ``test_visual_smoke_busy_overlay.py``).

Not a test module (no ``test_`` prefix): the test files import the fixtures by name, so each file gets its own module-scoped
``app_server`` and dialog mocks. The original rules of the smoke suite:

Headless Playwright visual smoke tests for Kabal UI.

Per Phase 4 and UX redesign specifications:
1. Tests must NEVER open real native dialogs (dialog layer mocked).
2. Every Playwright wait has an explicit short timeout (<= 10 s), and the test server shuts down in fixture teardown.
3. Hard per-test time limit of 20 s enforced via fixture timer.
4. Panels render with real width:
   - Data panel width >= 280 px
   - Properties panel width >= 250 px
5. No overlapping text in Data panel experiment rows:
   - Elements inside .kabal-exp-row do not overlap in bounding boxes.
6. Metadata tab displays all fields for an experiment without metadata:
   - All fields visible with neutral "—" or RED status badge.
7. Import modal has real dimensions:
   - Import modal container height > 500 px.
"""

from __future__ import annotations

import _thread
import contextlib
import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import panel as pn
import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests.visual_wait import interrupt_limit as _interrupt_limit

DATA_DIR = Path(__file__).parent / "data"


def find_free_port() -> int:
    """Find an available TCP port on localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout(request: pytest.FixtureRequest) -> Generator[None, None, None]:
    """Hard per-test time limit of 60 seconds using standard library threading."""
    timer = threading.Timer(_interrupt_limit(request), lambda: _thread.interrupt_main())  # after pytest-timeout (2026-12-01)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@pytest.fixture(scope="module", autouse=True)
def mock_dialog_layer() -> Generator[None, None, None]:
    """Mock the dialog layer globally in tests so native OS dialogs are NEVER invoked."""
    sample_mpt = (
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    )

    def _fail_on_native(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("Real native OS dialog called in test! Tests must NEVER open real native dialogs.")

    patchers = [
        patch("kabal.ui.app.ask_import_files", return_value=[sample_mpt]),
        patch("kabal.ui.dialogs.ask_import_files", return_value=[sample_mpt]),
        patch("kabal.ui.app.ask_import_folder", return_value=[sample_mpt]),
        patch("kabal.ui.dialogs.ask_import_folder", return_value=[sample_mpt]),
        patch(
            "kabal.ui.dialogs._run_tkinter_dialog_subprocess",
            side_effect=_fail_on_native,
        ),
    ]
    for p in patchers:
        p.start()
    try:
        yield
    finally:
        for p in patchers:
            p.stop()


#: the first page of a test may load a cold server: 30 s (user's request of 2026-11-16); actions keep 10 s
FIRST_PAGE_TIMEOUT_MS = 30000


@pytest.fixture(autouse=True)
def configure_page_timeouts(page: Page) -> None:
    """Strict 10 s default timeouts for actions; navigation (the first page of a test) gets ``FIRST_PAGE_TIMEOUT_MS``."""
    page.set_default_timeout(10000)
    page.set_default_navigation_timeout(FIRST_PAGE_TIMEOUT_MS)


def warm_up(url: str, browser: Any) -> None:
    """Load the app's first page once and wait until it is idle, before the first test (review of 2026-11-16).

    Each smoke file starts its own server since the split; its first page used to pay the cold start (imports, the first KabalApp,
    the first plots) inside a test with a 10 s navigation timeout. The warm-up pays it here, in its own browser context that is closed
    afterwards. A failed warm-up is logged by pytest's output and does not stop the tests (they keep their own timeouts)."""
    from tests import visual_wait

    context = browser.new_context(viewport={"width": 1600, "height": 900})
    try:
        page = context.new_page()
        page.set_default_timeout(FIRST_PAGE_TIMEOUT_MS)
        t0 = time.monotonic()
        page.goto(url, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
        with contextlib.suppress(Exception):  # an empty project has no plot: idle is enough
            page.wait_for_selector(".js-plotly-plot", timeout=FIRST_PAGE_TIMEOUT_MS)
        visual_wait.idle(page, start_timeout_ms=1000)
        print(f"[smoke warm-up] first page ready in {time.monotonic() - t0:.1f} s")
    except PlaywrightError as exc:  # TimeoutError included
        print(f"[smoke warm-up] failed: {exc}")
    finally:
        with contextlib.suppress(Exception):
            context.close()


def serve_smoke_app(tmp_path_factory: pytest.TempPathFactory, browser: Any = None) -> Generator[str, None, None]:
    """Start threaded Panel app server with pre-populated test data (each smoke file wraps it in its own module-scoped
    ``app_server`` fixture). With ``browser`` (the session browser) the first page is loaded once before any test (``warm_up``)."""
    tmp_dir = tmp_path_factory.mktemp("smoke_app")
    db_file = tmp_dir / "smoke_test.batdb"

    # Pre-populate database with XCL08, ZQ3, and an empty metadata experiment
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    f_ses = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f_jj3 = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    files_to_import = [f_ses]
    if f_jj3.exists():
        files_to_import.append(f_jj3)
    service.import_files(files_to_import)

    catalog = CatalogManager(db)
    # Add experiment without metadata
    catalog.create_experiment(
        experiment_id="EXP-EMPTY-01",
        name="Empty Exp",
        batch=None,
        cell_id=None,
        notes="",
    )
    exps = catalog.list_experiments()
    if exps:
        db.set_meta("last_viewed_experiment_id", exps[0]["experiment_id"])
    db.close()

    port = find_free_port()

    def app_factory() -> pn.template.FastListTemplate:
        app_instance = KabalApp(initial_db_path=db_file)
        return app_instance.template

    server = pn.serve(
        app_factory,
        port=port,
        show=False,
        threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )
    time.sleep(1.0)  # Allow server to bind and start

    try:
        url = f"http://127.0.0.1:{port}"
        if browser is not None:
            warm_up(url, browser)
        yield url
    finally:
        with contextlib.suppress(Exception):
            server.stop()
            if hasattr(server, "join"):
                server.join(timeout=3.0)


LOCAL_MPR_DIR = DATA_DIR / "local_mpr"


#: Folders of tests/data/local_mpr tried for a real experiment with PEIS spectra, in order of preference.
_LOCAL_PEIS_CANDIDATES = (("ZQ6", "1-3M V2S3 Li2S"), ("T02", "1-8M V2S3 Li2S"), ("XCL08", "XCL08"))


def _wait_for_annotations(page: Page, plot: Any, timeout_ms: int = 10000) -> None:
    """Poll until the Plotly figure behind ``plot`` carries an annotation (deterministic figure state).

    Uses the locator because Panel renders inside shadow roots that ``document.querySelectorAll`` cannot see.
    """
    waited = 0
    while waited <= timeout_ms:
        if plot.evaluate("gd => ((gd.layout && gd.layout.annotations) || []).length") > 0:
            return
        page.wait_for_timeout(100)
        waited += 100
    facts = plot.evaluate(
        "gd => ({traces: gd.data.length, annotations: ((gd.layout && gd.layout.annotations) || []).length,"
        " title: gd.layout.title ? gd.layout.title.text : null, xr: gd._fullLayout.xaxis.range})"
    )
    selects = page.locator(".kabal-eis-ws-side select").evaluate_all("els => els.map(e => e.value)")
    card_ann = page.locator(".kabal-eis-card .js-plotly-plot").first.evaluate(
        "gd => ((gd.layout && gd.layout.annotations) || []).length"
    )
    raise AssertionError(
        f"no figure annotations after {timeout_ms} ms: {facts}; workspace selects={selects}; card annotations={card_ann}"
    )


_ZOOM_JS = """gd => { const xa = gd._fullLayout.xaxis, ya = gd._fullLayout.yaxis;
    return { xmax: xa.range[1], xmin: xa.range[0],
             ratio: (xa._length / Math.abs(xa.range[1] - xa.range[0])) / (ya._length / Math.abs(ya.range[1] - ya.range[0])) }; }"""


def _zoom_ok(plot: Any, max_z: float) -> bool:
    """Rendered x range ends at Max Z' (+-1 %) and the pixel aspect is 1:1 (Ohm per pixel equal on both axes)."""
    info = plot.evaluate(_ZOOM_JS)
    return abs(info["xmax"] / max_z - 1.0) <= 0.01 and abs(info["ratio"] - 1.0) <= 0.01


def _wait_until(page: Page, predicate: Any, what: str, timeout_ms: int = 10000, diag: Any = None) -> None:
    """Poll ``predicate()`` (reads the DOM / figure) until it is true: a deterministic wait, not a fixed sleep."""
    waited = 0
    while waited <= timeout_ms:
        if predicate():
            return
        page.wait_for_timeout(100)
        waited += 100
    extra = f" ({diag()})" if diag else ""
    raise AssertionError(f"timed out after {timeout_ms} ms waiting for: {what}{extra}")


def _import_first_local_peis_experiment(
    db: ProjectDatabase, catalog: CatalogManager
) -> tuple[str, str, dict[str, float]] | None:
    """Import local_mpr folders (ZQ6, then T02, then XCL08) until an experiment with PEIS spectra exists.

    Returns ``(tag, experiment_id, data_stats)`` where ``data_stats`` holds the min/max of Z' and -Z''
    over all spectra of that experiment, or None if no folder yields PEIS spectra.
    """
    root = DATA_DIR / "local_mpr"
    if not root.exists():
        return None
    service = ImportService(db, catalog)
    for tag, folder_name in _LOCAL_PEIS_CANDIDATES:
        folders = [d for d in sorted(root.iterdir()) if d.is_dir() and (d.name == folder_name or folder_name in d.name)]
        for folder in folders:
            mprs = sorted(folder.glob("*.mpr"))
            if not mprs:
                continue
            res = service.import_files(mprs)
            for exp_id in res.imported_experiment_ids:
                spectra = catalog.get_experiment_eis_spectra(exp_id)
                if not spectra:
                    continue
                pts = [catalog.get_eis_points(s.spectrum_id) for s in spectra]
                z_re = np.concatenate([p["z_re_Ohm"].to_numpy(dtype=float) for p in pts])
                minus_im = np.concatenate([p["minus_z_im_Ohm"].to_numpy(dtype=float) for p in pts])
                stats = {
                    "min_x": float(z_re.min()), "max_x": float(z_re.max()),
                    "min_y": float(minus_im.min()), "max_y": float(minus_im.max()),
                }  # fmt: skip
                return tag, exp_id, stats
    return None
