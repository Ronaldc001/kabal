"""2026-11-21 (third round): the LA line shape on the user's C 1s (graphitic carbon from the CNF of the composite), files in
``tests/data/xps/`` (git-ignored; skipped when absent).

The C 1s window of the two pristine composites (149: B25, 155: B21), Shirley over the automatic range, one component: an LA component
follows the asymmetric main peak (tail towards high binding energy, α < β) far better than one symmetric GL(30) component (higher R²,
lower BIC). Other carbon species (C–O, carbonate ...) are not modelled here, so the residuals keep some structure (Abbe well below 1).
Measured in this session (as-measured axis): 149 R² 0.9985 (GL 0.9672), 155 R² 0.9971 (GL 0.9329).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.xps.background import BackgroundSpec, compute_background
from kabal.core.xps.fit import Component, FitModel, fit_region
from kabal.core.xps.formats_phi import parse_phi_file

DATA = Path(__file__).parent / "data" / "xps"
FILES = ["Ronal_01_149_12_B25_prist_01.spe", "Ronal_01_155_3_B21_prist_01.spe"]

pytestmark = pytest.mark.skipif(not all((DATA / f).is_file() for f in FILES), reason="user XPS files not present")


def _c1s(name: str) -> tuple[np.ndarray, np.ndarray]:
    p = parse_phi_file(DATA / name)
    r = next(r for r in p.regions if r.name.lower() == "c1s")
    be, y = r.binding_energy, r.intensity[0]
    bg = compute_background(BackgroundSpec(), be, y)
    assert bg.ok, bg.message
    m = ~np.isnan(bg.background)
    o = np.argsort(be[m])
    return be[m][o], (y - bg.background)[m][o]


@pytest.mark.parametrize("name", FILES)
def test_la_follows_the_graphitic_c1s_of_the_composite(name: str) -> None:
    e, s = _c1s(name)
    i = int(np.argmax(s))
    start = {"center": float(e[i]), "fwhm": 1.0, "area": float(np.trapezoid(s, e))}
    la = fit_region(e, s, FitModel([Component("c1", "C 1s graphitic", shape="la", **start)]))
    gl = fit_region(e, s, FitModel([Component("c1", "C 1s", **start)]))
    assert la.ok and gl.ok
    c = la.model.components[0]
    assert c.la_alpha < c.la_beta  # the tail is on the high-binding-energy side
    assert la.metrics["r2"] > 0.995 and la.metrics["r2"] > gl.metrics["r2"] + 0.02
    assert la.metrics["bic"] < gl.metrics["bic"]
    assert abs(c.center - float(e[i])) < 0.2  # the centre stays on the main peak
