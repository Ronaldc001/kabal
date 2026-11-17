"""Start-up cost (2026-11-17): importing the app must not pull scipy.signal / scipy.optimize / scipy.stats (about 2 s); the calculations
that need them import them on first use (``core/_lazy.py``), and still work."""

from __future__ import annotations

import subprocess
import sys

import numpy as np

from kabal.core._lazy import lazy_func, lazy_module


def test_importing_the_app_does_not_import_the_heavy_scipy_modules() -> None:
    code = "import sys, kabal.ui.app; print(sorted(m for m in ('scipy.signal', 'scipy.optimize', 'scipy.stats', 'scipy.sparse.linalg') if m in sys.modules))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=True)
    assert out.stdout.strip().splitlines()[-1] == "[]", out.stdout


def test_the_lazy_proxies_import_on_first_use_and_compute() -> None:
    f = lazy_func("scipy.signal", "savgol_filter")
    y = np.linspace(0.0, 1.0, 21) ** 2
    assert np.allclose(f(y, 5, 2), y, atol=1e-9)  # a quadratic is reproduced by an order-2 filter
    sig = lazy_module("scipy.signal")
    idx, _ = sig.find_peaks(np.array([0.0, 1.0, 0.0, 2.0, 0.0]))
    assert idx.tolist() == [1, 3]
    assert "lazy module scipy.signal" in repr(lazy_module("scipy.signal"))
    # the real calculations that use them
    from kabal.core.xrd.processing import smooth_savgol

    assert np.allclose(smooth_savgol(y, 5, 2), y, atol=1e-9)
