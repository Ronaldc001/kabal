"""Technique tags of Library entries (Phase 11b): which techniques an experiment / sample has data for, and the Library filter.

Pure logic (no Panel, no DuckDB). Dataset techniques are stored as the detectors wrote them (``cycling``, ``cv``, ``eis``, ``ocv``,
``peis``, ``unknown``, ...); the tags shown to the user are GCPL / EIS / CV / OCV / XRD.
"""

from __future__ import annotations

from collections.abc import Iterable

#: Canonical keys, in the order tags are shown.
TECHNIQUE_ORDER = ("cycling", "eis", "cv", "ocv", "xrd")
#: Tag text of each key.
TECHNIQUE_TAG = {"cycling": "GCPL", "eis": "EIS", "cv": "CV", "ocv": "OCV", "xrd": "XRD"}
#: Entries the Technique dropdown can offer (multi-select; nothing selected = All). The dropdown shows only the ones the project has
#: (see :func:`filter_options`).
FILTER_OPTIONS = {"GCPL/MB": "cycling", "EIS": "eis", "CV": "cv", "OCV": "ocv", "XRD": "xrd"}

_ALIASES = {
    "cycling": "cycling", "mb": "cycling", "gcpl": "cycling", "cyc": "cycling", "galvanostatic": "cycling",
    "eis": "eis", "peis": "eis", "geis": "eis",
    "cv": "cv", "ocv": "ocv", "xrd": "xrd",
}  # fmt: skip


def normalize_technique(raw: str | None) -> str | None:
    """Canonical key of a stored technique, or ``None`` for ``unknown`` / ``undecoded`` / empty."""
    return _ALIASES.get((raw or "").strip().lower())


def technique_keys(raw_techniques: Iterable[str | None], has_xrd: bool = False) -> list[str]:
    """Canonical keys (in ``TECHNIQUE_ORDER``) for the stored techniques of an entry's datasets, plus ``xrd`` when it has XRD scans."""
    found = {k for k in (normalize_technique(t) for t in raw_techniques) if k}
    if has_xrd:
        found.add("xrd")
    return [k for k in TECHNIQUE_ORDER if k in found]


def filter_options(inventory: dict[str, set[str]]) -> dict[str, str]:
    """``{label: key}`` of the Technique dropdown, derived from the techniques present in the project.

    ``inventory`` maps a canonical key to the raw technique strings stored for it (``{"cycling": {"cycling"}, "eis": {"peis"}}``). Only
    the techniques the project has are offered, in ``TECHNIQUE_ORDER``; impedance is named as it was measured (PEIS / GEIS, else EIS).
    """
    out: dict[str, str] = {}
    for key in TECHNIQUE_ORDER:
        raws = {r.lower() for r in inventory.get(key, set())}
        if key not in inventory:
            continue
        if key == "eis":
            label = "PEIS" if raws == {"peis"} else ("GEIS" if raws == {"geis"} else "EIS")
        else:
            label = next(lbl for lbl, k in FILTER_OPTIONS.items() if k == key)
        out[label] = key
    return out


def tag_labels(keys: Iterable[str]) -> list[str]:
    return [TECHNIQUE_TAG[k] for k in keys if k in TECHNIQUE_TAG]


def passes_filter(keys: Iterable[str], selected: Iterable[str]) -> bool:
    """True when nothing is selected (All) or the entry has at least one of the selected techniques."""
    wanted = {s for s in selected if s}
    if not wanted:
        return True
    return bool(wanted & set(keys))


__all__ = [
    "FILTER_OPTIONS", "TECHNIQUE_ORDER", "TECHNIQUE_TAG", "filter_options", "normalize_technique", "passes_filter", "tag_labels", "technique_keys",
]  # fmt: skip
