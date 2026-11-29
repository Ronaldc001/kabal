"""Reference phases: stick patterns from a CIF (optional gemmi) or a peak list, and candidate matching against observed peaks.

Matching only ever produces *candidates* with the numbers behind them; it never states an identification.
Stick intensities use ``|F|² · m · LP`` with IT92 form factors, occupancies and isotropic B from the CIF. Not modelled:
anomalous dispersion, preferred orientation, absorption, the monochromator term of the polarisation factor (unpolarised-beam
Lorentz-polarisation factor). Good enough to rank candidates, not to refine.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

import numpy as np

from kabal.core.xrd.geometry import d_to_two_theta, two_theta_to_d
from kabal.core.xrd.model import Wavelength, require_wavelength


class CifUnavailableError(RuntimeError):
    """The optional CIF support (gemmi) is not installed."""


class PhaseInputError(ValueError):
    """A CIF or a peak list that cannot be used (message for the user)."""


class CifBlockChoice(PhaseInputError):
    """A CIF with several structures and none chosen: ``choices`` lists ``(block name, label)`` for the user to pick from."""

    def __init__(self, choices: list[tuple[str, str]]) -> None:
        self.choices = choices
        names = "; ".join(label for _name, label in choices)
        super().__init__(f"This CIF holds {len(choices)} structures ({names}). Choose one.")


def cif_available() -> bool:
    try:
        import gemmi  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass
class ReferencePeaks:
    """Reference reflections independent of the wavelength: d (Å) and relative intensity (0-100); hkl for CIF patterns."""

    name: str
    d: np.ndarray
    intensity: np.ndarray
    hkl: list[str] = field(default_factory=list)
    source: str = "peaklist"  # cif | peaklist
    temperature_K: float | None = None  # a CIF's measurement temperature (the hover of the phase); None when not stated

    def two_theta(self, wavelength_A: float, two_theta_range: tuple[float, float] | None = None) -> np.ndarray:
        tt = d_to_two_theta(self.d, wavelength_A)
        return tt


@dataclass
class StickPattern:
    """A reference on the 2θ axis of one wavelength (sorted ascending, NaN reflections removed)."""

    name: str
    two_theta: np.ndarray
    d: np.ndarray
    intensity: np.ndarray
    hkl: list[str]
    wavelength: float
    source: str
    #: round 1123e: where the reference comes from ("CIF · file.cif · a = 5.43 Å", "measured pattern · scan.xy"): hover only, the
    #: name stays the phase's display name
    info: str = ""
    #: round 1123i: the reference id (guide lines are switched per phase) and the file name it was read from (hover; never a path)
    key: str = ""
    file: str = ""


# ---------------------------------------------------------------------------------------------------------- peak lists


def reference_from_peaks(
    name: str, two_theta: np.ndarray, intensity: np.ndarray, wavelength_A: float
) -> ReferencePeaks:
    """The detected peaks of a MEASURED scan as a reference (d in Å from the scan's own wavelength, intensity relative to the highest).

    Raises :class:`PhaseInputError` when there is no peak, so a scan without reflections cannot silently become an empty reference."""
    tt = np.asarray(two_theta, dtype=float)
    inten = np.asarray(intensity, dtype=float)
    d = two_theta_to_d(tt, wavelength_A)
    ok = np.isfinite(d) & (d > 0) & np.isfinite(inten) & (inten > 0)
    if not ok.any():
        raise PhaseInputError(f"No peaks were detected in '{name}', so it cannot be used as a peak list.")
    inten = 100.0 * inten[ok] / float(inten[ok].max())
    order = np.argsort(-d[ok])
    return ReferencePeaks(name, d[ok][order], inten[order], [""] * int(ok.sum()), "peaklist")


def parse_peak_list(text: str, name: str = "peak list") -> ReferencePeaks:
    """CSV/whitespace table with d in Å and an optional relative intensity (header names ``d``, ``I``/``intensity`` optional).

    Without an intensity column every peak counts as 100 (all strong). Intensities are rescaled to a maximum of 100.
    """
    rows: list[list[str]] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        sep = ";" if ";" in s else ("," if "," in s else ("\t" if "\t" in s else None))
        rows.append([t.strip() for t in (s.split(sep) if sep else s.split())])
    if not rows:
        raise PhaseInputError("The peak list is empty.")

    def num(t: str) -> float | None:
        try:
            return float(t.replace(",", ".")) if t.count(",") == 1 and "." not in t else float(t)
        except ValueError:
            return None

    d_col, i_col = 0, 1
    start = 0
    if num(rows[0][0]) is None:  # header
        head = [h.lower() for h in rows[0]]
        for k, h in enumerate(head):
            if h in ("d", "d_a", "d(a)", "d (a)", "d_angstrom", "d-spacing", "dspacing"):
                d_col = k
            elif h.startswith("i") or "intens" in h:
                i_col = k
        start = 1
    d_vals: list[float] = []
    i_vals: list[float] = []
    for r in rows[start:]:
        d = num(r[d_col]) if d_col < len(r) else None
        if d is None or d <= 0:
            raise PhaseInputError(f"Line not understood in the peak list: '{' '.join(r)[:60]}' (expected d in Å > 0).")
        i = num(r[i_col]) if i_col < len(r) else None
        d_vals.append(d)
        i_vals.append(100.0 if i is None else max(i, 0.0))
    if not d_vals:
        raise PhaseInputError("The peak list has no data rows.")
    d_arr = np.asarray(d_vals)
    i_arr = np.asarray(i_vals)
    if i_arr.max() <= 0:
        raise PhaseInputError("All intensities in the peak list are zero.")
    order = np.argsort(-d_arr)
    return ReferencePeaks(name, d_arr[order], 100.0 * i_arr[order] / i_arr.max(), [], "peaklist")


def peak_list_to_text(ref: ReferencePeaks) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["d", "I"])
    for d, i in zip(ref.d, ref.intensity, strict=True):
        w.writerow([f"{d:.6f}", f"{i:.3f}"])
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------------------------- CIF


def reference_from_cif(
    cif_text: str, name: str | None = None, d_min: float = 0.7, min_rel_intensity: float = 0.05, block: str | None = None
) -> ReferencePeaks:
    """Wavelength-independent reflection list (d, intensity %, hkl) of one structure of ``cif_text``.

    ``block`` names the data block to use; without it, the first block that has atom sites (a publication-only block before it is
    skipped; :func:`kabal.core.xrd.cif.structures_in` lists every structure when the caller must let the user pick).
    Reflections with the same d (within 1e-6 relative) are merged (they overlap in a powder pattern); intensities below
    ``min_rel_intensity`` % of the strongest are dropped (this also removes systematic absences).
    """
    if not cif_available():
        raise CifUnavailableError(
            "CIF support needs the optional 'gemmi' package (install Kabal with the 'xrd' extra)."
        )
    import gemmi

    from kabal.core.xrd import cif as cifmod

    try:
        st = cifmod.choose_structure(cifmod.structures_in(cif_text), block)
        frac, occ, b_iso, elems = cifmod.expand_sites(st)
    except cifmod.CifError as e:
        raise PhaseInputError(str(e)) from e
    coeffs = []
    for el_name in elems:
        e = gemmi.Element(el_name)
        if e.atomic_number == 0:
            raise PhaseInputError(f"Unknown element '{el_name}' in the CIF.")
        coeffs.append((np.array(e.it92.a), np.array(e.it92.b), float(e.it92.c)))
    sites = frac  # (n_atoms, 3)
    a, b, c, alpha, beta, gamma = st.cell
    al, be, ga = np.radians([alpha, beta, gamma])
    g = np.array(
        [
            [a * a, a * b * np.cos(ga), a * c * np.cos(be)],
            [a * b * np.cos(ga), b * b, b * c * np.cos(al)],
            [a * c * np.cos(be), b * c * np.cos(al), c * c],
        ]
    )
    gstar = np.linalg.inv(g)
    # |h_i| <= length_i / d_min, because h_i = a_i . q and |q| = 1 / d <= 1 / d_min
    hmax = [int(np.ceil(np.sqrt(g[i, i]) / d_min)) for i in range(3)]
    rng = [np.arange(-m, m + 1) for m in hmax]
    hh, kk, ll = np.meshgrid(*rng, indexing="ij")
    hkl = np.stack([hh.ravel(), kk.ravel(), ll.ravel()], axis=1).astype(float)
    hkl = hkl[np.any(hkl != 0, axis=1)]
    inv_d2 = np.einsum("ni,ij,nj->n", hkl, gstar, hkl)
    keep = (inv_d2 > 0) & (inv_d2 <= 1.0 / d_min**2)
    hkl, inv_d2 = hkl[keep], inv_d2[keep]
    intensity = np.empty(hkl.shape[0])
    for lo in range(0, hkl.shape[0], 20000):  # chunks keep the (hkl x sites) arrays small for large cells
        h_c = hkl[lo : lo + 20000]
        s2 = inv_d2[lo : lo + 20000] / 4.0  # (sinθ/λ)²
        phase = 2.0 * np.pi * (h_c @ frac.T)  # (n, sites)
        f = np.zeros((h_c.shape[0], len(sites)))
        for j, (ca, cb, cc) in enumerate(coeffs):
            f[:, j] = (ca[None, :] * np.exp(-cb[None, :] * s2[:, None])).sum(axis=1) + cc
        f *= occ[None, :] * np.exp(-b_iso[None, :] * s2[:, None])
        intensity[lo : lo + 20000] = np.abs((f * np.exp(1j * phase)).sum(axis=1)) ** 2
    if hkl.shape[0] == 0 or intensity.max() <= 0:
        raise PhaseInputError("All structure factors are zero for this CIF.")
    # Lorentz-polarisation needs θ, which depends on λ: keep the angle-independent part here and apply LP in stick_pattern()
    key = np.round(inv_d2, 6)
    uniq, inv = np.unique(key, return_inverse=True)
    i_sum = np.bincount(inv, weights=intensity)
    d_u = 1.0 / np.sqrt(uniq)
    # label of a merged reflection: among the strongest members of its d bin (the symmetry-equivalent ones), the canonical one
    # (fewest negative indices, then the largest index first: (2 0 3), never (-2 0 -3) or (0 2 3)); round 1128 part 0
    best: dict[int, tuple[int, int, int]] = {}
    top: dict[int, float] = {}
    for n in np.argsort(-intensity):
        k = int(inv[n])
        if k in top and intensity[n] < top[k] * (1.0 - 1e-6):
            continue
        top.setdefault(k, float(intensity[n]))
        cand = (int(hkl[n][0]), int(hkl[n][1]), int(hkl[n][2]))
        if k not in best or _hkl_rank(cand) < _hkl_rank(best[k]):
            best[k] = cand
    rel = 100.0 * i_sum / i_sum.max()
    mask = rel >= min_rel_intensity
    order = np.argsort(-d_u)
    sel = [i for i in order if mask[i]]
    label = [f"{best[i][0]} {best[i][1]} {best[i][2]}" for i in sel]
    return ReferencePeaks(name or (st.block or "CIF phase"), d_u[sel], i_sum[sel], label, "cif", st.temperature_K)


def _hkl_rank(hkl: tuple[int, int, int]) -> tuple[int, tuple[int, int, int]]:
    """Sort key of a reflection label: fewer negative indices first, then the larger indices first (smaller key = preferred)."""
    return (sum(v < 0 for v in hkl), tuple(-v for v in hkl))  # type: ignore[return-value]


def stick_pattern(
    ref: ReferencePeaks,
    wavelength: Wavelength | None,
    two_theta_range: tuple[float, float] = (5.0, 90.0),
    apply_lp: bool = True,
) -> StickPattern:
    """The reference on the 2θ axis of this wavelength. CIF patterns get the Lorentz-polarisation factor (and are rescaled to 100);
    peak lists keep their intensities. Needs λ(Kα1)."""
    lam = require_wavelength(wavelength, "the reference stick pattern")
    tt = d_to_two_theta(ref.d, lam)
    inten = ref.intensity.astype(float).copy()
    ok = np.isfinite(tt) & (tt >= two_theta_range[0]) & (tt <= two_theta_range[1])
    if ref.source == "cif" and apply_lp:
        th = np.radians(np.where(ok, tt, 90.0)) / 2.0
        lp = (1.0 + np.cos(2.0 * th) ** 2) / (np.sin(th) ** 2 * np.cos(th))
        inten = inten * lp
    if ok.any() and inten[ok].max() > 0:
        inten = 100.0 * inten / inten[ok].max()
    order = np.argsort(tt[ok])
    hkl = [ref.hkl[i] for i in np.nonzero(ok)[0][order]] if ref.hkl else [""] * int(ok.sum())
    return StickPattern(ref.name, tt[ok][order], ref.d[ok][order], inten[ok][order], hkl, lam, ref.source)


# ---------------------------------------------------------------------------------------------------------- matching


@dataclass
class MatchResult:
    name: str
    score: float  # matched strong reference peaks / strong reference peaks inside the scanned range
    n_strong: int
    n_matched: int
    matched: list[tuple[float, float, float]]  # (reference 2θ, observed 2θ, difference 2θ)
    missing: list[float]  # strong reference 2θ with no observed peak
    explained_fraction: float  # observed peaks that coincide with some reference peak
    tolerance: float
    tolerance_mode: str
    label: str


def match_phase(
    observed_two_theta: list[float] | np.ndarray,
    stick: StickPattern,
    scan_range: tuple[float, float],
    tolerance: float = 0.1,
    tolerance_mode: str = "2theta",
    strong_rel_intensity: float = 10.0,
) -> MatchResult:
    """Score a reference against observed peak positions.

    Strong reference peaks = relative intensity >= ``strong_rel_intensity`` %, inside ``scan_range``. A strong peak is matched
    when an observed peak lies within ``tolerance`` (degrees 2θ, or Å in d for ``tolerance_mode="d"``). Each observed peak
    can match only one reference peak (the nearest). The result is a candidate ranking, never an identification.
    """
    if tolerance_mode not in ("2theta", "d"):
        raise ValueError("tolerance_mode must be '2theta' or 'd'")
    if tolerance <= 0:
        raise ValueError("The matching tolerance must be positive.")
    obs = np.sort(np.asarray(observed_two_theta, dtype=float))
    inside = (stick.two_theta >= scan_range[0]) & (stick.two_theta <= scan_range[1])
    strong_idx = np.nonzero(inside & (stick.intensity >= strong_rel_intensity))[0]
    n_strong = int(strong_idx.size)
    matched: list[tuple[float, float, float]] = []
    missing: list[float] = []
    used: set[int] = set()
    for i in strong_idx[np.argsort(-stick.intensity[strong_idx])]:
        ref_tt = float(stick.two_theta[i])
        if obs.size == 0:
            missing.append(ref_tt)
            continue
        if tolerance_mode == "2theta":
            diff = np.abs(obs - ref_tt)
            tol = tolerance
        else:
            diff = np.abs(two_theta_to_d(obs, stick.wavelength) - stick.d[i])
            tol = tolerance
        order = np.argsort(diff)
        pick = next((int(j) for j in order if diff[j] <= tol and int(j) not in used), None)
        if pick is None:
            missing.append(ref_tt)
        else:
            used.add(pick)
            matched.append((ref_tt, float(obs[pick]), float(obs[pick] - ref_tt)))
    # observed peaks explained by any reference reflection (not only the strong ones)
    explained = 0
    if obs.size and stick.two_theta.size:
        for o in obs:
            if tolerance_mode == "2theta":
                hit = np.abs(stick.two_theta - o).min() <= tolerance
            else:
                hit = np.abs(stick.d - float(two_theta_to_d(o, stick.wavelength))).min() <= tolerance
            explained += bool(hit)
    score = len(matched) / n_strong if n_strong else 0.0
    if n_strong == 0:
        label = "no strong reference peak inside the scanned range"
    elif not matched:
        label = f"no match (0 of {n_strong} strong reference peaks)"
    else:
        label = f"candidate: {len(matched)} of {n_strong} strong reference peaks matched"
    return MatchResult(
        stick.name,
        score,
        n_strong,
        len(matched),
        sorted(matched),
        sorted(missing),
        explained / obs.size if obs.size else 0.0,
        tolerance,
        tolerance_mode,
        label,
    )


def rank_candidates(results: list[MatchResult]) -> list[MatchResult]:
    """Best score first (ties: more matched peaks, then more of the observed peaks explained)."""
    return sorted(results, key=lambda r: (-r.score, -r.n_matched, -r.explained_fraction, r.name))
