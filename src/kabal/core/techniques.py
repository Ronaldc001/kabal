"""Technique tags of Library entries (Phase 11b): which techniques an experiment / sample has data for, and the Library filter.

Pure logic (no Panel, no DuckDB). Dataset techniques are stored as the detectors wrote them (``cycling``, ``cv``, ``eis``, ``ocv``,
``peis``, ``unknown``, ...); the tags shown to the user are GCPL / EIS / CV / OCV / XRD / XPS (XPS: Phase 14a).
"""

from __future__ import annotations

from collections.abc import Iterable

#: Canonical keys, in the order tags are shown.
TECHNIQUE_ORDER = ("cycling", "eis", "cv", "ocv", "xrd", "xps")
#: Tag text of each key.
TECHNIQUE_TAG = {"cycling": "GCPL", "eis": "EIS", "cv": "CV", "ocv": "OCV", "xrd": "XRD", "xps": "XPS"}
#: Entries the Technique dropdown can offer (multi-select; nothing selected = All). The dropdown shows only the ones the project has
#: (see :func:`filter_options`).
FILTER_OPTIONS = {"GCPL/MB": "cycling", "EIS": "eis", "CV": "cv", "OCV": "ocv", "XRD": "xrd", "XPS": "xps"}

#: EC-Lab technique tags (the ``TECH`` of an ``_NN_TECH[_Cnn]`` file-name suffix) and the technique each one is stored as. This is the
#: ONE table the parsers, the detector, the linking and the storage queries share (Phase 12a). ``CA`` keeps the mapping the .mpr parser
#: had before 12a (open question Q8 of docs/phase_12_rate_capability_design.md).
EC_LAB_TECHNIQUE_TAGS: dict[str, str] = {
    "MB": "cycling", "BCD": "cycling", "GCPL": "cycling",
    **{f"GCPL{i}": "cycling" for i in range(2, 8)},
    "CYC": "cycling", "CYCLING": "cycling", "CP": "cycling", "CA": "cycling",
    "PEIS": "peis", "GEIS": "peis", "EIS": "peis",
    "OCV": "ocv", "WAIT": "ocv",
    "CV": "cv",
}  # fmt: skip
#: Tags that may also end a file name WITHOUT a step number, followed by capital letters only (``_PEISFINAL``): impedance tags only,
#: never OCV: a trailing ``_OCV`` in an XRD file name is the pristine STATE (core.filename_tokens.state_word).
EC_LAB_UNNUMBERED_TAGS = ("PEIS", "GEIS")

#: Stored technique strings that mean galvanostatic cycling (lower case: older projects stored the tag itself, e.g. ``mb``, ``bcd``).
CYCLING_TECHNIQUES: tuple[str, ...] = tuple(
    sorted({"cycling", "galvanostatic", *(t.lower() for t, k in EC_LAB_TECHNIQUE_TAGS.items() if k == "cycling")})
)


def technique_from_tag(tag: str | None) -> str | None:
    """Stored technique (``cycling`` / ``peis`` / ``ocv`` / ``cv``) of an EC-Lab tag (``BCD`` -> ``cycling``), or ``None`` if unknown."""
    return EC_LAB_TECHNIQUE_TAGS.get((tag or "").strip().upper())


def is_cycling(raw: str | None) -> bool:
    """True for every stored spelling of galvanostatic cycling (``cycling``, ``mb``, ``bcd``, ``gcpl3`` ...)."""
    return (raw or "").strip().lower() in CYCLING_TECHNIQUES


def cycling_sql_list() -> str:
    """``'bcd', 'ca', ...`` for an SQL ``IN (...)`` over stored techniques (constant strings only, no user input)."""
    return ", ".join(f"'{t}'" for t in CYCLING_TECHNIQUES)


_ALIASES = {
    **{t: "cycling" for t in CYCLING_TECHNIQUES},
    "eis": "eis", "peis": "eis", "geis": "eis",
    "cv": "cv", "ocv": "ocv", "wait": "ocv", "xrd": "xrd", "xps": "xps",
}  # fmt: skip


def normalize_technique(raw: str | None) -> str | None:
    """Canonical key of a stored technique, or ``None`` for ``unknown`` / ``undecoded`` / empty."""
    return _ALIASES.get((raw or "").strip().lower())


def technique_keys(raw_techniques: Iterable[str | None], has_xrd: bool = False, has_xps: bool = False) -> list[str]:
    """Canonical keys (in ``TECHNIQUE_ORDER``) for the stored techniques of an entry's datasets, plus ``xrd`` / ``xps`` when it has
    XRD scans / XPS acquisitions."""
    found = {k for k in (normalize_technique(t) for t in raw_techniques) if k}
    if has_xrd:
        found.add("xrd")
    if has_xps:
        found.add("xps")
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
    "CYCLING_TECHNIQUES", "EC_LAB_TECHNIQUE_TAGS", "EC_LAB_UNNUMBERED_TAGS", "FILTER_OPTIONS", "TECHNIQUE_ORDER", "TECHNIQUE_TAG",
    "cycling_sql_list", "filter_options", "is_cycling", "normalize_technique", "passes_filter", "tag_labels", "technique_from_tag",
    "technique_keys",
]  # fmt: skip
