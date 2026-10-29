"""Opt-in tool: summary of the user's real XRD files (``tests/data/local_xrd``), computed from the data.

Run with ``uv run pytest tests/tool_xrd_real_summary.py -s``. Prints, per file: format, points, 2θ range and step, wavelength and its source, the
strongest detected reflections with a pseudo-Voigt fit (position, d, FWHM, area), and, where an ASCII twin exists, whether every point is equal.
Nothing is asserted beyond "the file reads"; the numbers in the run report come from this output.
"""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd import peaks as pk
from kabal.core.xrd.formats import parse_xrd_file
from kabal.core.xrd.geometry import two_theta_to_d
from kabal.core.xrd.processing import ProcessingParams, process
from tests.xrd_fixtures import LOCAL_XRD

TWINS = {
    "PSD7002_V2S3-Mix.raw": "PSD7002_V2S3-Mix.xy",
    "PSD7004_2026_10_06_LPSCL_RC.raw": "PSD7004.xy",
    "PSD7013_V2S3_reactivo.raw": "PSD7013_V2S3_reactivo.xy",
}


def test_summary_of_the_local_xrd_files() -> None:
    files = sorted(LOCAL_XRD.glob("*"))
    if not files:
        pytest.skip("no local XRD files")
    for f in files:
        s = parse_xrd_file(f)
        wl = s.wavelength
        print(f"\n== {f.name}: {s.format}, {s.n_points} points, 2θ {s.two_theta[0]:.3f}–{s.two_theta[-1]:.3f}°, step {s.step:.4f}°, "
              f"λ(Kα1) {wl.ka1} Å ({wl.source}), acquired {s.acquired_at}, name '{s.name}', comment '{s.comment}'")  # fmt: skip
        if f.name in TWINS:
            twin = parse_xrd_file(LOCAL_XRD / TWINS[f.name])
            same = np.array_equal(s.intensity, twin.intensity) and np.allclose(
                s.two_theta, twin.two_theta, atol=5e-7, rtol=0
            )
            print(f"   raw == ASCII export point by point: {same}")
        res = process(s.two_theta, s.intensity, ProcessingParams(baseline="snip"), wl)
        found = pk.detect_peaks(res.two_theta, res.corrected, prominence_rel=0.05, min_distance_deg=0.3)
        fits = pk.fit_peaks(
            res.two_theta, res.corrected, [p.two_theta for p in found], 1.2, "window", np.sqrt(np.maximum(res.raw, 1.0))
        )
        top = sorted(fits, key=lambda x: -x.area if np.isfinite(x.area) else 0)[:8]
        print(f"   {len(found)} reflections above 5 % prominence (SNIP baseline); strongest by area:")
        for fit in sorted(top, key=lambda x: x.position):
            d = float(two_theta_to_d(fit.position, wl.ka1)) if wl.known else float("nan")
            print(
                f"     2θ {fit.position:8.3f} ± {fit.position_err:.3f}  d {d:7.4f} Å  FWHM {fit.fwhm:.3f}°  area {fit.area:10.1f}  {','.join(fit.flags)}"
            )
