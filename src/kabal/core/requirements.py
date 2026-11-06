"""Requirements and warnings engine for Kabal plots and metadata editors.

Per PRD Section 10 and Section 11.4:
- Every plot declares its requirements. Evaluates dataset readiness before rendering:
  - READY: plot can be shown.
  - INFO: neutral/blue informational banner (e.g. control cell without active material).
  - WARNING: yellow banner (e.g. unconfirmed mass, specific capacity > 1.2 * theoretical).
  - BLOCKED: plot cannot be shown, action button offered.
- Field status determination for metadata editors:
  - RED: missing and required by an analysis (active mass always RED when missing;
    area and theoretical capacity are neutral optional until a plot requiring them is selected).
  - AMBER: read from file header or suggested from filename, not yet confirmed by user.
  - NORMAL: confirmed or entered by user.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)


@dataclass
class RequirementCheck:
    """Result of evaluating requirements for a plot or analysis."""

    status: str  # "READY", "INFO", "WARNING", "BLOCKED"
    message: str = ""
    action_type: str | None = None  # "enter_mass", "confirm_mass", "enter_area", etc.
    action_label: str | None = None
    missing_fields: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    excluded_datasets: list[tuple[str, str]] = field(default_factory=list)  # (dataset_id, reason)


def _get_meta_val(obj: Any, key: str, default: Any = None) -> Any:
    """Helper to extract property from either DatasetMetadata or experiment dictionary."""
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def effective_theoretical_capacity(meta: Any) -> float | None:
    """The theoretical capacity every calculation uses (``core.analysis.rate.resolve_one_c``): the catalog's
    ``effective_theoretical_capacity_mAh_g`` when present, else the stored value unless it came from a file."""
    if isinstance(meta, dict) and "effective_theoretical_capacity_mAh_g" in meta:
        return meta.get("effective_theoretical_capacity_mAh_g")
    source = _get_meta_val(meta, "theoretical_capacity_source", "none")
    return None if source == "file" else _get_meta_val(meta, "theoretical_capacity_mAh_g")


def evaluate_dataset_for_plot(
    plot_type: str,
    df: pd.DataFrame,
    meta: DatasetMetadata | dict[str, Any],
    reference_mass_g: float | None = None,
) -> RequirementCheck:
    """Evaluate requirements for a single dataset against a specific plot type."""
    # 1. Base check: time, voltage, current must exist and have usable data
    for col in [TIME_COL, VOLTAGE_COL, CURRENT_COL]:
        if col not in df.columns or df[col].dropna().empty:
            return RequirementCheck(
                status="BLOCKED",
                message="File has no usable voltage/current data.",
                missing_fields=[col],
            )

    # 2. Control cell check
    is_control = _get_meta_val(meta, "cell_role", "active") == "control"
    active_mass = _get_meta_val(meta, "active_mass_g")
    area_val = _get_meta_val(meta, "area_cm2")

    # 3. Check according to plot type
    if plot_type == "nominal_profile":
        # Base requirements met
        pass

    elif plot_type == "specific_profile":
        if is_control and reference_mass_g is None:
            return RequirementCheck(
                status="BLOCKED",
                message=(
                    "Control cell has no active material. "
                    "Select reference mass (e.g. composite mass) to display specific capacity."
                ),
                action_type="select_reference_mass",
                action_label="Select reference mass",
                missing_fields=["reference_mass"],
            )

        eff_mass = reference_mass_g if is_control else active_mass
        if eff_mass is None or eff_mass <= 0:
            return RequirementCheck(
                status="BLOCKED",
                message="Active mass not found in this file.",
                action_type="enter_mass",
                action_label="Enter mass",
                missing_fields=["active_mass_g"],
            )

    elif plot_type == "areal_profile":
        if area_val is None or area_val <= 0:
            return RequirementCheck(
                status="BLOCKED",
                message="Electrode area unknown.",
                action_type="enter_area",
                action_label="Enter area",
                missing_fields=["area_cm2"],
            )

    elif plot_type == "dq_dv_nominal":
        if HALF_CYCLE_COL not in df.columns or df[HALF_CYCLE_COL].max() < 1:
            return RequirementCheck(
                status="BLOCKED",
                message="dQ/dV requires at least 1 complete CC half-cycle.",
                missing_fields=["half_cycle"],
            )

    elif plot_type == "dq_dv_specific":
        if HALF_CYCLE_COL not in df.columns or df[HALF_CYCLE_COL].max() < 1:
            return RequirementCheck(
                status="BLOCKED",
                message="dQ/dV requires at least 1 complete CC half-cycle.",
                missing_fields=["half_cycle"],
            )
        eff_mass = reference_mass_g if is_control else active_mass
        if eff_mass is None or eff_mass <= 0:
            return RequirementCheck(
                status="BLOCKED",
                message="Active mass not found in this file.",
                action_type="enter_mass",
                action_label="Enter mass",
                missing_fields=["active_mass_g"],
            )

    elif plot_type == "dq_dv_areal":
        if HALF_CYCLE_COL not in df.columns or df[HALF_CYCLE_COL].max() < 1:
            return RequirementCheck(
                status="BLOCKED",
                message="dQ/dV requires at least 1 complete CC half-cycle.",
                missing_fields=["half_cycle"],
            )
        if area_val is None or area_val <= 0:
            return RequirementCheck(
                status="BLOCKED",
                message="Electrode area unknown.",
                action_type="enter_area",
                action_label="Enter area",
                missing_fields=["area_cm2"],
            )

    elif plot_type in [
        "coulombic_efficiency",
        "energy_efficiency",
        "efficiency_nominal",
        "efficiency_specific",
        "efficiency_areal",
        "retention_nominal",
        "retention_specific",
        "retention_areal",
    ]:
        if CYCLE_COL not in df.columns or df[CYCLE_COL].max() < 1:
            return RequirementCheck(
                status="BLOCKED",
                message="Efficiency plots require at least 1 complete cycle.",
                missing_fields=["cycle"],
            )

        if plot_type in ["efficiency_specific", "retention_specific"]:
            if is_control and reference_mass_g is None:
                return RequirementCheck(
                    status="BLOCKED",
                    message=(
                        "Control cell has no active material. "
                        "Select reference mass (e.g. composite mass) to display specific capacity."
                    ),
                    action_type="select_reference_mass",
                    action_label="Select reference mass",
                    missing_fields=["reference_mass"],
                )
            eff_mass = reference_mass_g if is_control else active_mass
            if eff_mass is None or eff_mass <= 0:
                return RequirementCheck(
                    status="BLOCKED",
                    message="Active mass not found in this file.",
                    action_type="enter_mass",
                    action_label="Enter mass",
                    missing_fields=["active_mass_g"],
                )

        elif plot_type in ["efficiency_areal", "retention_areal"]:
            if area_val is None or area_val <= 0:
                return RequirementCheck(
                    status="BLOCKED",
                    message="Electrode area unknown.",
                    action_type="enter_area",
                    action_label="Enter area",
                    missing_fields=["area_cm2"],
                )

    # 4. Warnings and Info checks
    theo_cap = effective_theoretical_capacity(meta)
    if (
        plot_type in ["specific_profile", "dq_dv_specific", "efficiency_specific", "retention_specific"]
        and active_mass
        and theo_cap
        and CAPACITY_COL in df.columns
        and not df.empty
    ):
        max_cap_Ah = float(df[CAPACITY_COL].max())
        spec_cap_mAh_g = (max_cap_Ah * 1000.0) / active_mass
        if spec_cap_mAh_g > 1.20 * theo_cap:
            pct = ((spec_cap_mAh_g - theo_cap) / theo_cap) * 100.0
            return RequirementCheck(
                status="WARNING",
                message=(
                    f"Specific capacity exceeds theoretical by {pct:.0f} % — "
                    "check mass, voltage window and reaction mechanism."
                ),
                action_type="edit_metadata",
                action_label="Review metadata",
            )

    # Check unconfirmed mass read from file
    mass_src = _get_meta_val(meta, "active_mass_source") or _get_meta_val(meta, "mass_source", "none")
    mass_conf = bool(_get_meta_val(meta, "active_mass_confirmed") or _get_meta_val(meta, "mass_confirmed"))
    if (
        plot_type in ["specific_profile", "dq_dv_specific", "efficiency_specific", "retention_specific"]
        and mass_src == "file"
        and not mass_conf
        and active_mass is not None
    ):
        mass_mg = active_mass * 1000.0
        return RequirementCheck(
            status="WARNING",
            message=f"Mass read from file header ({mass_mg:.3f} mg) — please confirm.",
            action_type="confirm_mass",
            action_label="Confirm mass",
        )

    # Check control cell info
    if is_control:
        return RequirementCheck(
            status="INFO",
            message="Control cell — no active material.",
        )

    return RequirementCheck(status="READY", message="Ready to display.")


def evaluate_plot_requirements(
    plot_type: str,
    datasets: list[tuple[pd.DataFrame, DatasetMetadata | dict[str, Any]]],
    reference_mass_g: float | None = None,
) -> RequirementCheck:
    """Evaluate requirements for a collection of selected datasets for a given plot type.

    Per PRD Section 10:
    - When several datasets are selected and only some meet requirements, plot those
      and list the excluded ones with the reason.
    - If none meet requirements, returns BLOCKED with reasons.
    """
    if not datasets:
        return RequirementCheck(
            status="BLOCKED",
            message="No dataset selected.",
        )

    ready_count = 0
    excluded: list[tuple[str, str]] = []
    warnings: list[str] = []
    infos: list[str] = []
    action_type = None
    action_label = None

    from kabal.core.linking import disambiguate_experiment_labels, format_base_experiment_label

    all_metas = [meta if isinstance(meta, dict) else meta.__dict__ for _, meta in datasets]
    label_map = disambiguate_experiment_labels(all_metas)

    for df, meta in datasets:
        eid = str(_get_meta_val(meta, "experiment_id") or "")
        if eid and eid in label_map:
            item_name = label_map[eid]
        else:
            base_lbl = format_base_experiment_label(meta)
            if base_lbl and base_lbl != "Unnamed Experiment":
                item_name = base_lbl
            else:
                item_name = str(_get_meta_val(meta, "name") or _get_meta_val(meta, "source_filename") or eid or "Item")

        res = evaluate_dataset_for_plot(plot_type, df, meta, reference_mass_g=reference_mass_g)
        if res.status == "BLOCKED":
            excluded.append((item_name, res.message))
            if action_type is None and res.action_type:
                action_type = res.action_type
                action_label = res.action_label
        elif res.status == "WARNING":
            ready_count += 1
            warnings.append(f"{item_name}: {res.message}")
            if action_type is None and res.action_type:
                action_type = res.action_type
                action_label = res.action_label
        elif res.status == "INFO":
            ready_count += 1
            infos.append(f"{item_name}: {res.message}")
        else:
            ready_count += 1

    # If all datasets blocked
    if ready_count == 0:
        msg = excluded[0][1] if len(excluded) == 1 else "None of the selected datasets meet requirements."
        return RequirementCheck(
            status="BLOCKED",
            message=msg,
            action_type=action_type,
            action_label=action_label,
            excluded_datasets=excluded,
        )

    # If some blocked and some ready
    if excluded:
        excluded_summary = "; ".join(f"{name} ({reason})" for name, reason in excluded)
        warn_msg = f"{len(excluded)} dataset(s) excluded: {excluded_summary}"
        return RequirementCheck(
            status="WARNING",
            message=warn_msg,
            excluded_datasets=excluded,
        )

    # If any warnings exist
    if warnings:
        return RequirementCheck(
            status="WARNING",
            message=warnings[0],
            action_type=action_type,
            action_label=action_label,
            details=warnings,
        )

    # If any info exists
    if infos:
        return RequirementCheck(
            status="INFO",
            message=infos[0],
            details=infos,
        )

    return RequirementCheck(status="READY", message="Ready to display.")


def get_field_status(
    field_name: str,
    meta: DatasetMetadata | dict[str, Any],
    active_plot_type: str | None = None,
) -> tuple[str, str]:
    """Determine visual status for a metadata field per PRD Section 11.4 and Phase 4 refinement.

    Returns:
        (status, description) where status is "RED", "AMBER", or "NORMAL".
    """
    if isinstance(meta, DatasetMetadata):
        d = meta.__dict__
    else:
        d = meta

    if field_name == "active_mass_g":
        confirmed = bool(d.get("active_mass_confirmed") or d.get("mass_confirmed", False))
        source = d.get("active_mass_source") or d.get("mass_source", "none")
        val = d.get("active_mass_g")

        if confirmed or source == "user":
            return "NORMAL", "Confirmed by user"
        if source == "conflict":
            val_str = f" ({val * 1000.0:.3f} mg)" if val is not None else ""
            return "AMBER", f"Conflict among member files{val_str}, unconfirmed"
        if source == "formulation" and val is not None and val > 0:
            return "AMBER", f"Derived from composite mass × CAM % of the formulation ({val * 1000.0:.3f} mg), unconfirmed"
        if (source == "file" or not confirmed) and val is not None and val > 0:
            return "AMBER", f"From file header ({val * 1000.0:.3f} mg), unconfirmed"
        if val is None or val <= 0:
            return "RED", "Missing and required for specific capacity"
        return "NORMAL", ""

    elif field_name == "area_cm2":
        val = d.get("area_cm2")
        confirmed = bool(d.get("area_confirmed", False))
        source = d.get("area_source", "none")
        if confirmed or source == "user":
            return "NORMAL", "Confirmed by user"
        if source == "conflict":
            val_str = f" ({val} cm²)" if val is not None else ""
            return "AMBER", f"Conflict among member files{val_str}, unconfirmed"
        if val is not None and val > 0:
            return "AMBER", f"From file header ({val} cm²), unconfirmed"
        # Area is missing: only RED if currently active plot requires it
        if active_plot_type in ("areal_profile", "dq_dv_areal"):
            return "RED", "Missing and required for areal capacity"
        return "NORMAL", "Optional"

    elif field_name == "theoretical_capacity_mAh_g":
        # Phase 12 (2026-11-05): one source of truth, the experiment's typed value > the composition dictionary. A value read from an
        # EC-Lab file (battery capacity ÷ mass) is never a suggestion to confirm: it is not used.
        val = d.get("theoretical_capacity_mAh_g")
        source = d.get("theoretical_capacity_source", "none")
        eff_src = d.get("effective_theoretical_capacity_source")
        eff = d.get("effective_theoretical_capacity_mAh_g")
        if source == "conflict":
            val_str = f" ({val} mAh/g)" if val is not None else ""
            return "AMBER", f"Conflict among member files{val_str}, unconfirmed"
        if eff_src == "composition" and eff:
            return "NORMAL", f"From the composition dictionary ({eff:g} mAh/g); type a value to override it for this experiment"
        if val is not None and val > 0 and source not in ("file", "none"):
            return "NORMAL", "Typed for this experiment"
        if val is not None and val > 0 and source == "file":
            return "NORMAL", f"The EC-Lab file says {val:.2f} mAh/g (battery capacity ÷ mass): not used. Set the composition's capacity"
        if active_plot_type == "c_rate_theoretical":
            return "RED", "Required for theoretical C-rate basis"
        return "NORMAL", "Optional"

    elif field_name in ["batch", "cell_id"]:
        confirmed = bool(d.get(f"{field_name}_confirmed", False))
        source = d.get(f"{field_name}_source", "none")
        val = d.get(field_name)

        if confirmed or source == "user":
            return "NORMAL", "Confirmed by user"
        if source == "filename" and val:
            return "AMBER", f"Suggested from filename ({val})"
        return "NORMAL", ""

    elif field_name == "start_date":
        confirmed = bool(d.get("start_date_confirmed", False))
        source = d.get("start_date_source", "none")
        val = d.get("start_date")

        if confirmed or source == "user":
            return "NORMAL", "Confirmed by user"
        if source == "file" and val:
            return "AMBER", f"From file ({val}), unconfirmed"
        if val:
            return "NORMAL", ""
        return "NORMAL", "Acquisition start date"

    return "NORMAL", ""
