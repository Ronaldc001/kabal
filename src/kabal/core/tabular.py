"""One writer for the plain-text tables Kabal exports (plot source data and the like).

Why this exists: a numpy float is a ``float`` subclass, and ``repr(np.float64(4.0))`` is ``'np.float64(4.0)'`` with numpy 2, so a
table written with ``repr`` could not be read by Origin. Every cell goes through :func:`cell` (a plain Python number at full
precision, an empty cell for NaN / inf / None) and every header through :func:`plain_header` (no ``_2`` / ``^{3-}`` markup).
"""

from __future__ import annotations

import csv
import html
import io
import math
import re
from collections.abc import Iterable, Sequence
from typing import Any

_TAG = re.compile(r"<[^>]+>")
_SUP_TAG = re.compile(r"<sup>(.*?)</sup>", re.IGNORECASE | re.DOTALL)
_SUB_TAG = re.compile(r"<sub>(.*?)</sub>", re.IGNORECASE | re.DOTALL)
_BRACED = re.compile(r"[_^]\{([^{}]*)\}")
# a subscript digit run after a letter or a closing bracket: Li_2P -> Li2P, P_2S_5 -> P2S5
_SUB_DIGITS = re.compile(r"(?<=[A-Za-z\)\]])_(\d+)")
_SUP_TOKEN = re.compile(r"\^([+\-−]?\w*[+\-−]?)")
_UNIT = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")


def plain_header(text: Any) -> str:
    """A header as plain text: ``Li_2P-P_2S_5`` -> ``Li2P-P2S5``, ``Fe^{3+}`` -> ``Fe3+``, ``mAh g<sup>-1</sup>`` -> ``mAh g-1``."""
    t = _SUP_TAG.sub(lambda m: m.group(1), str(text if text is not None else ""))
    t = _SUB_TAG.sub(lambda m: m.group(1), t)
    t = html.unescape(_TAG.sub("", t))
    t = _BRACED.sub(lambda m: m.group(1), t)
    t = _SUB_DIGITS.sub(lambda m: m.group(1), t)
    t = _SUP_TOKEN.sub(lambda m: m.group(1), t)
    return " ".join(t.split())


def split_unit(title: Any) -> tuple[str, str]:
    """``("Capacity", "mAh g-1")`` from ``"Capacity (mAh g<sup>-1</sup>)"`` (the plain title and an empty unit when there is none)."""
    t = plain_header(title)
    m = _UNIT.match(t)
    return (m.group(1), m.group(2)) if m else (t, "")


def cell(v: Any) -> Any:
    """A table cell as a plain Python value: numpy scalars become ``float`` / ``int`` / ``bool``, NaN / inf / None become ``""``."""
    if v is None:
        return ""
    if hasattr(v, "item") and not isinstance(v, (str, bytes)) and getattr(v, "shape", None) == ():
        v = v.item()  # a numpy scalar (0-d array): a plain Python scalar
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        f = float(v)
        return repr(f) if math.isfinite(f) else ""
    return v


def csv_table(
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    metadata: Sequence[str] = (),
    origin: Sequence[Sequence[str]] | None = None,
) -> str:
    """CSV text: optional ``#`` metadata lines, optional Origin header rows (Long Name / Units / Comments), then ``columns`` and ``rows``.

    ``origin`` is the extra header rows written *instead of* a single column row (the first one plays the role of ``columns``)."""
    buf = io.StringIO()
    for line in metadata:
        buf.write(f"# {line}\n")
    w = csv.writer(buf, lineterminator="\n")
    if origin:
        for r in origin:
            w.writerow(list(r))
    else:
        w.writerow(list(columns))
    for r in rows:
        w.writerow([cell(v) for v in r])
    return buf.getvalue()


__all__ = ["cell", "csv_table", "plain_header", "split_unit"]
