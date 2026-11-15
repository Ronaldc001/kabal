"""Golden snapshots of the real ZQ6, T02 and XCL08 experiments for the Phase 9d.1 performance work.

Every performance step must leave these results IDENTICAL: active masks, cycle summaries, prepared series and the
data of every figure the Experiment and Compare views build (compared through the SHA-256 of each array and of the
whole figure JSON; on a mismatch the first differing trace / field is named). The snapshots are written from the real
data, so they live in ``tests/_golden_local`` (git-ignored: real experimental data is never committed).
Write them with ``KABAL_GOLDEN=write``; without that the tests compare against the stored files and skip when absent.
``KABAL_GOLDEN_DIR`` points both at another folder (e.g. to write candidate snapshots and compare them with the stored ones first).
"""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

GOLDEN_DIR = Path(__file__).parent / "_golden_local"
DATA_DIR = Path(__file__).parent / "data"
LOCAL_MPR_DIR = DATA_DIR / "local_mpr"
FOLDERS = {"ZQ6": "1-3M V2S3 Li2S", "T02": "1-8M V2S3 Li2S", "XCL08": ""}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:20]


def canon(obj: Any) -> Any:
    """JSON-able exact fingerprint of numbers, arrays, frames and dataclasses (arrays by SHA-256 of their bytes)."""
    if isinstance(obj, np.ndarray):
        a = np.ascontiguousarray(obj)
        if a.dtype == object:
            return {"obj_array": [canon(x) for x in a.tolist()]}
        return {"nd": [str(a.dtype), list(a.shape), sha(a.tobytes())]}
    if isinstance(obj, pd.DataFrame):
        return {"df": {str(c): canon(obj[c].to_numpy()) for c in obj.columns}, "index": canon(obj.index.to_numpy())}
    if isinstance(obj, pd.Series):
        return canon(obj.to_numpy())
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: canon(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, dict):
        return {str(k): canon(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [canon(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        return repr(float(obj))
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if obj is None or isinstance(obj, (str, int, bool)):
        return obj
    return repr(obj)


def figure_canon(fig: Any) -> dict[str, Any]:
    """Fingerprint of a Plotly figure: the SHA of its whole JSON plus one entry per trace and per layout section."""
    if fig is None:
        return {"none": True}
    text = fig.to_json()
    traces = []
    for tr in fig.data:
        d = tr.to_plotly_json()
        traces.append(
            {k: (canon(v) if isinstance(v, (np.ndarray, list, tuple)) else repr(v)) for k, v in sorted(d.items())}
        )
    layout = json.loads(fig.layout.to_json())
    return {
        "json": sha(text.encode()),
        "n_traces": len(fig.data),
        "traces": traces,
        "layout": {k: sha(json.dumps(v, sort_keys=True).encode()) for k, v in layout.items()},
    }


def diff(a: Any, b: Any, path: str = "") -> list[str]:
    """Differences between two fingerprints (first few, with the path to them)."""
    out: list[str] = []
    if type(a) is not type(b):
        return [f"{path}: type {type(a).__name__} vs {type(b).__name__}"]
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: only in {'golden' if k in a else 'current'}")
            else:
                out += diff(a[k], b[k], f"{path}/{k}")
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} vs {len(b)}")
        for i, (x, y) in enumerate(zip(a, b, strict=False)):
            out += diff(x, y, f"{path}[{i}]")
    elif a != b:
        out.append(f"{path}: {a!r} vs {b!r}")
    return out[:400]


def without_json_text_hash(obj: Any) -> Any:
    """``obj`` without the SHA of whole-figure JSON texts: it depends on the key order of the layout (a figure copy, as the
    figure cache hands out, appends explicitly emptied sections at the end), while every trace and every layout section is
    compared one by one (``traces``, ``layout``), which covers all the content of the figure."""
    if isinstance(obj, dict):
        return {k: without_json_text_hash(v) for k, v in obj.items() if not (k == "json" and isinstance(v, str))}
    if isinstance(obj, list):
        return [without_json_text_hash(v) for v in obj]
    return obj


def golden_dir() -> Path:
    """Where the snapshots are read and written: ``KABAL_GOLDEN_DIR`` when set, else ``tests/_golden_local``."""
    env = os.environ.get("KABAL_GOLDEN_DIR")
    return Path(env) if env else GOLDEN_DIR


def golden_path(name: str) -> Path:
    return golden_dir() / f"{name}.json.gz"


def check(name: str, current: dict[str, Any]) -> None:
    """Write (``KABAL_GOLDEN=write``) or compare the fingerprint of scenario ``name``."""
    import pytest

    current = json.loads(json.dumps(current))
    path = golden_path(name)
    if os.environ.get("KABAL_GOLDEN") == "write":
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(current, f)
        return
    if not path.exists():
        pytest.skip(f"golden snapshot {path.name} not written (KABAL_GOLDEN=write)")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        golden = json.load(f)
    problems = diff(without_json_text_hash(golden), without_json_text_hash(current))
    assert not problems, f"{name}: results changed against the golden snapshot:\n" + "\n".join(problems)
