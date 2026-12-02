"""EIS analysis service: Lin-KK on read, DRT with a DuckDB cache (Phase 9b.1).

UI-independent. All spectrum data comes from ``CatalogManager.get_eis_points`` through
``engine.spectrum_arrays`` (float64), so the UI, the exports and the tests analyse identical arrays.

* Lin-KK is computed on read (never stored) and memoised in memory per options.
* The user's KK threshold may *exclude* flagged points from the DRT input (2026-12-02: only the flagged runs at the
  high- and low-frequency ends by default, or any flagged point); the plots draw the excluded points hollow.
* DRT results are cached in ``drt_results`` keyed by ``(spectrum_id, method, param_hash)``; the hash
  covers the exact arrays analysed (so changing the KK threshold or the exclusion toggle changes
  the DRT input and therefore the key), the series-C0 mode, the lambda settings and the engine
  version.
* "Same lambda for all spectra": every spectrum is first searched with its own criterion
  (cached), then all are recomputed at the median of the optima found.
"""

from __future__ import annotations

import json
import logging
import statistics
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from kabal.core.analysis import engine
from kabal.core.analysis.drt import DEFAULT_N_LAMBDAS, DRTResult
from kabal.core.analysis.lin_kk import DEFAULT_C, EXCLUDE_MODES, KKResult, exclusion_mask
from kabal.core.analysis.memo import LRUMemo
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

HASH_VERSION = 1


class DRTCancelled(Exception):
    """``EISAnalysisService.drt`` stopped between two spectra because the caller asked to cancel.

    Every spectrum finished before that is already stored in the DRT cache, so a later request reuses them.
    """

    def __init__(self, done: int, total: int, phase: str = "") -> None:
        super().__init__(f"DRT cancelled after {done} of {total} spectra" + (f" ({phase})" if phase else ""))
        self.done = done
        self.total = total
        self.phase = phase


LAMBDA_MODES = ("gcv", "gcvtol", "mgcv", "rgcv", "lcurve", "manual")


@dataclass(frozen=True)
class KKOptions:
    """Lin-KK settings plus the user's validity threshold and exclusion rule.

    A point is KK-flagged when the larger of its |Re| and |Im| residuals exceeds ``threshold_pct``. With
    ``exclude_flagged``, ``exclude_mode`` says which flagged points leave the DRT input: ``"ends"`` (default) only the
    contiguous flagged runs at the high- and low-frequency ends, ``"any"`` every flagged point. One setting for every
    spectrum.
    """

    fit_type: str = "complex"
    c: float = DEFAULT_C
    c0_mode: str = "auto"
    threshold_pct: float = engine.DEFAULT_KK_THRESHOLD_PCT
    exclude_flagged: bool = False
    exclude_mode: str = "ends"

    def __post_init__(self) -> None:
        if self.exclude_mode not in EXCLUDE_MODES:
            raise ValueError(f"Unknown KK exclusion mode {self.exclude_mode!r}")

    def kk_key(self) -> tuple[str, float, str]:
        """Key of the Lin-KK computation (threshold and exclusion do not change the fit)."""
        return (self.fit_type, round(float(self.c), 6), self.c0_mode)


@dataclass(frozen=True)
class DRTOptions:
    """DRT settings (defaults give the one-click behaviour)."""

    lambda_mode: str = "gcvtol"
    lam: float | None = None
    same_lambda: bool = True
    method: str = "tr_rbf"
    n_lambdas: int = DEFAULT_N_LAMBDAS


@dataclass
class DRTInput:
    """The arrays actually analysed for one spectrum (after optional KK exclusion)."""

    f: np.ndarray
    z_re: np.ndarray
    z_im: np.ndarray
    n_total: int
    excluded_count: int
    digest: str


@dataclass
class DRTEntry:
    """Final result for a spectrum plus, when a search was run, its own criterion curve."""

    result: DRTResult
    search: DRTResult | None = None
    excluded_count: int = 0
    n_total: int = 0
    kk_threshold_pct: float | None = None
    params: dict = field(default_factory=dict)
    kk_exclude_mode: str | None = None  # "ends" / "any" when the KK exclusion was on (None: off)


#: Lin-KK results shared by every service of the process (the Experiment view and the Compare view each own one):
#: key = SHA-256 of the exact arrays fitted + backend + its version + the fit parameters, so equal data is fitted once
#: and a re-imported or edited spectrum (other bytes) can never get an old result. Results are never modified.
_KK_SHARED = LRUMemo(256)


class EISAnalysisService:
    """Lin-KK and DRT for the spectra of a project, with caching."""

    def __init__(self, catalog: CatalogManager, backend: str = engine.ENGINE_NAME) -> None:
        self.catalog = catalog
        self.backend = backend
        self._lock = threading.RLock()
        self._arrays: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        self._points: dict[str, pd.DataFrame] = {}
        self._kk: dict[tuple, KKResult] = {}

    # ------------------------------------------------------------------ input / Lin-KK

    def arrays(self, spectrum_id: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Float64 ``(freq, z_re, z_im)`` of a spectrum, straight from ``get_eis_points``."""
        with self._lock:
            hit = self._arrays.get(spectrum_id)
        if hit is not None:
            return hit
        arr = engine.spectrum_arrays(self.points(spectrum_id))
        with self._lock:
            self._arrays[spectrum_id] = arr
        return arr

    def points(self, spectrum_id: str) -> pd.DataFrame:
        """The points of a spectrum (``catalog.get_eis_points``), read once per service and handed out as copies.

        Same lifetime as the arrays: ``invalidate`` forgets them (re-import, edit).
        """
        with self._lock:
            hit = self._points.get(spectrum_id)
        if hit is None:
            hit = self.catalog.get_eis_points(spectrum_id)
            with self._lock:
                self._points[spectrum_id] = hit
        return hit.copy()

    def invalidate(self, spectrum_id: str | None = None) -> None:
        """Forget memoised arrays / Lin-KK results (e.g. after a re-import)."""
        with self._lock:
            if spectrum_id is None:
                self._arrays.clear()
                self._points.clear()
                self._kk.clear()
            else:
                self._arrays.pop(spectrum_id, None)
                self._points.pop(spectrum_id, None)
                for key in [k for k in self._kk if k[0] == spectrum_id]:
                    del self._kk[key]

    def kk(self, spectrum_id: str, opts: KKOptions) -> KKResult:
        """Lin-KK of a spectrum (full arrays), memoised per options."""
        key = (spectrum_id, *opts.kk_key())
        with self._lock:
            hit = self._kk.get(key)
        if hit is not None:
            return hit
        f, z_re, z_im = self.arrays(spectrum_id)
        shared_key = (
            engine.arrays_digest(f, z_re, z_im),
            self.backend,
            engine.get_backend(self.backend).version,
            *opts.kk_key(),
        )
        res = _KK_SHARED.peek(shared_key)
        if res is None:
            res = engine.run_kk(
                f, z_re, z_im, backend=self.backend, c=opts.c, fit_type=opts.fit_type, c0_mode=opts.c0_mode
            )
            _KK_SHARED.put(shared_key, res)
        with self._lock:
            self._kk[key] = res
        return res

    def flagged(self, spectrum_id: str, opts: KKOptions) -> np.ndarray:
        """True where a point fails the KK threshold (|Re| or |Im| residual above it)."""
        return ~self.kk(spectrum_id, opts).pass_mask(opts.threshold_pct)

    def excluded(self, spectrum_id: str, opts: KKOptions) -> np.ndarray:
        """True where a point leaves the DRT input under ``opts`` (all False when the exclusion is off)."""
        flags = self.flagged(spectrum_id, opts)
        if not opts.exclude_flagged:
            return np.zeros(len(flags), dtype=bool)
        return exclusion_mask(flags, self.arrays(spectrum_id)[0], opts.exclude_mode)

    def points_for_plot(self, spectrum_id: str, opts: KKOptions):
        """``(points_df, hollow_mask, kk)`` for Nyquist/Bode: every point, with the hollow ones marked.

        Hollow = KK-flagged when the exclusion is off; = excluded from the DRT input when it is on (2026-12-02: excluded
        points are drawn hollow instead of being removed from the plots). Raises on a failed Lin-KK.
        """
        df = self.points(spectrum_id)
        kk = self.kk(spectrum_id, opts)
        flags = kk.flag_mask(opts.threshold_pct)
        if len(flags) != len(df):
            raise RuntimeError(f"Lin-KK length mismatch for {spectrum_id}: {len(flags)} != {len(df)}")
        if opts.exclude_flagged:
            return df, self.excluded(spectrum_id, opts), kk
        return df, flags, kk

    # ------------------------------------------------------------------ DRT

    def drt_input(self, spectrum_id: str, kk_opts: KKOptions) -> DRTInput:
        """Arrays fed to the DRT: all points, or without the excluded ones (``KKOptions.exclude_mode``) when excluding."""
        f, z_re, z_im = self.arrays(spectrum_id)
        n_total = len(f)
        if kk_opts.exclude_flagged:
            keep = ~self.excluded(spectrum_id, kk_opts)
            f, z_re, z_im = f[keep], z_re[keep], z_im[keep]
        return DRTInput(f, z_re, z_im, n_total, n_total - len(f), engine.arrays_digest(f, z_re, z_im))

    def _params(self, di: DRTInput, kk_opts: KKOptions, d_opts: DRTOptions, mode: str, lam: float | None) -> dict:
        params = {
            "v": HASH_VERSION,
            "method": d_opts.method,
            "data": di.digest,
            "c0_mode": kk_opts.c0_mode,
            "lambda_mode": mode,
            "engine": self.backend,
            "engine_version": engine.get_backend(self.backend).version,
        }
        if kk_opts.c0_mode == "auto":
            params["kk_c"] = round(float(kk_opts.c), 6)
            params["kk_fit_type"] = kk_opts.fit_type
        if mode == "manual":
            params["lambda"] = repr(float(lam))  # type: ignore[arg-type]
        else:
            params["n_lambdas"] = d_opts.n_lambdas
        return params

    def _one(
        self,
        spectrum_id: str,
        di: DRTInput,
        kk_opts: KKOptions,
        d_opts: DRTOptions,
        mode: str,
        lam: float | None,
        *,
        compute: bool,
    ) -> tuple[DRTResult | None, dict]:
        params = self._params(di, kk_opts, d_opts, mode, lam)
        h = engine.param_hash(params)
        hit = self.catalog.get_drt_result(spectrum_id, d_opts.method, h)
        if hit is not None or not compute:
            return hit, params
        res = engine.run_drt(
            di.f,
            di.z_re,
            di.z_im,
            backend=self.backend,
            c0_mode=kk_opts.c0_mode,
            kk_c=kk_opts.c,
            kk_fit_type=kk_opts.fit_type,
            method=d_opts.method,
            lambda_mode=mode,
            lam=lam,
            n_lambdas=d_opts.n_lambdas,
        )
        try:
            self.catalog.save_drt_result(
                spectrum_id,
                h,
                res,
                params_json=json.dumps(params, sort_keys=True),
                kk_threshold_pct=kk_opts.threshold_pct if kk_opts.exclude_flagged else None,
                excluded_count=di.excluded_count,
            )
        except Exception:
            logger.exception("Could not cache DRT result for %s", spectrum_id)
        return res, params

    def drt(
        self,
        spectrum_ids: list[str],
        kk_opts: KKOptions,
        d_opts: DRTOptions,
        *,
        compute: bool = True,
        progress: Callable[[int, int, str], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, DRTEntry]:
        """DRT of the given spectra. With ``compute=False`` only cached results are returned.

        Spectra that are not (fully) cached are simply absent from the returned dict when
        ``compute`` is False. Errors of one spectrum are raised after the others were processed.

        ``progress(done, total, phase)`` is called after each spectrum (computed or read from the cache): ``done`` of
        ``total`` spectra of the current pass; ``phase`` is "" for the first (or only) pass and "common λ" for the
        recomputation at the shared lambda. ``should_cancel()`` is polled before each spectrum; when it returns True the
        call raises ``DRTCancelled`` (spectra finished so far stay in the cache).
        """
        if d_opts.lambda_mode not in LAMBDA_MODES:
            raise ValueError(f"Unknown lambda mode {d_opts.lambda_mode!r}")
        inputs = {sid: self.drt_input(sid, kk_opts) for sid in spectrum_ids}
        thr = kk_opts.threshold_pct if kk_opts.exclude_flagged else None
        mode = kk_opts.exclude_mode if kk_opts.exclude_flagged else None
        out: dict[str, DRTEntry] = {}
        errors: list[str] = []
        two_passes = d_opts.lambda_mode != "manual" and d_opts.same_lambda and len(spectrum_ids) > 1
        total = len(inputs)
        done = 0
        phase_now = ""

        def _before() -> None:
            if should_cancel is not None and should_cancel():
                raise DRTCancelled(done, total, phase_now)

        def _after(phase: str) -> None:
            nonlocal done
            done += 1
            if progress is not None:
                progress(done, total, phase)

        if d_opts.lambda_mode == "manual":
            if d_opts.lam is None or not d_opts.lam > 0:
                raise ValueError("Manual lambda needs a positive value.")
            for sid, di in inputs.items():
                _before()
                try:
                    res, params = self._one(sid, di, kk_opts, d_opts, "manual", d_opts.lam, compute=compute)
                except ValueError as exc:
                    errors.append(f"{sid}: {exc}")
                    continue
                finally:
                    _after("")
                if res is not None:
                    out[sid] = DRTEntry(res, None, di.excluded_count, di.n_total, thr, params, mode)
        else:
            searched: dict[str, tuple[DRTResult, dict]] = {}
            for sid, di in inputs.items():
                _before()
                try:
                    res, params = self._one(sid, di, kk_opts, d_opts, d_opts.lambda_mode, None, compute=compute)
                except ValueError as exc:
                    errors.append(f"{sid}: {exc}")
                    continue
                finally:
                    _after("")
                if res is not None:
                    searched[sid] = (res, params)
            use_common = two_passes
            if use_common and len(searched) == len(inputs):
                done = 0
                phase_now = "common λ"
                found = [r.lam for r, _ in searched.values() if r.lambda_found] or [r.lam for r, _ in searched.values()]
                lam_common = float(statistics.median(found))
                for sid, di in inputs.items():
                    _before()
                    res, params = self._one(sid, di, kk_opts, d_opts, "manual", lam_common, compute=compute)
                    _after("common λ")
                    if res is not None:
                        out[sid] = DRTEntry(res, searched[sid][0], di.excluded_count, di.n_total, thr, params, mode)
            elif not use_common:
                for sid, (res, params) in searched.items():
                    di = inputs[sid]
                    out[sid] = DRTEntry(res, res, di.excluded_count, di.n_total, thr, params, mode)
        if errors and compute:
            raise ValueError("; ".join(errors))
        return out
