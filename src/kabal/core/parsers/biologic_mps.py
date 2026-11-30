"""Parser for BioLogic EC-Lab settings files (``.mps``): the programmed protocol of a linked-technique experiment (Phase 12a).

Format as read in this repository's samples (``tests/data/rate_bcd/…2p0mgLFP.mps``, EC-Lab v11.43, and ``tests/data/mpr_settings/*.mps``):

* first line ``EC-LAB SETTING FILE``; ``Number of linked techniques : N``;
* then one block per technique: ``Technique : k`` followed by the technique name on the next line (``Battery Capacity Determination``,
  ``Loop``, ``Modulo Bat``, ``Open Circuit Voltage`` ...), then ``label   value [value ...]`` rows in fixed-width columns (one column per
  sequence ``Ns`` for Modulo Bat, a single column otherwise);
* encoding Windows-1252 / Latin-1 (``µ`` is byte 0xB5); the decimal separator is ``.`` in v11.43 files and ``,`` in the older samples.

What is interpreted (everything else is kept verbatim in ``params``):

* Battery Capacity Determination: ``Set I/C`` (``I`` = a current is programmed), ``Is1`` / ``unit Is1`` (first half, its sign by
  ``I1 sign``), ``Is2`` / ``unit Is2`` (second half). Only ``Set I/C = I`` gives a current in A; any other mode is reported, not converted.
* Loop: ``goto Ne`` (the technique it jumps back to) and ``nt times`` (repeats; the looped techniques run ``nt times + 1`` times, as
  the ``_LOOP.txt`` index files of the samples show).

Pure module: no Panel, no DuckDB.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Unit text -> factor to A (``µ`` as read from Latin-1 bytes; ``u`` tolerated).
_CURRENT_UNITS = {"a": 1.0, "ma": 1e-3, "µa": 1e-6, "ua": 1e-6, "na": 1e-9, "pa": 1e-12}
_TECHNIQUE_HEADER = re.compile(r"^Technique\s*:\s*(\d+)\s*$")
_LINKED = re.compile(r"^Number of linked techniques\s*:\s*(\d+)")
#: A parameter row: a label, then 2+ spaces, then the column values (fixed width, 20 characters in the samples).
_ROW = re.compile(r"^(?P<label>\S.*?)\s{2,}(?P<values>\S.*)$")

BCD_NAME = "Battery Capacity Determination"
LOOP_NAME = "Loop"


@dataclass
class MpsTechnique:
    """One technique of the protocol: its 1-based index (the ``NN`` of ``_NN_TECH`` file names), name and raw parameter rows."""

    index: int
    name: str
    params: dict[str, list[str]] = field(default_factory=dict)

    def value(self, label: str, column: int = 0) -> str | None:
        vals = self.params.get(label)
        return vals[column] if vals and len(vals) > column else None


@dataclass
class MpsProtocol:
    """The parsed settings file."""

    filename: str
    n_linked: int | None
    techniques: list[MpsTechnique]
    warnings: list[str] = field(default_factory=list)

    def technique(self, index: int | None) -> MpsTechnique | None:
        return next((t for t in self.techniques if t.index == index), None)


def _number(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        return float(text.strip().replace(",", "."))
    except ValueError:
        return None


def parse_biologic_mps(file_path: str | Path) -> MpsProtocol:
    """Parse an EC-Lab ``.mps`` file. Raises ``ValueError`` when the first line is not ``EC-LAB SETTING FILE``."""
    path = Path(file_path)
    text = path.read_bytes().decode("cp1252", errors="replace")
    lines = text.splitlines()
    if not lines or not lines[0].strip().upper().startswith("EC-LAB SETTING FILE"):
        raise ValueError(f"{path.name} is not an EC-Lab settings file (.mps)")
    n_linked: int | None = None
    techniques: list[MpsTechnique] = []
    current: MpsTechnique | None = None
    expect_name = False
    for raw in lines:
        line = raw.rstrip()
        m = _LINKED.match(line)
        if m:
            n_linked = int(m.group(1))
            continue
        m = _TECHNIQUE_HEADER.match(line.strip())
        if m:
            current = MpsTechnique(index=int(m.group(1)), name="")
            techniques.append(current)
            expect_name = True
            continue
        if current is None or not line.strip():
            continue
        if expect_name:
            current.name = line.strip()
            expect_name = False
            continue
        row = _ROW.match(line)
        if row:
            current.params[row.group("label").strip()] = row.group("values").split()
        else:  # a label without values (an empty column), kept so that nothing is silently dropped
            current.params.setdefault(line.strip(), [])
    warnings: list[str] = []
    if n_linked is not None and n_linked != len(techniques):
        warnings.append(f"{path.name}: header says {n_linked} linked techniques, {len(techniques)} found")
    return MpsProtocol(filename=path.name, n_linked=n_linked, techniques=techniques, warnings=warnings)


def _current_A(tech: MpsTechnique, value_label: str, unit_label: str) -> float | None:
    value = _number(tech.value(value_label))
    unit = (tech.value(unit_label) or "").strip().lower()
    factor = _CURRENT_UNITS.get(unit)
    if value is None or factor is None:
        return None
    return float(f"{value * factor:.12g}")


def loop_repeats(protocol: MpsProtocol, index: int) -> int | None:
    """``nt times`` of the Loop that jumps back to technique ``index`` (the techniques then run ``nt + 1`` times), else ``None``."""
    for t in protocol.techniques:
        if t.name == LOOP_NAME and _number(t.value("goto Ne")) == index:
            n = _number(t.value("nt times"))
            return int(n) if n is not None else None
    return None


def programmed_step(protocol: MpsProtocol, index: int | None) -> dict[str, Any] | None:
    """What technique ``index`` programs, as plain JSON-able values (``None`` when the index is not in the file).

    Keys: ``technique_index``, ``technique_name``, ``set_ic`` (``I`` / ``C`` ...), ``first_A`` and ``second_A`` (signed currents of the
    two halves when ``set_ic == "I"``; positive = charge, as in Kabal), ``loop_repeats``, ``executions`` (``loop_repeats + 1``) and
    ``settings_file``.
    """
    tech = protocol.technique(index)
    if tech is None:
        return None
    out: dict[str, Any] = {
        "settings_file": protocol.filename,
        "technique_index": tech.index,
        "technique_name": tech.name,
        "set_ic": None,
        "first_A": None,
        "second_A": None,
        "loop_repeats": loop_repeats(protocol, tech.index),
    }
    out["executions"] = out["loop_repeats"] + 1 if out["loop_repeats"] is not None else None
    if tech.name == BCD_NAME:
        out["set_ic"] = (tech.value("Set I/C") or "").strip() or None
        if out["set_ic"] == "I":
            out["first_A"] = _current_A(tech, "Is1", "unit Is1")
            out["second_A"] = _current_A(tech, "Is2", "unit Is2")
    return out


def programmed_current_A(step: dict[str, Any] | None) -> float | None:
    """|I| programmed for a step (the larger of the two halves), or ``None``."""
    if not step:
        return None
    vals = [abs(v) for v in (step.get("first_A"), step.get("second_A")) if isinstance(v, (int, float))]
    return max(vals) if vals else None


__all__ = [
    "BCD_NAME",
    "LOOP_NAME",
    "MpsProtocol",
    "MpsTechnique",
    "attach_protocols",
    "loop_repeats",
    "match_technique_index",
    "parse_biologic_mps",
    "programmed_current_A",
    "programmed_step",
]


def _stem_of(filename: str) -> str:
    return re.sub(r"\.[^.]+$", "", Path(filename).name)


def match_technique_index(protocol: MpsProtocol, data_filename: str) -> int | None:
    """The protocol technique a data file belongs to, or ``None`` when the file is not part of this protocol.

    * ``<root>.mps`` with ``<root>_NN_TECH[_Cnn].mpr``: technique ``NN`` (the step number of the EC-Lab suffix);
    * ``<stem>.mps`` with ``<stem>.mpr`` (one technique saved alone, e.g. ``_PEISFINAL``): technique 1 when the protocol has only one.
    """
    from kabal.core.filename_tokens import split_ec_lab_suffix

    mps_stem = _stem_of(protocol.filename)
    data_stem = _stem_of(data_filename).removesuffix("_LOOP")
    if data_stem == mps_stem:
        return protocol.techniques[0].index if len(protocol.techniques) == 1 else None
    suffix = split_ec_lab_suffix(data_stem)
    if suffix.copy_tag:  # a renamed copy (``_05_BCD-2``) comes from another run: never this protocol's technique
        return None
    if suffix.user_stem == mps_stem and suffix.sequence_index is not None:
        return suffix.sequence_index
    return None


def attach_protocols(items: list[tuple[Any, Any]], protocols: list[MpsProtocol]) -> list[str]:
    """Write ``header_extra["ec_lab_protocol"]`` on every parsed data file a settings file describes (pure; ``items`` are
    ``(timeseries_df, DatasetMetadata)``). The time range of the file is stored with it so that a rate step can be matched to its
    programmed technique on the experiment's time axis. Returns warnings (a data file whose technique is not in the protocol)."""
    warnings: list[str] = []
    for df, meta in items:
        name = getattr(meta, "source_filename", "") or ""
        for protocol in protocols:
            idx = match_technique_index(protocol, name)
            if idx is None:
                continue
            step = programmed_step(protocol, idx)
            if step is None:
                warnings.append(f"{name}: technique {idx} is not in {protocol.filename}")
                break
            if df is not None and len(df) > 0 and "time_s" in df.columns:
                step["t_start_s"] = float(df["time_s"].iloc[0])
                step["t_end_s"] = float(df["time_s"].iloc[-1])
            if meta.header_extra is None:
                meta.header_extra = {}
            meta.header_extra["ec_lab_protocol"] = step
            break
    return warnings


def sibling_settings_files(data_paths: list[Path], selected: list[Path]) -> list[Path]:
    """EC-Lab settings files (``<series root>.mps``) next to the selected data files that were not selected themselves (Phase 12b).

    A user who imports only the ``.mpr`` files of a rate series still gets the programmed currents: the ``.mps`` of the same root in the
    same folder is read as a helper file. Only an existing file whose name is exactly the root of an EC-Lab suffix (``_NN_TECH``) counts."""
    from kabal.core.filename_tokens import split_ec_lab_suffix

    chosen = {Path(p).resolve() for p in selected}
    out: list[Path] = []
    for p in data_paths:
        p = Path(p)
        if p.suffix.lower() not in (".mpr", ".mpt", ".txt"):
            continue
        parts = split_ec_lab_suffix(p.stem)
        if parts.sequence_index is None and parts.technique is None:
            continue
        cand = p.parent / f"{parts.user_stem}.mps"
        if cand.is_file() and cand.resolve() not in chosen and cand not in out:
            out.append(cand)
    return out
