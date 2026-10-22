"""Kabal-owned interface for impedance-spectrum validation (Lin-KK) and DRT.

The UI and storage layers only talk to ``run_kk`` and ``run_drt`` here. The numerical work is done
by a *backend*; the only backend shipped is ``"native"`` (``lin_kk.py`` and ``drt.py``, written
from the original papers). Other backends can be registered with ``register_backend``.

Input always comes from ``CatalogManager.get_eis_points`` via ``spectrum_arrays`` so that every
analysis (and every test) sees the identical float64 arrays.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol

import numpy as np
import pandas as pd

from kabal.core.analysis import drt as _drt
from kabal.core.analysis import lin_kk as _kk
from kabal.core.analysis.drt import DRTResult
from kabal.core.analysis.lin_kk import KKResult

ENGINE_NAME = "native"
ENGINE_VERSION = "1.3"  # 1.3: GCV + tolerance (10 %) is the default; 1.2: lambda grid 1e-10..1e2 (49 values), GCV + tolerance; 1.1: exact NNLS solver

KK_THRESHOLD_CHOICES = (0.5, 1.0, 2.0, 5.0)
DEFAULT_KK_THRESHOLD_PCT = 1.0


class EISEngine(Protocol):
    """Backend interface."""

    name: str
    version: str

    def run_kk(self, f: np.ndarray, z_re: np.ndarray, z_im: np.ndarray, **kwargs: Any) -> KKResult:
        """Lin-KK test."""

    def run_drt(self, f: np.ndarray, z_re: np.ndarray, z_im: np.ndarray, **kwargs: Any) -> DRTResult:
        """Distribution of relaxation times."""


class NativeEngine:
    """Backend built on ``lin_kk.py`` and ``drt.py``."""

    name = ENGINE_NAME
    version = ENGINE_VERSION

    def run_kk(self, f: np.ndarray, z_re: np.ndarray, z_im: np.ndarray, **kwargs: Any) -> KKResult:
        """Lin-KK test (see ``lin_kk.run_lin_kk``)."""
        return _kk.run_lin_kk(f, z_re, z_im, **kwargs)

    def run_drt(self, f: np.ndarray, z_re: np.ndarray, z_im: np.ndarray, **kwargs: Any) -> DRTResult:
        """DRT (see ``drt.run_drt``)."""
        return _drt.run_drt(f, z_re, z_im, **kwargs)


_BACKENDS: dict[str, EISEngine] = {ENGINE_NAME: NativeEngine()}


def register_backend(backend: EISEngine) -> None:
    """Register an additional backend under ``backend.name``."""
    _BACKENDS[backend.name] = backend


def get_backend(name: str = ENGINE_NAME) -> EISEngine:
    """Return a registered backend or raise a clear error."""
    try:
        return _BACKENDS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown EIS backend {name!r}; available: {sorted(_BACKENDS)}") from exc


def spectrum_arrays(points: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Float64 ``(freq_Hz, z_re_Ohm, z_im_Ohm)`` from a ``get_eis_points`` frame (z_im < 0 capacitive)."""
    return (
        points["freq_Hz"].to_numpy(dtype=np.float64),
        points["z_re_Ohm"].to_numpy(dtype=np.float64),
        points["z_im_Ohm"].to_numpy(dtype=np.float64),
    )


def run_kk(
    f: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    *,
    backend: str = ENGINE_NAME,
    **kwargs: Any,
) -> KKResult:
    """Run the Lin-KK test with the chosen backend (defaults: c=0.85, complex, C0 Auto)."""
    be = get_backend(backend)
    res = be.run_kk(f, z_re, z_im, **kwargs)
    res.engine, res.engine_version = be.name, be.version
    return res


def run_drt(
    f: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    *,
    backend: str = ENGINE_NAME,
    c0_mode: str = "auto",
    c0_used: bool | None = None,
    c0_info: dict[str, Any] | None = None,
    kk_c: float = _kk.DEFAULT_C,
    kk_fit_type: str = "complex",
    **kwargs: Any,
) -> DRTResult:
    """Run the DRT with the chosen backend.

    The series-C0 decision is shared with Lin-KK: pass the resolved ``c0_used`` (and ``c0_info``)
    from a ``KKResult`` to avoid recomputing, otherwise it is resolved here from ``c0_mode``.
    """
    be = get_backend(backend)
    if c0_used is None:
        if c0_mode == "auto":
            kk = be.run_kk(f, z_re, z_im, c=kk_c, fit_type=kk_fit_type, c0_mode="auto")
            c0_used, c0_info = kk.c0_used, kk.c0_info
        else:
            c0_used = c0_mode == "on"
    res = be.run_drt(f, z_re, z_im, c0_used=bool(c0_used), c0_mode=c0_mode, c0_info=c0_info, **kwargs)
    res.engine, res.engine_version = be.name, be.version
    return res


def exclusion_mask(kk: KKResult, threshold_pct: float) -> np.ndarray:
    """Boolean mask of points that pass the KK threshold (True = keep)."""
    return kk.pass_mask(threshold_pct)


def param_hash(params: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON of ``params`` (sorted keys, floats via repr)."""
    blob = json.dumps(params, sort_keys=True, separators=(",", ":"), default=_json_default)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def arrays_digest(f: np.ndarray, z_re: np.ndarray, z_im: np.ndarray) -> str:
    """SHA-256 of the input arrays (so a cache entry is tied to the exact data analysed)."""
    h = hashlib.sha256()
    for arr in (f, z_re, z_im):
        h.update(np.ascontiguousarray(arr, dtype=np.float64).tobytes())
    return h.hexdigest()


def _json_default(obj: Any) -> Any:
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"Not JSON serialisable: {type(obj)!r}")
