"""Core domain models, parsers, and battery cycling analytics.

Note: Modules in core must remain purely computational and never import Panel,
DuckDB, or any UI/storage components.
"""

from kabal.core.detect import detect_file_format, detect_technique
from kabal.core.model import (
    C_RATE_COL,
    CANONICAL_COLUMNS,
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    ENERGY_COL,
    FREQ_COL,
    HALF_CYCLE_COL,
    MINUS_Z_IM_COL,
    MINUS_Z_WE_CE_IM_COL,
    PHASE_COL,
    STEP_INDEX_COL,
    STEP_TYPE_COL,
    TIME_COL,
    VOLTAGE_COL,
    Z_IM_COL,
    Z_MOD_COL,
    Z_RE_COL,
    Z_WE_CE_RE_COL,
    DatasetMetadata,
    EISPoint,
    EISSpectrum,
    compute_file_sha256,
    compute_timeseries_fingerprint,
)
from kabal.core.parsers import parse_file
from kabal.core.requirements import (
    RequirementCheck,
    evaluate_dataset_for_plot,
    evaluate_plot_requirements,
    get_field_status,
)
from kabal.core.segmentation import segment_timeseries

__all__ = [
    "CANONICAL_COLUMNS",
    "CAPACITY_COL",
    "CURRENT_COL",
    "CYCLE_COL",
    "C_RATE_COL",
    "ENERGY_COL",
    "FREQ_COL",
    "HALF_CYCLE_COL",
    "MINUS_Z_IM_COL",
    "MINUS_Z_WE_CE_IM_COL",
    "PHASE_COL",
    "STEP_INDEX_COL",
    "STEP_TYPE_COL",
    "TIME_COL",
    "VOLTAGE_COL",
    "Z_IM_COL",
    "Z_MOD_COL",
    "Z_RE_COL",
    "Z_WE_CE_RE_COL",
    "DatasetMetadata",
    "EISPoint",
    "EISSpectrum",
    "RequirementCheck",
    "compute_file_sha256",
    "compute_timeseries_fingerprint",
    "detect_file_format",
    "detect_technique",
    "evaluate_dataset_for_plot",
    "evaluate_plot_requirements",
    "get_field_status",
    "parse_file",
    "segment_timeseries",
]



