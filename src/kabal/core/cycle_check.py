"""Checks on the files of a multi-file cycling experiment (2026-11-30): file roles, near-identical names, implausible cycle counts.

An experiment that combines a rate test with a long-cycling file once showed thousands of cycles (the rows of two runs were
interleaved, see ``core.linking.merge_layout``). These helpers never decide from a file name alone: a role is a suggestion the user can
change in the experiment's file list, near-identical names are only flagged, and an implausible cycle count is reported with its
reason and never drawn in full. Pure module.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from kabal.core.filename_tokens import split_ec_lab_suffix
from kabal.core.linking import FILE_ROLE_LONG, FILE_ROLE_RATE, run_ids

#: A cycle count above this is implausible whatever the files say.
MAX_PLAUSIBLE_CYCLES = 1000
#: ... and so is one above this many times the cycles in the files' own cycle columns.
MAX_CYCLE_RATIO = 5.0
#: The cycles drawn by default (Cycles = All) when the count is implausible: evenly spaced, first and last included.
CAPPED_CYCLES = 20

ROLE_TEXT = {
    "auto": "Suggested",
    FILE_ROLE_RATE: "Rate step",
    FILE_ROLE_LONG: "Long cycling",
    "ignore": "Ignore",
}


@dataclass(frozen=True)
class FileInfo:
    """One cycling member file: key (dataset ID), file name, header start time, number of cycles in its own cycle column."""

    key: str
    filename: str
    started: datetime | None
    n_cycles: int
    #: where the cycle numbers come from (2026-12-01, ``core.segmentation.CYCLE_SOURCES``): the one in use and the automatic choice
    cycle_source: str = "kabal"
    cycle_source_auto: str = "kabal"
    #: the file's cycles by each source (None = not known: a file imported before 2026-12-01, or no EC-Lab counter)
    n_cycles_ec_lab: int | None = None
    n_cycles_kabal: int | None = None
    #: the EC-Lab counter column (``half cycle`` / ``cycle number``) and ``"constant"`` when it never changes
    counter_column: str | None = None
    counter_note: str | None = None
    #: half-cycles with fewer than ``TINY_POINTS`` points or under ``TINY_SHARE`` of the median charge (flagged, never merged)
    tiny_half_cycles: int = 0


def suggest_file_roles(files: Sequence[FileInfo]) -> dict[str, str]:
    """The suggested role of each cycling file. Files recorded in one run (one header start time) are rate steps; when the files come
    from two or more runs, the run with the most files is the rate test and a file of another run is long cycling (e.g. the
    long-cycling file a rate test took its first current from). Never read from the file name."""
    runs = run_ids([f.started for f in files])
    if len(set(runs)) < 2:
        return {f.key: FILE_ROLE_RATE for f in files}
    count = {r: runs.count(r) for r in set(runs)}
    main = max(count, key=lambda r: (count[r], -r))
    return {f.key: (FILE_ROLE_RATE if r == main else FILE_ROLE_LONG) for f, r in zip(files, runs, strict=True)}


def name_key(filename: str) -> str:
    """What two near-identical file names share: the series root, step number and technique without a copy marker (``-2``,
    `` (2)``), lower case; a name without an EC-Lab suffix is its stem without the extension."""
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    parts = split_ec_lab_suffix(stem)
    if parts.sequence_index is None and parts.technique is None:
        return stem.casefold()
    return f"{parts.user_stem}|{parts.sequence_index}|{parts.technique}".casefold()


def near_identical(filenames: Sequence[str]) -> dict[str, list[str]]:
    """``{file name: [the other files with an identical or near-identical name]}`` (only the flagged ones). They are always kept as
    separate files; the flag asks the user to check each file's role."""
    groups: dict[str, list[str]] = {}
    for name in filenames:
        groups.setdefault(name_key(name), []).append(name)
    out: dict[str, list[str]] = {}
    for names in groups.values():
        if len(names) < 2:
            continue
        for n in names:
            out[n] = [o for o in names if o is not n]
    return out


@dataclass(frozen=True)
class CycleCheck:
    """The cycle count of an experiment against its files' own cycle columns; ``reason`` is ``""`` when it is plausible."""

    n_cycles: int
    n_file_cycles: int
    reason: str = ""

    @property
    def implausible(self) -> bool:
        return bool(self.reason)


def check_cycle_count(n_cycles: int, file_cycles: Sequence[int]) -> CycleCheck:
    """Implausible when the experiment shows more than ``MAX_PLAUSIBLE_CYCLES`` cycles or more than ``MAX_CYCLE_RATIO`` × the cycles
    in its source files' own cycle columns."""
    n_files = int(sum(max(int(c), 0) for c in file_cycles))
    if n_cycles > MAX_PLAUSIBLE_CYCLES:
        reason = f"{n_cycles} cycles (more than {MAX_PLAUSIBLE_CYCLES})"
        if n_files:
            reason += f"; its files have {n_files} cycles in their own cycle columns"
        return CycleCheck(n_cycles, n_files, reason)
    if n_files and n_cycles > MAX_CYCLE_RATIO * n_files:
        return CycleCheck(
            n_cycles, n_files, f"{n_cycles} cycles, more than {MAX_CYCLE_RATIO:g}× the {n_files} cycles in its files' own cycle columns"
        )
    return CycleCheck(n_cycles, n_files)


def capped_cycles(cycles: Sequence[int], cap: int = CAPPED_CYCLES) -> list[int]:
    """At most ``cap`` of ``cycles`` (sorted), evenly spaced, the first and the last included."""
    cs = sorted({int(c) for c in cycles})
    if len(cs) <= cap:
        return cs
    if cap <= 1:
        return cs[:1]
    step = (len(cs) - 1) / (cap - 1)
    return sorted({cs[round(k * step)] for k in range(cap)})


#: 2026-12-01: Cycles = All draws at most this many cycles of an experiment by default ("Showing 20 of 83 cycles · Show all"); "Show all"
#: draws every cycle of a plausible count (an implausible one stays capped: thousands of traces froze Kabal).
DEFAULT_SHOWN_CYCLES = CAPPED_CYCLES


def default_cycle_subset(
    cycles: Sequence[int], step_bounds: Sequence[tuple[int, int]] = (), limit: int = DEFAULT_SHOWN_CYCLES
) -> list[int]:
    """The cycles drawn by default when there are more than ``limit``: the first and the last, then the first and the last cycle of each
    rate step (``step_bounds`` = ``(start_cycle, end_cycle)``, in order) while they fit, then evenly spaced cycles up to ``limit``.
    ``cycles`` themselves when they fit. Sorted."""
    cs = sorted({int(c) for c in cycles})
    if len(cs) <= limit:
        return cs
    have = set(cs)
    keep: list[int] = []

    def add(c: int) -> None:
        if c in have and c not in keep and len(keep) < limit:
            keep.append(c)

    add(cs[0])
    add(cs[-1])
    for a, _b in step_bounds:  # every step's first cycle before any step's last one: each current stays visible
        inside = [c for c in cs if c >= a]
        if inside:
            add(inside[0])
    for a, b in step_bounds:
        inside = [c for c in cs if a <= c <= b]
        if inside:
            add(inside[-1])
    room = limit - len(keep)
    if room > 0:  # evenly spaced over the cycles not kept yet (the centre of each of ``room`` equal slices)
        kept = set(keep)
        rest = [c for c in cs if c not in kept]
        for k in range(room):
            add(rest[min(len(rest) - 1, int((k + 0.5) * len(rest) / room))])
    return sorted(keep)
