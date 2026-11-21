"""Named analyses of an XPS sample (the user's request of 2026-11-21; schema v20).

A sample entry can hold several named analyses. Each one is a complete set of analysis choices: the energy calibration (and its one
level of undo), the background of every region (method and range), the peak models (components, constraints, chemical-state names)
and their results, the lines included in the quantification, and the depth-profile choices (template cycle, per-cycle calibration,
profile fits). The sample's identity (name, batch, state, potential, files, region copies) and the project tables (RSFs, chemical-state
names, doublets, presets) are shared by every analysis.

Storage model (pure dicts, no storage import):

* the **working state** (``calibration_json`` and the :data:`ANALYSIS_KEYS` of ``meta["sample"]``, where every earlier phase stores
  them) is always the **active** analysis: the card edits it as before;
* ``meta["sample"]["analyses"]`` = ``{"items": [{"id", "name", "state"}], "active": id, "primary": id}``; the ``state`` of the active
  item is NOT read (the working state is the truth); every other item's ``state`` is its snapshot
  ``{"calibration": {...}, <analysis key>: value, ...}``;
* one analysis is **primary** (★): Compare and the Dashboard use it unless a panel names another one (:func:`resolve`).

A sample without ``analyses`` has one, :data:`DEFAULT_NAME`, which is the working state (the v20 migration writes it explicitly).
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any

#: the keys of ``meta["sample"]`` that belong to an analysis (everything else in ``meta["sample"]`` is the sample's)
ANALYSIS_KEYS = (
    "backgrounds", "fits", "quant_excluded", "calibration_previous", "calibration_skipped", "template_cycle", "profile_calibration",
    "profile_fits", "region_choice",  # 2026-11-22: the copy of each line in use belongs to the analysis
)  # fmt: skip
DEFAULT_NAME = "Default"
FIRST_ID = "A1"
NAME_MAX_LEN = 60
#: a projection selector: the primary analysis of each sample
PRIMARY = "__primary__"


class AnalysisError(ValueError):
    """An invalid request on the analyses (the message is for the user)."""


@dataclass(frozen=True)
class AnalysisInfo:
    analysis_id: str
    name: str
    active: bool
    primary: bool


def empty_state() -> dict[str, Any]:
    """A new analysis: as measured (no calibration), default backgrounds, no fits, every line included."""
    return {"calibration": {"reference": "none"}}


def registry(sample: dict[str, Any]) -> dict[str, Any]:
    """The analyses of a sample (a deep copy; :data:`DEFAULT_NAME` when it has none stored), always with a valid active / primary."""
    raw = sample.get("analyses") if isinstance(sample, dict) else None
    items = [dict(i) for i in (raw or {}).get("items") or [] if isinstance(i, dict) and i.get("id") and i.get("name")]
    if not items:
        return {"items": [{"id": FIRST_ID, "name": DEFAULT_NAME, "state": None}], "active": FIRST_ID, "primary": FIRST_ID}
    ids = [i["id"] for i in items]
    active = raw.get("active") if raw.get("active") in ids else ids[0]
    primary = raw.get("primary") if raw.get("primary") in ids else active
    return {"items": copy.deepcopy(items), "active": active, "primary": primary}


def infos(sample: dict[str, Any]) -> list[AnalysisInfo]:
    reg = registry(sample)
    return [AnalysisInfo(i["id"], i["name"], i["id"] == reg["active"], i["id"] == reg["primary"]) for i in reg["items"]]


def working_state(sample: dict[str, Any], calibration: dict[str, Any] | None) -> dict[str, Any]:
    """The state of the active analysis, read from the working fields."""
    state = {"calibration": copy.deepcopy(calibration) if calibration else {"reference": "none"}}
    for k in ANALYSIS_KEYS:
        if k in sample:
            state[k] = copy.deepcopy(sample[k])
    return state


def state_of(sample: dict[str, Any], calibration: dict[str, Any] | None, analysis_id: str) -> dict[str, Any]:
    """The state of any analysis (the working fields for the active one)."""
    reg = registry(sample)
    if analysis_id == reg["active"]:
        return working_state(sample, calibration)
    item = _item(reg, analysis_id)
    return copy.deepcopy(item.get("state") or empty_state())


def apply_state(sample: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(sample settings, calibration)`` with ``state`` as the working fields (the other sample settings are kept)."""
    out = {k: v for k, v in sample.items() if k not in ANALYSIS_KEYS}
    for k in ANALYSIS_KEYS:
        if k in state:
            out[k] = copy.deepcopy(state[k])
    cal = state.get("calibration")
    return out, copy.deepcopy(cal) if isinstance(cal, dict) else {"reference": "none"}


def _item(reg: dict[str, Any], analysis_id: str) -> dict[str, Any]:
    item = next((i for i in reg["items"] if i["id"] == analysis_id), None)
    if item is None:
        raise AnalysisError(f"This sample has no analysis {analysis_id}.")
    return item


def clean_name(name: str, reg: dict[str, Any], keep_id: str | None = None) -> str:
    """A valid, unique (case and spacing ignored) analysis name."""
    text = " ".join(str(name or "").split())
    if not text:
        raise AnalysisError("Type a name for the analysis.")
    if len(text) > NAME_MAX_LEN:
        raise AnalysisError(f"The analysis name is too long (at most {NAME_MAX_LEN} characters).")
    if any(i["name"].casefold() == text.casefold() and i["id"] != keep_id for i in reg["items"]):
        raise AnalysisError(f"This sample already has an analysis named “{text}”.")
    return text


def unique_name(base: str, reg: dict[str, Any]) -> str:
    names = {i["name"].casefold() for i in reg["items"]}
    if base.casefold() not in names:
        return base
    n = 2
    while f"{base} {n}".casefold() in names:
        n += 1
    return f"{base} {n}"


def _new_id(reg: dict[str, Any]) -> str:
    nums = [int(i["id"][1:]) for i in reg["items"] if i["id"][:1] == "A" and i["id"][1:].isdigit()]
    return f"A{max(nums, default=0) + 1}"


def switch(sample: dict[str, Any], calibration: dict[str, Any] | None, target: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Make ``target`` the active analysis: the working fields are saved into the analysis that was active and replaced by the target's
    state. Returns ``(sample settings, calibration)`` to store."""
    reg = registry(sample)
    _item(reg, target)
    if target == reg["active"]:
        return {**sample, "analyses": reg}, copy.deepcopy(calibration) if calibration else {"reference": "none"}
    _item(reg, reg["active"])["state"] = working_state(sample, calibration)
    new_state = copy.deepcopy(_item(reg, target).get("state") or empty_state())
    _item(reg, target)["state"] = None
    reg["active"] = target
    out, cal = apply_state(sample, new_state)
    out["analyses"] = reg
    return out, cal


def add(
    sample: dict[str, Any], calibration: dict[str, Any] | None, name: str, copy_from: str | None = None
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """A new analysis named ``name`` (empty, or a copy of ``copy_from``), made active. Returns ``(sample, calibration, new id)``."""
    reg = registry(sample)
    text = clean_name(name, reg)
    state = state_of(sample, calibration, copy_from) if copy_from else empty_state()
    new_id = _new_id(reg)
    reg["items"].append({"id": new_id, "name": text, "state": state})
    out, cal = switch({**sample, "analyses": reg}, calibration, new_id)
    return out, cal, new_id


def duplicate(sample: dict[str, Any], calibration: dict[str, Any] | None, source: str, name: str | None = None) -> tuple[dict[str, Any], dict[str, Any], str]:
    """A copy of ``source`` (independent: a deep copy), made active; named “<source> (copy)” unless ``name`` is given."""
    reg = registry(sample)
    base = _item(reg, source)["name"]
    return add(sample, calibration, name if name else unique_name(f"{base} (copy)", reg), copy_from=source)


def adopt(
    sample: dict[str, Any], other: dict[str, Any], other_calibration: dict[str, Any] | None, other_name: str
) -> tuple[dict[str, Any], list[str]]:
    """The analyses of another sample entry merged into this one (Regroup, 2026-11-21): each is added as a new analysis named
    “<name> (from <other_name>)” (made unique) with its full state (the other entry's active one from its working fields); this entry's
    active and primary analyses do not change. Returns ``(sample, the names given)``."""
    reg = registry(sample)
    theirs = registry(other)
    names = []
    for item in theirs["items"]:
        state = state_of(other, other_calibration, item["id"])
        name = unique_name(clean_text(f"{item['name']} (from {other_name})"), reg)
        reg["items"].append({"id": _new_id(reg), "name": name, "state": state})
        names.append(name)
    return {**sample, "analyses": reg}, names


def clean_text(text: str) -> str:
    """Whitespace collapsed, at most :data:`NAME_MAX_LEN` characters (a longer merged name is cut)."""
    return " ".join(str(text).split())[: NAME_MAX_LEN - 3].strip()


def rename(sample: dict[str, Any], analysis_id: str, name: str) -> dict[str, Any]:
    reg = registry(sample)
    _item(reg, analysis_id)["name"] = clean_name(name, reg, keep_id=analysis_id)
    return {**sample, "analyses": reg}


def set_primary(sample: dict[str, Any], analysis_id: str) -> dict[str, Any]:
    reg = registry(sample)
    _item(reg, analysis_id)
    reg["primary"] = analysis_id
    return {**sample, "analyses": reg}


def delete(sample: dict[str, Any], calibration: dict[str, Any] | None, analysis_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Remove an analysis (never the last one). Deleting the active one opens the primary (or the first other); deleting the primary
    makes the analysis then active primary."""
    reg = registry(sample)
    _item(reg, analysis_id)
    if len(reg["items"]) == 1:
        raise AnalysisError("A sample keeps at least one analysis.")
    out, cal = {**sample, "analyses": reg}, copy.deepcopy(calibration) if calibration else {"reference": "none"}
    if analysis_id == reg["active"]:
        nxt = reg["primary"] if reg["primary"] != analysis_id else next(i["id"] for i in reg["items"] if i["id"] != analysis_id)
        out, cal = switch(out, calibration, nxt)
        reg = out["analyses"]
    reg["items"] = [i for i in reg["items"] if i["id"] != analysis_id]
    if reg["primary"] == analysis_id:
        reg["primary"] = reg["active"]
    out["analyses"] = reg
    return out, cal


def resolve(sample: dict[str, Any], selector: str | None) -> str:
    """The analysis a selector names: :data:`PRIMARY` (or None) = the primary; ``id:<id>`` = that id; otherwise a name (case and
    spacing ignored). An unknown name falls back to the primary (:func:`resolve_exact` says whether it matched)."""
    reg = registry(sample)
    return resolve_exact(sample, selector) or reg["primary"]


def resolve_exact(sample: dict[str, Any], selector: str | None) -> str | None:
    reg = registry(sample)
    if selector in (None, "", PRIMARY):
        return reg["primary"]
    if selector.startswith("id:"):
        aid = selector[3:]
        return aid if any(i["id"] == aid for i in reg["items"]) else None
    key = " ".join(selector.split()).casefold()
    return next((i["id"] for i in reg["items"] if i["name"].casefold() == key), None)


def project(sample: dict[str, Any], calibration: dict[str, Any] | None, analysis_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(sample settings, calibration)`` as if ``analysis_id`` were active (read only; the registry is unchanged)."""
    reg = registry(sample)
    if analysis_id == reg["active"]:
        return sample, copy.deepcopy(calibration) if calibration else {"reference": "none"}
    out, cal = apply_state(sample, state_of(sample, calibration, analysis_id))
    out["analyses"] = sample.get("analyses", reg)
    return out, cal


def write_back(
    working: dict[str, Any], working_cal: dict[str, Any] | None, analysis_id: str, edited: dict[str, Any], edited_cal: dict[str, Any]
) -> dict[str, Any]:
    """A change made through a projection of ``analysis_id`` (not the active one): the working sample settings with the edited
    non-analysis settings and that analysis' snapshot replaced by the edited analysis fields. The working calibration is unchanged."""
    reg = registry(working)
    out = {k: v for k, v in edited.items() if k not in ANALYSIS_KEYS and k != "analyses"}
    for k in ANALYSIS_KEYS:
        if k in working:
            out[k] = working[k]
    _item(reg, analysis_id)["state"] = working_state(edited, edited_cal)
    out["analyses"] = reg
    return out


def export_dict(name: str, analysis_id: str, primary: bool, state: dict[str, Any]) -> dict[str, Any]:
    """The JSON-ready parameters of one analysis."""
    return {"analysis": name, "id": analysis_id, "primary": primary, "state": json.loads(json.dumps(state, default=str))}


__all__ = [
    "ANALYSIS_KEYS", "DEFAULT_NAME", "FIRST_ID", "NAME_MAX_LEN", "PRIMARY", "AnalysisError", "AnalysisInfo", "add", "apply_state",
    "clean_name", "delete", "duplicate", "empty_state", "export_dict", "infos", "project", "registry", "rename", "resolve",
    "resolve_exact", "set_primary", "state_of", "switch", "unique_name", "working_state", "write_back",
]  # fmt: skip
