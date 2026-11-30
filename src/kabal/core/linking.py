"""Experiment linking and merging engine for Kabal.

Per PRD Section 6.5:
- Groups datasets that belong to the same physical cell run.
- Hierarchy: batch (optional) -> experiment (EXP-xxxx) -> datasets; cell_id is an attribute of experiment.
- Cell ID (hardware): extracted from last token before EC-Lab suffix or extension (^[A-Z]{1,4}\\d+$).
- Batch: extracted from token matching ^B\\d+$.
- Channel: potentiostat hardware channel, kept distinct from cell_id.
- Duplicate detection: compares voltage and current values on shared timestamps (no reliance on filename).
  Picks canonical member by format priority (.mpt > .mpr > .txt > generic).
- Confidence scoring: explicit weights for cues; auto-link threshold >= 0.75.
- Time handling: continuous time preserved; restart-at-zero with absolute timestamp offset;
  restart-at-zero without absolute timestamp flagged as ambiguous (no guessing).
- Merging: preserves source rest rows; never inserts synthetic rows; time gaps stay as gaps.
- Warnings emitted if members disagree on cell metadata.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from kabal.core.filename_tokens import (
    date_span,
    parse_c_rate,
    parse_composite_mass_token,
    parse_filename_date,
    parse_mass_token,
    parse_material,
    split_ec_lab_suffix,
)
from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.core.segmentation import segment_timeseries
from kabal.core.techniques import is_cycling, technique_from_tag

# Weights for composite confidence score per PRD Section 6.5.2
LINKING_WEIGHTS: dict[str, float] = {
    "time_interleaving": 0.25,
    "filename_pattern": 0.20,
    "channel": 0.15,
    "cell_id": 0.15,
    "batch": 0.10,
    "complementary_sign": 0.10,
    "metadata_consistency": 0.05,
}

AUTO_LINK_THRESHOLD: float = 0.75
AMBIGUOUS_THRESHOLD: float = 0.50

# Format priority ranking for duplicate resolution (lower = higher priority)
FORMAT_PRIORITY: dict[str, int] = {
    "biologic_mpr": 1,
    "biologic_mpt": 2,
    "biologic_txt": 3,
    "maccor_txt": 4,
    "generic": 5,
    "unknown": 6,
}


@dataclass
class MemberScoreBreakdown:
    """Individual cue score breakdown for an experiment member."""

    dataset_id: str
    filename: str
    time_interleaving: float = 0.0
    filename_pattern: float = 0.0
    channel_match: float = 0.0
    cell_id_match: float = 0.0
    batch_match: float = 0.0
    complementary_sign: float = 0.0
    metadata_consistency: float = 0.0
    total_score: float = 0.0
    notes: str = ""


@dataclass
class ExperimentMember:
    """A dataset member of an experiment."""

    dataset_id: str
    metadata: DatasetMetadata
    df: pd.DataFrame
    sequence_index: int | None = None
    technique: str = "unknown"
    t_start_s: float = 0.0
    t_end_s: float = 0.0
    is_duplicate: bool = False
    duplicate_of_id: str | None = None
    score_breakdown: MemberScoreBreakdown | None = None


def generate_experiment_id() -> str:
    """Generate a unique experiment ID matching EXP-xxxx."""
    return f"EXP-{uuid.uuid4().hex[:8]}"


def format_experiment_display_name(
    batch: str | None = None,
    cell_id: str | None = None,
    start_dt: datetime | date | str | None = None,
    notebook_id: str | None = None,
    fallback: str = "Unnamed Experiment",
    description: str | None = None,
) -> str:
    """Format default display name: '{notebook_id} · {batch} · {cell_id} · {start date YYYY-MM-DD}' (omitting missing parts)."""
    parts = []
    if notebook_id:
        parts.append(notebook_id)
    if batch:
        parts.append(batch)
    if cell_id:
        parts.append(cell_id)
    if description:
        clean_desc = str(description).strip("_-")
        if clean_desc:
            parts.append(clean_desc)
    if start_dt and isinstance(start_dt, (datetime, date)):
        parts.append(start_dt.strftime("%Y-%m-%d"))
    elif start_dt and isinstance(start_dt, str) and start_dt.strip():
        parts.append(start_dt.strip())
    if not parts:
        return fallback
    return " · ".join(parts)


_LABEL_KEYS = (
    "notebook_id", "batch", "cell_id", "experiment_id", "name", "base_name", "description", "start_date", "name_source", "name_confirmed",
)  # fmt: skip

#: ``experiments.name_source`` of a Display Name the user typed (schema v19). A name read from a file is ``file`` and is NOT a display
#: name until the user confirms it (``name_confirmed``); the user's answer of 2026-11-19.
NAME_SOURCE_USER = "user"
NAME_SOURCE_FILE = "file"


def _fields(exp: Any) -> dict[str, Any]:
    """The label fields of an experiment (a catalog row, an import group or any object with the attributes) as one dictionary."""
    if isinstance(exp, dict):
        return {k: exp.get(k) for k in _LABEL_KEYS}
    return {k: getattr(exp, k, None) for k in _LABEL_KEYS}


def _parts_label(f: dict[str, Any]) -> str:
    """``notebook · batch · cell`` (missing parts omitted); empty when there is none."""
    return " · ".join(str(f[k]).strip() for k in ("notebook_id", "batch", "cell_id") if f.get(k))


def stored_custom_name(exp: Any) -> str:
    """The stored name when it is not one Kabal generated (the empty name, the notebook · batch · cell label, the long automatic name with
    description and date, the experiment id or the base name), whoever wrote it; else ``""``."""
    f = _fields(exp)
    raw = str(f.get("name") or "").strip()
    eid = f.get("experiment_id") or ""
    auto = format_experiment_display_name(
        batch=f.get("batch"), cell_id=f.get("cell_id"), description=f.get("description"), notebook_id=f.get("notebook_id"),
        fallback=f"Experiment {eid}",
    )
    start = str(f.get("start_date") or "")
    if raw in ("", auto, _parts_label(f), eid, f.get("base_name")) or (" · " in raw and start and start in raw):
        return ""
    return raw


def name_is_display_name(exp: Any) -> bool:
    """True when the stored name was typed by the user (``name_source = user``) or confirmed by them; a name read from a file, or one
    with no source (an older row or a bare metadata dict), is not a display name."""
    f = _fields(exp)
    return str(f.get("name_source") or "").strip().lower() == NAME_SOURCE_USER or bool(f.get("name_confirmed"))


def display_name_override(exp: Any) -> str:
    """The Display Name typed or confirmed by the user, or ``""`` (none, a generated name, or a name read from a file)."""
    return stored_custom_name(exp) if name_is_display_name(exp) else ""


def file_read_name(exp: Any) -> str:
    """A name read from a file that the user has not confirmed (shown amber in the metadata editor, never used as a display name)."""
    return "" if name_is_display_name(exp) else stored_custom_name(exp)


def format_base_experiment_label(
    exp: dict[str, Any] | ExperimentGroup,
    fallback: str | None = None,
) -> str:
    """The label of an experiment in legends, titles and lists (the user's answer of 2026-11-19). Precedence: a per-plot legend name (applied
    by the plot's look, not here) > the Display Name typed or confirmed by the user (read from the experiment each time, so a rename shows
    at once) > ``{notebook_id} · {batch} · {cell_id}`` (omitting missing parts) > the stored name (e.g. read from the file) > the id."""
    override = display_name_override(exp)
    if override:
        return override
    f = _fields(exp)
    parts = _parts_label(f)
    if parts:
        return parts
    name = str(f.get("name") or "").strip()
    if name:
        return name
    eid = f.get("experiment_id") or ""
    return fallback or (f"Exp {eid}" if eid else "Unnamed Experiment")


def disambiguate_experiment_labels(
    experiments: list[dict[str, Any] | ExperimentGroup],
) -> dict[str, str]:
    """Compute disambiguated display labels for a collection of experiments.

    Per Phase 8e.3:
    - Base label: 'B24 · XCL08' only.
    - Append description (truncated to ~24 chars with ellipsis) ONLY when two or more
      experiments share batch + cell ID (same base label).
    - If still identical, append start date.
    - If still identical, append EXP id.

    Returns a dict mapping experiment_id -> disambiguated label string.
    """
    if not experiments:
        return {}

    from collections import defaultdict

    def _get_field(exp: dict[str, Any] | ExperimentGroup, field_name: str) -> Any:
        if isinstance(exp, ExperimentGroup):
            return getattr(exp, field_name, None)
        return exp.get(field_name)

    items: list[tuple[str, str, str, str]] = []
    for exp in experiments:
        eid = str(_get_field(exp, "experiment_id") or "")
        base_label = format_base_experiment_label(exp)
        desc = _get_field(exp, "description")
        clean_d = str(desc).strip("_-") if desc else ""

        start_date = _get_field(exp, "start_date")
        if isinstance(start_date, (datetime, date)):
            start_date_str = start_date.strftime("%Y-%m-%d")
        elif start_date:
            start_date_str = str(start_date).strip()
        else:
            start_date_str = ""

        items.append((eid, base_label, clean_d, start_date_str))

    by_base = defaultdict(list)
    for eid, base_label, desc, sdate in items:
        by_base[base_label].append((eid, desc, sdate))

    result_labels: dict[str, str] = {}

    for base_label, group in by_base.items():
        if len(group) == 1:
            eid, _, _ = group[0]
            result_labels[eid] = base_label
        else:
            # Step 1: Disambiguate by appending description (truncated to ~24 chars with ellipsis)
            by_desc = defaultdict(list)
            for eid, desc, sdate in group:
                if desc:
                    desc_truncated = desc[:23] + "…" if len(desc) > 24 else desc
                    desc_label = f"{base_label} · {desc_truncated}"
                else:
                    desc_label = base_label
                by_desc[desc_label].append((eid, sdate))

            for desc_label, desc_group in by_desc.items():
                if len(desc_group) == 1:
                    eid, _ = desc_group[0]
                    result_labels[eid] = desc_label
                else:
                    # Step 2: Still identical -> append start date (if present)
                    by_date = defaultdict(list)
                    for eid, sdate in desc_group:
                        date_label = f"{desc_label} · {sdate}" if sdate else desc_label
                        by_date[date_label].append(eid)

                    for date_label, date_group in by_date.items():
                        if len(date_group) == 1:
                            eid = date_group[0]
                            result_labels[eid] = date_label
                        else:
                            # Step 3: Still identical -> append EXP id
                            for eid in date_group:
                                result_labels[eid] = f"{date_label} · {eid}"

    return result_labels


@dataclass
class ExperimentGroup:
    """An experiment grouping datasets belonging to the same physical cell run."""

    experiment_id: str = field(default_factory=generate_experiment_id)
    notebook_id: str | None = None
    name: str = ""
    base_name: str = ""
    batch: str | None = None
    batch_source: str = "none"
    batch_confirmed: bool = False
    cell_id: str | None = None
    cell_id_source: str = "none"
    cell_id_confirmed: bool = False
    composition: str | None = None
    composition_source: str = "none"
    composition_confirmed: bool = False
    filename_c_rate: float | None = None
    material_note: str = ""
    description: str = ""
    channel: int | str | None = None
    start_date: str | None = None
    start_date_source: str = "none"
    start_date_confirmed: bool = False
    active_mass_g: float | None = None
    active_mass_source: str = "none"
    active_mass_confirmed: bool = False
    characteristic_mass_g: float | None = None
    characteristic_mass_source: str = "none"
    characteristic_mass_confirmed: bool = False
    composite_mass_g: float | None = None
    composite_mass_source: str = "none"
    composite_mass_confirmed: bool = False
    area_cm2: float | None = None
    area_source: str = "none"
    area_confirmed: bool = False
    theoretical_capacity_mAh_g: float | None = None
    theoretical_capacity_source: str = "none"
    theoretical_capacity_confirmed: bool = False
    nominal_capacity_mAh: float | None = None
    nominal_capacity_source: str = "none"
    nominal_capacity_confirmed: bool = False
    cell_role: str = "active"
    cell_role_confirmed: bool = False
    conflict_warnings: list[str] = field(default_factory=list)
    members: list[ExperimentMember] = field(default_factory=list)
    link_confidence: float = 0.0
    is_ambiguous: bool = False
    merged_dataset: tuple[pd.DataFrame, DatasetMetadata] | None = None
    warnings: list[str] = field(default_factory=list)


def extract_filename_metadata(filename: str) -> dict[str, Any]:
    """Extract base_name, sequence_index, channel, batch, cell_id, and technique from filename.

    Allowed exceptions to the 'never interpret filenames' rule:
    1. Batch: ^B\\d+$ (e.g. B24, B25).
    2. Cell ID: last token of user stem matching ^[A-Z]{1,4}\\d+$ (e.g. XCL08, ZQ3).
    3. Description: filename segment between batch token and cell ID verbatim,
       stripping leading/trailing '_' or '-'.
    Channel: extracted from EC-Lab suffix __{NN}_{TECHNIQUE}_C{channel}.
    Phase 11g additions (suggestions only, amber until confirmed): ``composition`` (free text, ``core/filename_tokens.py``) and
    ``c_rate`` (a ``0p05C`` token; stored as file metadata, never used in a calculation: the C-rate of a half-cycle is always derived
    from current and capacity basis).
    """
    stem = re.sub(r"\.[^.]+$", "", filename)

    # 1. EC-Lab linked-technique suffix: _{NN}_{TECHNIQUE}[_C{channel}] (or _PEISFINAL); shared with core.filename_tokens (Phase 12a)
    suffix = split_ec_lab_suffix(stem)
    channel = suffix.channel
    sequence_index = suffix.sequence_index
    technique = suffix.technique
    user_stem = suffix.user_stem

    tokens = user_stem.split("_")

    # Batch: token matching ^[Bb]\d+$, normalized to uppercase B...
    batch = None
    batch_token_idx = None
    for idx, tok in enumerate(tokens):
        if re.match(r"^[Bb]\d+$", tok):
            batch = tok.upper()
            batch_token_idx = idx
            break

    # Cell ID: last token of user stem matching 1-4 uppercase letters + digits
    cell_id = None
    if tokens:
        last_tok = tokens[-1]
        if re.match(r"^[A-Z]{1,4}\d+$", last_tok):
            cell_id = last_tok

    # Description: filename segment between batch token and cell ID (excluding leading date and trailing __NN_TECH_Cxx)
    # Strip only leading/trailing "_" or "-". Empty segment -> empty description.
    description = ""
    if batch_token_idx is not None and cell_id is not None and batch_token_idx < len(tokens) - 1:
        prefix = "_".join(tokens[: batch_token_idx + 1])
        start_pos = len(prefix)
        end_pos = len(user_stem) - len(cell_id)
        if start_pos < end_pos:
            raw_segment = user_stem[start_pos:end_pos]
            description = raw_segment.strip("_-")

    rate = parse_c_rate(user_stem)
    material = parse_material(user_stem)
    mass = parse_mass_token(user_stem)
    composite = parse_composite_mass_token(user_stem)
    filename_date = parse_filename_date(user_stem)

    # Phase 12a: a name without batch and cell ID (``26062026_PROJA-3_..._2p0mgLFP``) keeps its free text as the description: the
    # root without the date and the mass token. Never split into fields (rule 18).
    if batch is None and cell_id is None:
        span = date_span(user_stem)
        rest = user_stem[: span[0]] + user_stem[span[1] :] if span else user_stem
        words = [w for w in rest.split("_") if w and not (mass and w == mass.token)]
        description = "_".join(words).strip("_-")

    return {
        "composition": material.composition or (mass.material if mass else None),
        "material_note": material.description,  # free words in front of the composition (CTRL for): stored as the notes
        "active_mass_g": mass.mass_g if mass else None,
        "composite_mass_g": composite[0] if composite else None,  # 5p00mg-Composite: its own field, never the active mass
        "active_material": mass.material if mass else None,
        "filename_date": filename_date,
        "c_rate": rate[0] if rate else None,
        "base_name": user_stem,
        "batch": batch,
        "cell_id": cell_id,
        "channel": channel,
        "sequence_index": sequence_index,
        "technique": technique,
        "description": description,
        "copy_tag": suffix.copy_tag,
    }


def check_is_duplicate(
    df1: pd.DataFrame,
    df2: pd.DataFrame,
    v_tol: float = 1e-3,
    i_tol: float = 1e-6,
) -> bool:
    """Check if two DataFrames are alternative representations of the same dataset.

    Compares voltage and current values on shared timestamps within float tolerance.
    Does not rely on filename or channel.
    """
    if len(df1) == 0 or len(df2) == 0:
        return False

    t1_min, t1_max = float(df1[TIME_COL].iloc[0]), float(df1[TIME_COL].iloc[-1])
    t2_min, t2_max = float(df2[TIME_COL].iloc[0]), float(df2[TIME_COL].iloc[-1])

    overlap_start = max(t1_min, t2_min)
    overlap_end = min(t1_max, t2_max)

    if overlap_end <= overlap_start:
        return False

    dur1 = t1_max - t1_min
    dur2 = t2_max - t2_min
    overlap_dur = overlap_end - overlap_start

    if dur1 > 0 and (overlap_dur / dur1) < 0.85:
        return False
    if dur2 > 0 and (overlap_dur / dur2) < 0.85:
        return False

    # Check identical row count and time alignment
    if len(df1) == len(df2) and np.allclose(df1[TIME_COL], df2[TIME_COL], atol=1e-4):
        v_match = np.allclose(df1[VOLTAGE_COL], df2[VOLTAGE_COL], atol=v_tol)
        i_match = np.allclose(df1[CURRENT_COL], df2[CURRENT_COL], atol=i_tol)
        return bool(v_match and i_match)

    # Sample comparison on shared time window
    sub1 = df1[(df1[TIME_COL] >= overlap_start) & (df1[TIME_COL] <= overlap_end)]
    sub2 = df2[(df2[TIME_COL] >= overlap_start) & (df2[TIME_COL] <= overlap_end)]

    if len(sub1) == 0 or len(sub2) == 0:
        return False

    # Interpolate onto sub1 timestamps
    v2_interp = np.interp(sub1[TIME_COL], sub2[TIME_COL], sub2[VOLTAGE_COL])
    i2_interp = np.interp(sub1[TIME_COL], sub2[TIME_COL], sub2[CURRENT_COL])

    v_close = np.allclose(sub1[VOLTAGE_COL], v2_interp, atol=v_tol)
    i_close = np.allclose(sub1[CURRENT_COL], i2_interp, atol=i_tol)

    return bool(v_close and i_close)


def check_is_extension(
    new_df: pd.DataFrame,
    stored_df: pd.DataFrame,
    v_tol: float = 1e-3,
    i_tol: float = 1e-6,
) -> bool:
    """Check if new_df is an extended continuation of stored_df.

    Per Phase 8e.2 (Step 7):
    Detect 'same measurement, extended' when new dataset has more points than stored dataset
    and its first N points match the stored dataset (value-based), where N = len(stored_df).
    """
    n_stored = len(stored_df)
    n_new = len(new_df)
    if n_stored == 0 or n_new <= n_stored:
        return False

    sub_new = new_df.iloc[:n_stored]
    if not np.allclose(sub_new[TIME_COL], stored_df[TIME_COL], atol=1e-4):
        return False
    v_match = np.allclose(sub_new[VOLTAGE_COL], stored_df[VOLTAGE_COL], atol=v_tol)
    i_match = np.allclose(sub_new[CURRENT_COL], stored_df[CURRENT_COL], atol=i_tol)
    return bool(v_match and i_match)


def identify_and_flag_duplicates(members: list[ExperimentMember]) -> list[ExperimentMember]:
    """Identify duplicate representations and flag non-canonical members.

    Builds connected components of duplicate datasets using value comparison.
    Within each cluster, picks the highest-priority format (.mpt > .mpr > .txt)
    as canonical and points all duplicates to it.
    """
    n = len(members)
    adj: dict[int, list[int]] = {i: [] for i in range(n)}
    ext_prio = {".mpr": 1, ".mpt": 2, ".txt": 3}

    for i in range(n):
        for j in range(i + 1, n):
            if check_is_duplicate(members[i].df, members[j].df):
                adj[i].append(j)
                adj[j].append(i)

    visited: set[int] = set()
    for i in range(n):
        if i in visited:
            continue
        cluster: list[int] = []
        queue = [i]
        visited.add(i)
        while queue:
            curr = queue.pop(0)
            cluster.append(curr)
            for neighbor in adj[curr]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append(neighbor)

        if len(cluster) > 1:

            def sort_key(idx: int) -> tuple[int, int]:
                m = members[idx]
                fmt = m.metadata.header_extra.get("format", m.metadata.instrument)
                prio = FORMAT_PRIORITY.get(fmt, 5)
                ext = Path(m.metadata.source_filename).suffix.lower()
                return (prio, ext_prio.get(ext, 4))

            cluster_sorted = sorted(cluster, key=sort_key)
            canonical = members[cluster_sorted[0]]
            canonical.is_duplicate = False
            for dup_idx in cluster_sorted[1:]:
                members[dup_idx].is_duplicate = True
                members[dup_idx].duplicate_of_id = canonical.dataset_id

    return members


def parse_datetime_flexible(val: Any) -> datetime | None:
    """Parse start date/datetime from string, date, or datetime objects."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=UTC) if val.tzinfo is None else val
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day, tzinfo=UTC)
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    if not cleaned:
        return None
    # ISO 8601 as the .mpr parser writes it (``2026-07-12T10:59:36.717000``): fractional seconds were rejected before Phase 12a, which
    # left every .mpr with a log module without a start date ("No date" in the Library).
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", cleaned):
        try:
            parsed = datetime.fromisoformat(cleaned)
            return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed
        except ValueError:
            pass
    patterns = [
        "%m/%d/%Y %I:%M:%S %p",  # 9/23/2026 5:24:08 PM
        "%m/%d/%Y %H:%M:%S",  # 09/22/2026 17:36:55
        "%m/%d/%Y %H:%M:%S.%f",  # 09/22/2026 17:36:55.466
        "%d/%m/%Y %I:%M:%S %p",  # 24/09/2026 10:15:32 AM
        "%d/%m/%Y %H:%M:%S",  # 24/09/2026 10:15:32
        "%d/%m/%Y %H:%M:%S.%f",  # 24/09/2026 10:15:32.123
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%m/%d/%Y",
    ]
    for pat in patterns:
        try:
            return datetime.strptime(cleaned, pat).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _get_active_intervals(df: pd.DataFrame) -> list[tuple[float, float]]:
    """Extract contiguous time intervals where current is active (|I| > 1 uA)."""
    if df.empty or CURRENT_COL not in df.columns or TIME_COL not in df.columns:
        return []
    is_active = (np.abs(df[CURRENT_COL]) > 1e-6).to_numpy()
    if not np.any(is_active):
        return []
    times = df[TIME_COL].to_numpy()
    intervals = []
    in_interval = False
    t_start = 0.0
    max_gap_s = 60.0
    for i, act in enumerate(is_active):
        if act:
            if not in_interval:
                in_interval = True
                t_start = float(times[i])
            elif i > 0 and (times[i] - times[i - 1]) > max_gap_s:
                intervals.append((t_start, float(times[i - 1])))
                t_start = float(times[i])
        elif in_interval:
            in_interval = False
            intervals.append((t_start, float(times[i - 1])))
    if in_interval:
        intervals.append((t_start, float(times[-1])))
    return intervals


def calculate_member_score(
    member: ExperimentMember,
    canonical_members: list[ExperimentMember],
    base_name: str,
    exp_batch: str | None,
    exp_cell_id: str | None,
    exp_channel: int | str | None,
    has_complementary_partner: bool,
) -> MemberScoreBreakdown:
    """Calculate the composite linking score for a single experiment member."""
    breakdown = MemberScoreBreakdown(
        dataset_id=member.dataset_id,
        filename=member.metadata.source_filename,
    )

    fn_meta = extract_filename_metadata(member.metadata.source_filename)

    # 1. Filename pattern
    if fn_meta["base_name"] == base_name and fn_meta["sequence_index"] is not None:
        breakdown.filename_pattern = 1.0
    else:
        breakdown.filename_pattern = 0.0

    # 2. Channel match
    mem_channel = member.metadata.header_extra.get("channel") or fn_meta.get("channel")
    if exp_channel is not None and mem_channel is not None:
        if str(exp_channel) == str(mem_channel):
            breakdown.channel_match = 1.0
        else:
            breakdown.channel_match = 0.0
    elif exp_channel is None and mem_channel is None:
        breakdown.channel_match = 0.5
    else:
        breakdown.channel_match = 0.5

    # 3. Cell ID match
    if exp_cell_id is not None and fn_meta.get("cell_id") is not None:
        if fn_meta.get("cell_id") == exp_cell_id:
            breakdown.cell_id_match = 1.0
        else:
            breakdown.cell_id_match = 0.0
    else:
        breakdown.cell_id_match = 0.5

    # 4. Batch match
    if exp_batch is not None and fn_meta.get("batch") is not None:
        if fn_meta.get("batch", "").upper() == exp_batch.upper():
            breakdown.batch_match = 1.0
        else:
            breakdown.batch_match = 0.0
    else:
        breakdown.batch_match = 0.5

    # 5. Time interleaving: check active current doesn't conflict with other members
    conflicting_overlap = False
    m_intervals = _get_active_intervals(member.df)
    for other in canonical_members:
        if other.dataset_id == member.dataset_id or other.is_duplicate:
            continue
        o_intervals = _get_active_intervals(other.df)
        for m_t0, m_t1 in m_intervals:
            for o_t0, o_t1 in o_intervals:
                if max(m_t0, o_t0) < min(m_t1, o_t1):
                    conflicting_overlap = True
                    break
            if conflicting_overlap:
                break
        if conflicting_overlap:
            break

    if not conflicting_overlap:
        breakdown.time_interleaving = 1.0
    else:
        breakdown.time_interleaving = 0.0

    # 6. Complementary current sign
    if has_complementary_partner:
        breakdown.complementary_sign = 1.0
    else:
        breakdown.complementary_sign = 0.0

    # 7. Metadata consistency
    has_conflict = False
    if member.metadata.active_mass_g is not None:
        for other in canonical_members:
            if (
                other.dataset_id != member.dataset_id
                and other.metadata.active_mass_g is not None
                and not np.isclose(member.metadata.active_mass_g, other.metadata.active_mass_g, rtol=1e-4)
            ):
                has_conflict = True
                break
    if not has_conflict:
        breakdown.metadata_consistency = 1.0
    else:
        breakdown.metadata_consistency = 0.0

    total = (
        LINKING_WEIGHTS["time_interleaving"] * breakdown.time_interleaving
        + LINKING_WEIGHTS["filename_pattern"] * breakdown.filename_pattern
        + LINKING_WEIGHTS["channel"] * breakdown.channel_match
        + LINKING_WEIGHTS["cell_id"] * breakdown.cell_id_match
        + LINKING_WEIGHTS["batch"] * breakdown.batch_match
        + LINKING_WEIGHTS["complementary_sign"] * breakdown.complementary_sign
        + LINKING_WEIGHTS["metadata_consistency"] * breakdown.metadata_consistency
    )
    breakdown.total_score = round(total, 4)
    return breakdown


def _aggregate_member_field(
    members: list[ExperimentMember],
    conflict_warnings: list[str],
    val_fn: Any,
    label: str,
    default_val: Any = None,
) -> tuple[Any, str, bool]:
    non_null_entries = [
        (m.metadata.source_filename or m.dataset_id, val_fn(m.metadata))
        for m in members
        if val_fn(m.metadata) is not None
    ]
    if not non_null_entries:
        return default_val, "none", False

    # Check if values are numeric
    all_numeric = all(isinstance(v, (int, float)) and not isinstance(v, bool) for _, v in non_null_entries)
    if all_numeric:
        vals = [float(v) for _, v in non_null_entries]
        min_v, max_v = min(vals), max(vals)
        denom = max(abs(min_v), abs(max_v))
        # Relative tolerance 0.1% (P2: float32 precision)
        is_close = denom == 0.0 or ((max_v - min_v) / denom <= 0.001)
        if is_close:
            return non_null_entries[0][1], "file", False
        else:

            def _fmt_unit(v_num: float) -> str:
                lbl_lower = label.lower()
                if "mass" in lbl_lower:
                    return f"{v_num * 1000.0:.3f} mg"
                elif "area" in lbl_lower:
                    return f"{v_num:.3f} cm²"
                elif "capacity" in lbl_lower:
                    if "theor" in lbl_lower:
                        return f"{v_num:.1f} mAh/g"
                    return f"{v_num:.3f} mAh"
                return f"{v_num:.4g}"

            details = ", ".join(f"{fn}: {_fmt_unit(float(v))}" for fn, v in non_null_entries)
            conflict_warnings.append(f"{label} conflict among member files: {details}")
            return non_null_entries[0][1], "conflict", False
    else:
        unique_vals = list({v for _, v in non_null_entries})
        if len(unique_vals) == 1:
            return unique_vals[0], "file", False
        else:
            details = ", ".join(f"{fn}: {v}" for fn, v in non_null_entries)
            conflict_warnings.append(f"{label} conflict among member files: {details}")
            return unique_vals[0], "conflict", False


def _fn(member: ExperimentMember) -> dict[str, Any]:
    """File-name metadata of a member (``extract_filename_metadata`` of its source file name)."""
    return extract_filename_metadata(member.metadata.source_filename or "")


def group_datasets_into_experiments(
    datasets: list[Any],
    gap_threshold_hours: float = 48.0,
) -> list[ExperimentGroup]:
    """Group datasets into experiments with duplicate handling and confidence scoring.

    Parameters:
        datasets: List of (DataFrame, DatasetMetadata, ...) tuples
        gap_threshold_hours: Maximum allowable time gap between start dates of members
            sharing the same base name before marking the experiment as ambiguous.
            Default is 48.0 hours.
    """
    if not datasets:
        return []

    # 1. Build initial member records
    raw_members: list[ExperimentMember] = []
    for item in datasets:
        df, meta = item[0], item[1]
        fn_meta = extract_filename_metadata(meta.source_filename)
        t_start = float(df[TIME_COL].iloc[0]) if len(df) > 0 else 0.0
        t_end = float(df[TIME_COL].iloc[-1]) if len(df) > 0 else 0.0

        # The technique the parser found from the CONTENT wins for impedance (a freq/Hz column); otherwise the shared tag table
        # (core.techniques) maps the file-name tag, and an unknown tag keeps the parser's technique.
        if meta.technique in ("peis", "eis"):
            tech = "peis"
        else:
            tech = technique_from_tag(fn_meta.get("technique")) or meta.technique
            if is_cycling(tech):
                tech = "cycling"

        mem = ExperimentMember(
            dataset_id=meta.dataset_id,
            metadata=meta,
            df=df,
            sequence_index=fn_meta.get("sequence_index"),
            technique=tech,
            t_start_s=t_start,
            t_end_s=t_end,
        )
        raw_members.append(mem)

    # 2. Partition into candidate experiment groups using Union-Find
    n = len(raw_members)
    parent = list(range(n))

    def find(i: int) -> int:
        if parent[i] == i:
            return i
        parent[i] = find(parent[i])
        return parent[i]

    def union(i: int, j: int) -> None:
        root_i = find(i)
        root_j = find(j)
        if root_i != root_j:
            parent[root_j] = root_i

    for i in range(n):
        for j in range(i + 1, n):
            m_i, m_j = raw_members[i], raw_members[j]
            fn_i = extract_filename_metadata(m_i.metadata.source_filename)
            fn_j = extract_filename_metadata(m_j.metadata.source_filename)

            # Base name match required if present
            if fn_i["base_name"] != fn_j["base_name"]:
                continue

            # Cell ID match if both present
            cell_i, cell_j = fn_i.get("cell_id"), fn_j.get("cell_id")
            if cell_i is not None and cell_j is not None and cell_i != cell_j:
                continue

            # Channel match if both present
            chan_i = m_i.metadata.header_extra.get("channel") or fn_i.get("channel")
            chan_j = m_j.metadata.header_extra.get("channel") or fn_j.get("channel")
            if chan_i is not None and chan_j is not None and str(chan_i) != str(chan_j):
                continue

            # Hard constraint: description must match (rule 18)
            desc_i = fn_i.get("description", "")
            desc_j = fn_j.get("description", "")
            if desc_i != desc_j:
                continue

            # Do not split members sharing base name by gap; union them into candidate group
            union(i, j)

    clusters: dict[int, list[ExperimentMember]] = {}
    for i in range(n):
        r = find(i)
        clusters.setdefault(r, []).append(raw_members[i])

    experiment_groups: list[ExperimentGroup] = []

    for members in clusters.values():
        first_fn_meta = extract_filename_metadata(members[0].metadata.source_filename)
        base = first_fn_meta["base_name"]
        batch = next(
            (
                extract_filename_metadata(m.metadata.source_filename).get("batch")
                for m in members
                if extract_filename_metadata(m.metadata.source_filename).get("batch")
            ),
            None,
        )
        cell = next(
            (
                extract_filename_metadata(m.metadata.source_filename).get("cell_id")
                for m in members
                if extract_filename_metadata(m.metadata.source_filename).get("cell_id")
            ),
            None,
        )
        composition = next(
            (c for c in (extract_filename_metadata(m.metadata.source_filename).get("composition") for m in members) if c), None
        )
        material_note = next(
            (c for c in (extract_filename_metadata(m.metadata.source_filename).get("material_note") for m in members) if c), ""
        )
        filename_c_rate = next(
            (c for c in (extract_filename_metadata(m.metadata.source_filename).get("c_rate") for m in members) if c), None
        )
        description = next(
            (
                extract_filename_metadata(m.metadata.source_filename).get("description")
                for m in members
                if extract_filename_metadata(m.metadata.source_filename).get("description")
            ),
            "",
        )
        channel = next(
            (
                m.metadata.header_extra.get("channel")
                or extract_filename_metadata(m.metadata.source_filename).get("channel")
                for m in members
                if (
                    m.metadata.header_extra.get("channel")
                    or extract_filename_metadata(m.metadata.source_filename).get("channel")
                )
            ),
            None,
        )

        # Duplicate detection within the group
        members = identify_and_flag_duplicates(members)

        exp_warnings: list[str] = []
        canonical_members = [m for m in members if not m.is_duplicate]

        # Check metadata discrepancies across canonical members
        masses = [m.metadata.active_mass_g for m in canonical_members if m.metadata.active_mass_g is not None]
        if masses:
            min_m, max_m = min(masses), max(masses)
            if max_m > 0 and ((max_m - min_m) / max_m > 0.001):
                formatted_masses = ", ".join(f"{m * 1000.0:.3f} mg" for m in set(masses))
                exp_warnings.append(f"Members disagree on active mass: {formatted_masses}. Check source files.")

        # Check gap threshold across member start datetimes
        member_dts: list[datetime] = []
        for m in members:
            dt = parse_datetime_flexible(
                m.metadata.header_extra.get("started")
                or m.metadata.header_extra.get("startdate")
                or m.metadata.header_extra.get("acquisition_started_on")
                or m.metadata.header_extra.get("timestamp")
            )
            if dt is not None:
                member_dts.append(dt)

        is_ambiguous = False
        if len(member_dts) >= 2:
            min_dt, max_dt = min(member_dts), max(member_dts)
            gap_h = (max_dt - min_dt).total_seconds() / 3600.0
            if gap_h > gap_threshold_hours:
                is_ambiguous = True
                exp_warnings.append(
                    f"Members share base name '{base}' but are separated by {gap_h:.1f} hours "
                    f"(> {gap_threshold_hours:.1f} h threshold). Cannot determine if this is the "
                    f"same run; user confirmation required."
                )

        # Check for restart-at-zero without absolute start timestamps (only for cycling canonical members)
        cycling_canonical = [m for m in canonical_members if m.technique == "cycling"]
        for m in cycling_canonical:
            if m.t_start_s < 1.0 and len(cycling_canonical) > 1:
                has_abs_ts = bool(
                    m.metadata.header_extra.get("started")
                    or m.metadata.header_extra.get("startdate")
                    or m.metadata.header_extra.get("acquisition_started_on")
                    or m.metadata.header_extra.get("timestamp")
                )
                if not has_abs_ts:
                    is_ambiguous = True
                    exp_warnings.append(
                        f"Member '{m.metadata.source_filename}' restarts time at zero "
                        f"without absolute start timestamps. Cannot determine offset automatically; "
                        f"user confirmation required."
                    )

        # Check complementary partners
        has_discharge = any(
            m.metadata.first_half_cycle == "discharge" and m.technique == "cycling" for m in canonical_members
        )
        has_charge = any(
            m.metadata.first_half_cycle == "charge" and m.technique == "cycling" for m in canonical_members
        )
        has_comp = bool(has_discharge and has_charge)

        # Calculate scores
        member_scores = []
        for m in members:
            breakdown = calculate_member_score(
                member=m,
                canonical_members=canonical_members,
                base_name=base,
                exp_batch=batch,
                exp_cell_id=cell,
                exp_channel=channel,
                has_complementary_partner=has_comp,
            )
            m.score_breakdown = breakdown
            if not m.is_duplicate:
                member_scores.append(breakdown.total_score)

        avg_confidence = float(np.mean(member_scores)) if member_scores else 0.0

        if is_ambiguous or avg_confidence < AUTO_LINK_THRESHOLD:
            is_ambiguous = True

        # Aggregate cell-level metadata across members (Part A)
        conflict_warnings: list[str] = []

        earliest_dt = min(member_dts) if member_dts else None
        start_date_str = earliest_dt.strftime("%Y-%m-%d") if earliest_dt else None
        start_date_source = "file" if start_date_str else "none"
        # Phase 12a: the date written in the file name (2026_9_22, 26062026) is the fallback when no header has a date. Sanity check
        # against the acquisition date when both exist: a file-name date AFTER the acquisition start is reported, never used.
        fn_date = next((d for d in (_fn(m).get("filename_date") for m in members) if d), None)
        if fn_date is not None:
            if earliest_dt is None:
                start_date_str, start_date_source = fn_date.isoformat(), "filename"
            elif fn_date > earliest_dt.date():
                conflict_warnings.append(
                    f"The date in the file name ({fn_date.isoformat()}) is after the acquisition start "
                    f"({earliest_dt.date().isoformat()}); the acquisition date is used."
                )
        display_name = format_experiment_display_name(
            batch=batch,
            cell_id=cell,
            start_dt=start_date_str,
            # no batch and no cell ID: the free text of the name identifies the cell (Phase 12a)
            description=description if not (batch or cell) else None,
            fallback=f"{batch or 'Exp'} · {cell or '1'}" if (batch or cell) else "Unnamed Experiment",
        )

        act_mass, act_src, act_conf = _aggregate_member_field(
            members, conflict_warnings, lambda md: getattr(md, "active_mass_g", None), "Active mass"
        )
        if act_mass is None:
            # Phase 12a: an active mass written in the file name (2p0mgLFP) is the suggestion when no file header has one (amber)
            fn_masses = {round(v, 12) for v in (_fn(m).get("active_mass_g") for m in members) if v}
            if len(fn_masses) == 1:
                act_mass, act_src, act_conf = next(iter(fn_masses)), "filename", False
            elif len(fn_masses) > 1:
                conflict_warnings.append("Members disagree on the active mass written in their file names; none is used.")
        char_mass, char_src, char_conf = _aggregate_member_field(
            members, conflict_warnings, lambda md: getattr(md, "characteristic_mass_g", None), "Characteristic mass"
        )
        if act_mass is not None and char_mass is not None:
            rel_diff = abs(act_mass - char_mass) / max(act_mass, char_mass)
            if rel_diff > 0.001:
                warn_msg = f"File masses differ: active {act_mass * 1000.0:.4g} mg vs characteristic {char_mass * 1000.0:.4g} mg"
                if warn_msg not in conflict_warnings:
                    conflict_warnings.append(warn_msg)

        comp_mass, comp_src, comp_conf = _aggregate_member_field(
            members, conflict_warnings, lambda md: getattr(md, "composite_mass_g", None), "Composite mass"
        )
        if comp_mass is None:
            # a composite mass written in the file name (5p00mg-Composite) is the suggestion (amber); it never becomes the active mass
            fn_comp = {round(v, 12) for v in (_fn(m).get("composite_mass_g") for m in members) if v}
            if len(fn_comp) == 1:
                comp_mass, comp_src, comp_conf = next(iter(fn_comp)), "filename", False
        area, area_src, area_conf = _aggregate_member_field(
            members, conflict_warnings, lambda md: getattr(md, "area_cm2", None), "Electrode area"
        )
        theo, theo_src, theo_conf = _aggregate_member_field(
            members,
            conflict_warnings,
            lambda md: getattr(md, "theoretical_capacity_mAh_g", None),
            "Theoretical capacity",
        )
        nom, nom_src, nom_conf = _aggregate_member_field(
            members, conflict_warnings, lambda md: getattr(md, "nominal_capacity_mAh", None), "Nominal capacity"
        )
        role_val, _role_src, role_conf = _aggregate_member_field(
            members, conflict_warnings, lambda md: getattr(md, "cell_role", None), "Cell role", default_val="active"
        )

        exp = ExperimentGroup(
            name=display_name,
            base_name=base,
            batch=batch,
            batch_source="filename" if batch else "none",
            batch_confirmed=False,
            cell_id=cell,
            cell_id_source="filename" if cell else "none",
            cell_id_confirmed=False,
            composition=composition,
            composition_source="filename" if composition else "none",
            composition_confirmed=False,
            filename_c_rate=filename_c_rate,
            material_note=material_note,
            description=description,
            channel=channel,
            start_date=start_date_str,
            start_date_source=start_date_source,
            start_date_confirmed=False,
            active_mass_g=act_mass,
            active_mass_source=act_src,
            active_mass_confirmed=act_conf,
            characteristic_mass_g=char_mass,
            characteristic_mass_source=char_src,
            characteristic_mass_confirmed=char_conf,
            composite_mass_g=comp_mass,
            composite_mass_source=comp_src,
            composite_mass_confirmed=comp_conf,
            area_cm2=area,
            area_source=area_src,
            area_confirmed=area_conf,
            theoretical_capacity_mAh_g=theo,
            theoretical_capacity_source=theo_src,
            theoretical_capacity_confirmed=theo_conf,
            nominal_capacity_mAh=nom,
            nominal_capacity_source=nom_src,
            nominal_capacity_confirmed=nom_conf,
            cell_role=role_val,
            cell_role_confirmed=role_conf,
            conflict_warnings=conflict_warnings,
            members=members,
            link_confidence=round(avg_confidence, 3),
            is_ambiguous=is_ambiguous,
            warnings=exp_warnings,
        )

        # Merge cycling data if non-ambiguous
        if len(cycling_canonical) >= 2 and not is_ambiguous:
            merged = merge_experiment_cycling(exp)
            exp.merged_dataset = merged

        experiment_groups.append(exp)

    return experiment_groups


def split_groups(
    groups: list[ExperimentGroup], roots: set[str], gap_threshold_hours: float = 48.0
) -> list[ExperimentGroup]:
    """The groups whose ``base_name`` is in ``roots`` broken into one experiment per member file (the user declined the assembled
    series in the import dialog, Phase 12a); every other group is returned unchanged."""
    out: list[ExperimentGroup] = []
    for grp in groups:
        if grp.base_name not in roots or len(grp.members) < 2:
            out.append(grp)
            continue
        for m in grp.members:
            out.extend(group_datasets_into_experiments([(m.df, m.metadata)], gap_threshold_hours=gap_threshold_hours))
    return out


def sequential_time_offsets(spans: list[tuple[int | None, float, float, float]]) -> tuple[list[float], bool]:
    """Time offsets that put the members of one series one after the other in step order (Phase 12a).

    ``spans`` = ``(sequence_index, t_start_s, t_end_s, offset_s)`` per member, in any order. Only when EVERY member has a step number:
    walking in step order, a member whose own time **restarted at 0** (``t_start_s`` < 1 s) and that, with its offset, would start before
    the previous one ends (no clock time could place it) is moved to start right after it. Members whose times genuinely interleave
    (the MB linked-technique split of PRD 6.5: one file of discharges, one of charges) do not restart at 0 and are never moved. Members
    already in order keep their offset. Returns ``(offsets in input order, moved)``.
    """
    offsets = [float(s[3] or 0.0) for s in spans]
    if len(spans) < 2 or any(s[0] is None for s in spans):
        return offsets, False
    order = sorted(range(len(spans)), key=lambda k: (spans[k][0], spans[k][1]))
    moved = False
    prev_end: float | None = None
    for k in order:
        start = spans[k][1] + offsets[k]
        end = spans[k][2] + offsets[k]
        if prev_end is not None and start < prev_end and spans[k][1] < 1.0:
            shift = prev_end - start
            offsets[k] += shift
            end += shift
            moved = True
        prev_end = end if prev_end is None else max(prev_end, end)
    return offsets, moved


#: Two member files belong to one run (one EC-Lab sequence) when their header start times agree within this.
SAME_RUN_TOLERANCE_S = 1.0
#: File roles in a multi-file cycling experiment (2026-11-30). ``auto`` = the suggestion of :func:`suggest_file_roles`.
FILE_ROLE_RATE = "rate"
FILE_ROLE_LONG = "long"
FILE_ROLE_IGNORE = "ignore"
FILE_ROLES = (FILE_ROLE_RATE, FILE_ROLE_LONG, FILE_ROLE_IGNORE)


@dataclass(frozen=True)
class MemberSpan:
    """One member file for :func:`merge_layout`: its key, EC-Lab step number, header start time, own time range and stored offset."""

    key: str
    sequence_index: int | None
    started: datetime | None
    t_min_s: float
    t_max_s: float
    offset_s: float = 0.0
    role: str = ""


@dataclass
class MergeLayout:
    """Where each member file goes on the experiment's time axis: ``offsets[key]`` (s) and ``rank[key]`` (the run's position; rows of
    two runs are never interleaved: sort by (rank, time)). ``notes`` say what was done when it was not the plain file times."""

    offsets: dict[str, float]
    rank: dict[str, int]
    run_of: dict[str, int]
    notes: list[str] = field(default_factory=list)


def run_ids(starts: list[datetime | None]) -> list[int]:
    """Run number of each file from its header start time: files whose start times agree within SAME_RUN_TOLERANCE_S share one;
    files without a start time share run 0 (their old behaviour: one time axis)."""
    seen: list[datetime] = []
    out: list[int] = []
    for t in starts:
        if t is None:
            out.append(0)
            continue
        for k, u in enumerate(seen):
            if abs((t - u).total_seconds()) <= SAME_RUN_TOLERANCE_S:
                out.append(k + 1)
                break
        else:
            seen.append(t)
            out.append(len(seen))
    return out


def merge_layout(spans: list[MemberSpan]) -> MergeLayout:
    """Offsets and run order of the member files of one experiment (2026-11-30, the long-cycling + rate-test experiment).

    Each file's ``time_s`` counts from the start of ITS run. Files of one run keep their own times (they may interleave: the MB
    linked-technique split, PRD 6.5). The old rule (stored offsets, then :func:`sequential_time_offsets`) is kept; then, when the
    time ranges of two different runs still overlap, the dated files are placed on the absolute clock (header start + ``time_s``,
    counted from the earliest start). Runs are ordered by where they start (a ``long`` file's run first), and a run that still overlaps
    the previous one is moved to start right after it (noted). Interleaving rows of two runs would make every point a current-sign
    change: thousands of false cycles."""
    keys = [s.key for s in spans]
    chained, _moved = sequential_time_offsets([(s.sequence_index, s.t_min_s, s.t_max_s, s.offset_s) for s in spans])
    offsets = dict(zip(keys, chained, strict=True))
    runs = run_ids([s.started for s in spans])
    run_of = dict(zip(keys, runs, strict=True))
    notes: list[str] = []

    def run_spans() -> dict[int, tuple[float, float]]:
        out: dict[int, tuple[float, float]] = {}
        for s, r in zip(spans, runs, strict=True):
            lo, hi = s.t_min_s + offsets[s.key], s.t_max_s + offsets[s.key]
            a, b = out.get(r, (lo, hi))
            out[r] = (min(a, lo), max(b, hi))
        return out

    def overlapping(rs: dict[int, tuple[float, float]]) -> bool:
        order = sorted(rs.values())
        return any(nxt[0] < prev[1] - SAME_RUN_TOLERANCE_S for prev, nxt in pairwise(order))

    if len(set(runs)) > 1 and overlapping(run_spans()):
        dated = [s for s in spans if s.started is not None]
        if len(dated) >= 2:
            t0 = min(s.started for s in dated if s.started is not None)
            for s in dated:
                assert s.started is not None
                offsets[s.key] = (s.started - t0).total_seconds()
            notes.append("Files from different runs: placed by their start time (file header) instead of their own time axis.")

    rs = run_spans()
    long_runs = {r for s, r in zip(spans, runs, strict=True) if s.role == FILE_ROLE_LONG}
    order = sorted(rs, key=lambda r: (r not in long_runs, rs[r][0], r))
    prev_end: float | None = None
    for r in order:
        lo, hi = rs[r]
        if prev_end is not None and lo < prev_end - SAME_RUN_TOLERANCE_S:
            shift = prev_end - lo
            for s, rr in zip(spans, runs, strict=True):
                if rr == r:
                    offsets[s.key] += shift
            hi += shift
            notes.append("Files from different runs overlap in time: placed one after the other.")
        prev_end = hi if prev_end is None else max(prev_end, hi)
    rank_of_run = {r: k for k, r in enumerate(order)}
    rank = {s.key: rank_of_run[r] for s, r in zip(spans, runs, strict=True)}
    return MergeLayout(offsets=offsets, rank=rank, run_of=run_of, notes=list(dict.fromkeys(notes)))


def started_of(header_extra: dict[str, Any] | None) -> datetime | None:
    """The header start time of a member file (``started`` / ``startdate`` / ``acquisition_started_on`` / ``timestamp``)."""
    hdr = header_extra or {}
    return parse_datetime_flexible(
        hdr.get("started") or hdr.get("startdate") or hdr.get("acquisition_started_on") or hdr.get("timestamp")
    )


def merge_experiment_cycling(
    experiment: ExperimentGroup | list[ExperimentMember],
) -> tuple[pd.DataFrame, DatasetMetadata] | None:
    """Merge canonical non-duplicate cycling members into a unified cycling time series.

    Per PRD Section 6.5.3:
    - Retains source rest rows; never inserts synthetic rows; time gaps stay as gaps.
    - Concatenates canonical cycling datasets and sorts by time_s.
    - Re-runs segmentation to assign unified half_cycle and cycle indices.
    - Retains source metadata and tracks member dataset IDs.
    """
    raw_list = experiment if isinstance(experiment, list) else experiment.members
    cycling_members = [
        m for m in raw_list if not m.is_duplicate and m.technique == "cycling" and m.df is not None and len(m.df) > 0
    ]

    if not cycling_members:
        return None

    if len(cycling_members) == 1:
        return cycling_members[0].df.copy(), cycling_members[0].metadata

    # Order cycling members by their EC-Lab step number when every member has one (one linked protocol, Phase 12a), else by start time
    if all(m.sequence_index is not None for m in cycling_members):
        cycling_members = sorted(cycling_members, key=lambda m: (m.sequence_index, m.t_start_s))
    else:
        cycling_members = sorted(cycling_members, key=lambda m: m.t_start_s)

    # Time alignment: a restart-at-zero member started later is moved by its clock time (stored offset), members with step numbers
    # whose times overlap are chained in step order (Phase 12a), and files of different runs are never interleaved (merge_layout)
    exp_start_dt = started_of(cycling_members[0].metadata.header_extra)
    spans: list[MemberSpan] = []
    for k, m in enumerate(cycling_members):
        m_dt = started_of(m.metadata.header_extra)
        offset_s = 0.0
        if m.t_start_s < 1.0 and exp_start_dt and m_dt and m_dt > exp_start_dt:
            offset_s = (m_dt - exp_start_dt).total_seconds()
        spans.append(
            MemberSpan(str(k), m.sequence_index, m_dt, float(m.df[TIME_COL].iloc[0]), float(m.df[TIME_COL].iloc[-1]), offset_s)
        )
    layout = merge_layout(spans)
    dfs_to_concat = []
    for k, m in enumerate(cycling_members):
        df_m = m.df.copy()
        off = layout.offsets[str(k)]
        if off:
            df_m[TIME_COL] += off
        df_m["_run_rank"] = layout.rank[str(k)]
        dfs_to_concat.append(df_m)

    # Concatenate without inserting synthetic rows; rows of two runs are never interleaved
    merged_df = pd.concat(dfs_to_concat, ignore_index=True)
    merged_df = merged_df.sort_values(by=["_run_rank", TIME_COL], kind="stable").reset_index(drop=True)
    merged_df = merged_df.drop(columns=["_run_rank"])

    # First cycling member metadata for basis
    first_mem = cycling_members[0]
    c_basis_mAh = first_mem.metadata.header_extra.get("c_rate_basis_mAh")
    c_basis_Ah = (c_basis_mAh * 1e-3) if c_basis_mAh else None

    # Derive first_direction from the first ACTIVE half-cycle of the merged, time-ordered data (ignore rest/OCV)
    active_mask = merged_df[CURRENT_COL].abs() > 1e-9
    if active_mask.any():
        first_active_current = float(merged_df.loc[active_mask, CURRENT_COL].iloc[0])
        derived_first_dir = "charge" if first_active_current > 0 else "discharge"
    else:
        derived_first_dir = "charge"

    segmented_df, detected_dir = segment_timeseries(
        merged_df,
        capacity_basis_Ah=c_basis_Ah,
        first_half_cycle=derived_first_dir,
    )

    # Build merged DatasetMetadata
    source_ids = [m.dataset_id for m in cycling_members]
    source_files = [m.metadata.source_filename for m in cycling_members]

    if isinstance(experiment, ExperimentGroup):
        exp_name = experiment.name
        exp_id = experiment.experiment_id
        base_name = experiment.base_name
        batch = experiment.batch
        cell_id = experiment.cell_id
        channel = experiment.channel
    else:
        exp_name = first_mem.metadata.header_extra.get("experiment_name") or first_mem.metadata.name
        exp_id = first_mem.metadata.header_extra.get("experiment_id", "")
        base_name = first_mem.metadata.header_extra.get("base_name", "")
        batch = first_mem.metadata.header_extra.get("batch")
        cell_id = first_mem.metadata.header_extra.get("cell_id")
        channel = first_mem.metadata.header_extra.get("channel")

    merged_metadata = DatasetMetadata(
        dataset_id=str(uuid.uuid4()),
        name=f"{exp_name}_merged",
        technique="cycling",
        instrument=first_mem.metadata.instrument,
        source_filename="; ".join(source_files),
        first_half_cycle=detected_dir,
        active_mass_g=first_mem.metadata.active_mass_g,
        mass_source=first_mem.metadata.mass_source,
        mass_confirmed=first_mem.metadata.mass_confirmed,
        area_cm2=first_mem.metadata.area_cm2,
        header_extra={
            "experiment_id": exp_id,
            "experiment_name": exp_name,
            "base_name": base_name,
            "source_dataset_ids": source_ids,
            "c_rate_basis_mAh": c_basis_mAh,
            "c_rate_basis_source": first_mem.metadata.header_extra.get("c_rate_basis_source", "none"),
            "batch": batch,
            "cell_id": cell_id,
            "channel": channel,
        },
    )

    return segmented_df, merged_metadata


def generate_linking_report(experiment: ExperimentGroup, output_path: str | Path) -> str:
    """Generate a Markdown linking report detailing the score breakdown and merge results."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    status_str = "AUTO-LINKED" if not experiment.is_ambiguous else "AMBIGUOUS (NEEDS CONFIRMATION)"

    lines = [
        f"# Experiment Linking Report: {experiment.name}",
        "",
        "## 1. Experiment Overview",
        f"- **Experiment ID:** `{experiment.experiment_id}`",
        f"- **Notebook ID:** `{experiment.notebook_id or 'N/A'}`",
        f"- **Display Name:** `{experiment.name}`",
        f"- **Base Name:** `{experiment.base_name}`",
        f"- **Batch:** `{experiment.batch or 'N/A'}`",
        f"- **Cell ID (Hardware):** `{experiment.cell_id or 'N/A'}`",
        f"- **Channel (Potentiostat):** `{experiment.channel or 'N/A'}`",
        f"- **Link Confidence:** {experiment.link_confidence:.3f} (Threshold: {AUTO_LINK_THRESHOLD})",
        f"- **Status:** **{status_str}**",
        f"- **Total Files Ingested:** {len(experiment.members)}",
        "",
        "## 2. Confidence Score Breakdown per Member",
        "| Member File | Seq | Tech | Time Interleaving (0.25) | Filename Pattern (0.20) | Channel (0.15) | Cell ID (0.15) | Batch (0.10) | Comp. Sign (0.10) | Meta Consistency (0.05) | Total Score | Notes |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    for m in experiment.members:
        sb = m.score_breakdown
        fn = m.metadata.source_filename
        seq = m.sequence_index if m.sequence_index is not None else "-"
        dup_tag = " [DUPLICATE]" if m.is_duplicate else ""
        if sb:
            lines.append(
                f"| `{fn}`{dup_tag} | {seq} | `{m.technique}` | {sb.time_interleaving:.2f} | "
                f"{sb.filename_pattern:.2f} | {sb.channel_match:.2f} | {sb.cell_id_match:.2f} | "
                f"{sb.batch_match:.2f} | {sb.complementary_sign:.2f} | {sb.metadata_consistency:.2f} | "
                f"**{sb.total_score:.3f}** | {sb.notes or 'OK'} |"
            )

    lines.extend(
        [
            "",
            "## 3. Duplicate Representation Resolution",
            "| Canonical File | Duplicate File | Shared Time Window | Action |",
            "|---|---|---|---|",
        ]
    )

    dups = [m for m in experiment.members if m.is_duplicate]
    if dups:
        for d in dups:
            canon = next((m for m in experiment.members if m.dataset_id == d.duplicate_of_id), None)
            canon_name = canon.metadata.source_filename if canon else "Unknown"
            lines.append(
                f"| `{canon_name}` | `{d.metadata.source_filename}` | {d.t_start_s / 3600:.2f}h – {d.t_end_s / 3600:.2f}h | Tagged duplicate; excluded from merge |"
            )
    else:
        lines.append("| None | None | N/A | No duplicate representations detected |")

    # 4. Merged dataset half-cycles
    if experiment.merged_dataset is not None:
        merged_df, merged_meta = experiment.merged_dataset
        lines.extend(
            [
                "",
                "## 4. Merged Cycling Dataset Half-Cycle Summary",
                f"- **Merged Dataset ID:** `{merged_meta.dataset_id}`",
                f"- **First Half-Cycle:** {merged_meta.first_half_cycle.title()}",
                f"- **Total Rows:** {len(merged_df)}",
                f"- **Total Cycles:** {int(merged_df[CYCLE_COL].max())}",
                "",
                "| Half-Cycle | Direction / Step Type | Cycle | Start Time (h) | End Time (h) | Duration (h) | Capacity (mAh) | C-rate |",
                "|---|---|---|---|---|---|---|---|",
            ]
        )

        for hc in range(1, int(merged_df[HALF_CYCLE_COL].max()) + 1):
            sub = merged_df[merged_df[HALF_CYCLE_COL] == hc]
            st = sub["step_type"].iloc[0]
            cyc = int(sub[CYCLE_COL].iloc[0])
            t0 = float(sub[TIME_COL].iloc[0]) / 3600.0
            t1 = float(sub[TIME_COL].iloc[-1]) / 3600.0
            dur = t1 - t0
            cap = float(sub[CAPACITY_COL].max()) * 1e3
            crate = float(sub["c_rate"].iloc[0])
            lines.append(f"| {hc} | `{st}` | {cyc} | {t0:.2f} | {t1:.2f} | {dur:.2f} | {cap:.5f} | {crate:.4f} |")

    # 5. Warnings
    lines.extend(
        [
            "",
            "## 5. Experiment Warnings",
        ]
    )
    if experiment.warnings:
        for w in experiment.warnings:
            lines.append(f"- ⚠️ {w}")
    else:
        lines.append("- None")

    content = "\n".join(lines) + "\n"
    path.write_text(content, encoding="utf-8")
    return content
