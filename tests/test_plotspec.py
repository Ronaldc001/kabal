"""Phase 10 step 10.1: PlotSpec schema, canonical JSON, validation, migration, provenance (pure core module)."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from typing import Any

import pytest

from kabal.core import plotspec as ps
from kabal.core.analysis import drt_display, eis_select, lin_kk
from kabal.core.plotspec import ExperimentRef, PlotSpec

IDS = ["EXP-0003", "EXP-0005"]


def _refs(*ids: str) -> list[ExperimentRef]:
    return [ExperimentRef(i, f"name of {i}") for i in ids]


# ------------------------------------------------------------------------------------------------------ examples per kind

XRD_PROC = {
    "background_scan_id": None,
    "background_scale": 1.0,
    "strip_ka2": False,
    "ka2_ratio": None,
    "baseline": "none",
    "poly_order": 3,
    "poly_iterations": 30,
    "snip_iterations": 60,
    "arpls_lambda": 100000.0,
    "arpls_ratio": 0.001,
    "smooth": False,
    "smooth_window": 11,
    "smooth_order": 3,
    "normalise": "none",
    "norm_peak_two_theta": None,
    "norm_window": None, "norm_window_q": None,
}

EXAMPLES: dict[str, dict[str, Any]] = {
    "profile": {
        "experiments": [{"id": "EXP-0003", "name": "B23 · T02"}, {"id": "EXP-0005", "name": "B22 · ZQ6"}],
        "cycles": {"mode": "pick", "one": 1, "pick": "1, 5, 10-20"},
        "direction": "both",
        "units": {"capacity_mode": "specific"},
        "analysis": {"rate": {"steps": ["rate:2e-06", "post_rate:1e-06"], "match_by": "c_rate", "cycles_per_step": "last", "pick": "", "current_format": "auto"}, "cycle_origins": {}, "potential_window": {"low": None, "high": None, "scale": "reference"},
                     "branches": {"mode": "separate", "charge": "2", "discharge": "1, 3-5"}},  # round 1123b: the cycles of each branch
        "display": {"color_by": "experiment", "show_all_cycles": False, "show_grid": False, "legend_position": "auto"},
    },
    "dqdv": {
        "experiments": [{"id": "EXP-0005", "name": "B22 · ZQ6"}],
        "cycles": {"mode": "one", "one": 2, "pick": ""},
        "direction": "discharge",
        "units": {"capacity_mode": "specific"},
        "analysis": {
            "rate": {"steps": [], "match_by": "c_rate", "cycles_per_step": "all", "pick": "", "current_format": "auto"},
            "cycle_origins": {},
            "potential_window": {"low": 1.0, "high": None, "scale": "li"},
            "branches": {"mode": "same", "charge": "", "discharge": ""},
            "delta_v_mV": 2.0,
            "smoothing_window_mV": 10.0,
            "savgol_order": 3,
            "peak_prominence": 0.05,
            "max_peaks": 3,
        },
        "display": {"color_by": "experiment", "show_all_cycles": False, "show_grid": False, "show_peaks": True, "legend_position": "auto"},
    },
    "capacity_ce": {
        "experiments": [{"id": "EXP-0003", "name": "B23 · T02"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {"rate": {"steps": ["rate:5e-06"], "match_by": "c_rate", "cycles_per_step": "pick", "pick": "1, last", "current_format": "auto"}, "cycle_origins": {"EXP-0003": {"cycle": 2}}, "potential_window": {"low": 1.0, "high": 2.0, "scale": "reference"}},
        "display": {
            "show_ce": True,
            "ce_autoscale": False,
            "ce_range": [80.0, 102.0],
            "show_incomplete_cycles": False,
            "show_earlier_cycles": False,
            "connect_steps": False,
            "show_rate_bands": True,
            "color_by": "experiment",
            "show_grid": False,
            "legend_position": "auto",
        },
    },
    "retention": {
        "experiments": [{"id": "EXP-0003", "name": "B23 · T02"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "discharge",
        "units": {"capacity_mode": "nominal"},
        "analysis": {"rate": {"steps": [], "match_by": "c_rate", "cycles_per_step": "all", "pick": "", "current_format": "auto"}, "reference_cycle": 1, "retention_basis": "discharge",
                     "skip_partial_first": True, "reference_cycles": {"EXP-0001": {"cycle": 2}}, "cycle_origins": {}, "potential_window": {"low": None, "high": None, "scale": "reference"}},
        "display": {"show_incomplete_cycles": False, "show_earlier_cycles": False, "connect_steps": False, "color_by": "experiment", "show_grid": False, "legend_position": "auto"},
    },
    "rate_summary": {  # Phase 12e (spec v3): the Rate capability card
        "experiments": [{"id": "EXP-0001", "name": "PROJA-3"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "discharge",
        "units": {"capacity_mode": "specific"},
        "analysis": {"retention_mode": "step_first_cycle", "cycle_origins": {}, "potential_window": {"low": None, "high": 2.5, "scale": "reference"}},
        "display": {"show_retention": True, "show_grid": False},
    },
    "nyquist": {
        "experiments": [{"id": "EXP-0003", "name": "B23 · T02"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "spectra": {
            "by": "filter",
            "filter": {"mode": "potential_window", "target_V": 2.1, "tol_V": 0.05},
            "select": {"mode": "all", "one": 1, "pick": ""},
        },
        "analysis": {
            "kk": {"threshold_pct": 1.0, "exclude_flagged": False, "exclude_mode": "ends", "c0_mode": "auto", "c": 0.85, "fit_type": "complex"}
        },
        "display": {
            "normalize_area": False,
            "equal_axes": True,
            "exclude_negative_z_re": False,
            "max_z_re": None,
            "frequency_markers": {
                "mode": "none",
                "custom": "1 MHz, 100 kHz, 1 kHz, 1 Hz, 0.1 Hz",
                "label_on": "first_spectrum_only",
            },
            "show_grid": False,
            "legend_position": "auto",
        },
    },
    "bode": {
        "experiments": [{"id": "EXP-0003", "name": "B23 · T02"}, {"id": "EXP-0005", "name": "B22 · ZQ6"}],
        "cycles": {"mode": "pick", "one": 1, "pick": "1, 10"},
        "direction": "discharge",
        "units": {"capacity_mode": "nominal"},
        "spectra": {
            "by": "cycles",
            "filter": {"mode": "all", "target_V": None, "tol_V": 0.05},
            "select": {"mode": "all", "one": 1, "pick": ""},
        },
        "analysis": {
            "kk": {"threshold_pct": 1.0, "exclude_flagged": True, "exclude_mode": "ends", "c0_mode": "auto", "c": 0.85, "fit_type": "complex"}
        },
        "display": {"normalize_area": True, "show_grid": False},
    },
    "kk": {
        "experiments": [{"id": "EXP-0005", "name": "B22 · ZQ6"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "spectra": {
            "by": "filter",
            "filter": {"mode": "after_discharge", "target_V": None, "tol_V": 0.05},
            "select": {"mode": "one", "one": 2, "pick": ""},
        },
        "analysis": {
            "kk": {"threshold_pct": 2.0, "exclude_flagged": False, "exclude_mode": "ends", "c0_mode": "on", "c": 0.85, "fit_type": "complex"}
        },
        "display": {"show_grid": False, "legend_position": "auto"},
    },
    "drt_overlay": {
        "experiments": [{"id": "EXP-0005", "name": "B22 · ZQ6"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "spectra": {
            "by": "filter",
            "filter": {"mode": "after_discharge", "target_V": None, "tol_V": 0.05},
            "select": {"mode": "all", "one": 1, "pick": ""},
        },
        "analysis": {
            "kk": {"threshold_pct": 1.0, "exclude_flagged": False, "exclude_mode": "ends", "c0_mode": "auto", "c": 0.85, "fit_type": "complex"},
            "drt": {"method": "tr_rbf", "lambda_mode": "gcvtol", "lam": None, "same_lambda": True},
        },
        "display": {"show_sensitivity": False, "show_peaks": True, "show_grid": False, "legend_position": "auto"},
    },
    "drt_cascade": {
        "experiments": [{"id": "EXP-0005", "name": "B22 · ZQ6"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "spectra": {
            "by": "filter",
            "filter": {"mode": "all", "target_V": None, "tol_V": 0.05},
            "select": {"mode": "all", "one": 1, "pick": ""},
        },
        "analysis": {
            "kk": {"threshold_pct": 1.0, "exclude_flagged": False, "exclude_mode": "ends", "c0_mode": "auto", "c": 0.85, "fit_type": "complex"},
            "drt": {"method": "tr_rbf", "lambda_mode": "gcvtol", "lam": None, "same_lambda": True},
        },
        "display": {
            "offset": None,
            "normalize": False,
            "tau_min": None,
            "tau_max": None,
            "show_peaks": True,
            "show_grid": False,
        },
    },
    "drt_heatmap": {
        "experiments": [{"id": "EXP-0005", "name": "B22 · ZQ6"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "spectra": {
            "by": "filter",
            "filter": {"mode": "all", "target_V": None, "tol_V": 0.05},
            "select": {"mode": "all", "one": 1, "pick": ""},
        },
        "analysis": {
            "kk": {"threshold_pct": 1.0, "exclude_flagged": False, "exclude_mode": "ends", "c0_mode": "auto", "c": 0.85, "fit_type": "complex"},
            "drt": {"method": "tr_rbf", "lambda_mode": "gcvtol", "lam": None, "same_lambda": True},
        },
        "display": {
            "x_mode": "cycle",
            "true_spacing": False,
            "color_scale": "sqrt",
            "normalize_per_spectrum": False,
            "tau_min": None,
            "tau_max": None,
            "include_before": True,
            "show_peaks": False,
            "show_grid": False,
        },
    },
    "drt_tracking": {
        "experiments": [{"id": "EXP-0003", "name": "B23 · T02"}, {"id": "EXP-0005", "name": "B22 · ZQ6"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "spectra": {
            "by": "cycles",
            "filter": {"mode": "all", "target_V": None, "tol_V": 0.05},
            "select": {"mode": "all", "one": 1, "pick": ""},
        },
        "analysis": {
            "kk": {"threshold_pct": 1.0, "exclude_flagged": False, "exclude_mode": "ends", "c0_mode": "auto", "c": 0.85, "fit_type": "complex"},
            "drt": {"method": "tr_rbf", "lambda_mode": "gcvtol", "lam": None, "same_lambda": True},
            "tracking": {"gate_decades": 0.25, "max_gap": 1, "fade_share": 0.5, "include_before": False},
        },
        "display": {"y_mode": "tau", "x_mode": "cycle", "track_match": "by_name", "show_grid": False},
    },
    "xrd_pattern": {
        "experiments": [{"id": "XRD-0001", "name": "PSD7010 pristine"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC),
            "data": "raw",
            "version": {"id": "V1", "name": "SNIP 60", "created_at": "2026-10-27T10:00:00"},
            "identify": {"enabled": False, "tolerance_deg": 0.15, "zero_shift_deg": 0.0, "k": 5, "use_intensity": True, "threshold": 0.5, "known": [], "shown": [], "internal_standard": None, "semiquant": "share", "semiquant_x": "bars", "show_unidentified": None, "hidden": [], "sensitivity": 4.0, "min_width_deg": 0.05, "track": True, "include_weak": False, "weak_style": "hollow"},
        },
        "display": {
            "axis": "d", "norm_window": None, "norm_window_q": None,
            "window": [20.0, 30.0],
            "log_y": False,
            "show_peaks": True,
            "peak_prominence": 0.01,
            "peak_min_distance": 0.2,
            "peak_poisson_k": 3.0,
            "show_fits": True,
            "fit_window": 0.8,
            "fit_mode": "peak",
            "references": ["REF-ab12cd34"],
            "show_sticks": True,
            "stick_height": 1.0, "stick_scale": "linear", "stick_min": 10.0, "panel_height": "medium", "guides": [], "guide_pct": 5.0,
            "show_raw": False,
            "show_grid": False,
            "legend_position": "auto",
        },
    },
    "xrd_compare": {
        "experiments": [{"id": "XRD-0001", "name": "a"}, {"id": "XRD-0002", "name": "b"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC, normalise="max"),
            "raw_scans": ["XRD-0002"],
            "patterns": [],
            "scan_processing": {"XRD-0001": dict(XRD_PROC, baseline="snip"), "XRD-0002": dict(XRD_PROC)},
        },
        "display": {
            "axis": "2theta", "norm_window": None, "norm_window_q": None,
            "window": None,
            "log_y": True,
            "normalise": "max",
            "references": ["REF-ab12cd34", "scan:XRD-0003"],
            "show_sticks": True,
            "stick_height": 1.0, "stick_scale": "linear", "stick_min": 10.0, "panel_height": "medium", "guides": [], "guide_pct": 5.0,
            "measured_mode": "pattern",
            "show_grid": False,
            "legend_position": "auto",
        },
    },
    "xrd_cascade": {
        "experiments": [{"id": "XRD-0001", "name": "a"}, {"id": "XRD-0002", "name": "b"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC, baseline="snip"),
            "raw_scans": [],
            "patterns": [],
            "scan_processing": {"XRD-0001": dict(XRD_PROC, baseline="snip")},
            "identify": {"enabled": True, "tolerance_deg": 0.15, "zero_shift_deg": 0.02, "k": 5, "use_intensity": False, "threshold": 0.4, "known": ["REF-ab12cd34"], "shown": [], "internal_standard": "REF-ab12cd34", "semiquant": "standard", "semiquant_x": "path", "show_unidentified": True, "hidden": ["scan:XRD-0002"], "sensitivity": 6.0, "min_width_deg": 0.08, "track": False, "include_weak": True, "weak_style": "same"},
        },
        "display": {
            "axis": "Q", "norm_window": None, "norm_window_q": None,
            "window": None,
            "log_y": False,
            "normalise": "scan",
            "offset": 0.5,
            "y_scale": 5.0,  # 1123c: "Vertical scale ×"
            "clip_next": True,
            "show_scale": True,  # 1123i: "Show vertical scale factor"
            "references": ["REF-ab12cd34", "scan:XRD-0002"],
            "show_sticks": False,  # 1123e: "Reference sticks: Hide"
            "stick_height": 3.0, "stick_scale": "sqrt", "stick_min": 15.0, "panel_height": "large", "guides": ["REF-ab12cd34"], "guide_pct": 8.0,  # 1123i
            "measured_mode": "pattern",
            "order": "path",
            "path_direction": "charge_first",
            "y_labels": "potential",
            "label_text": "potential",
            "side_names": True,
            "show_grid": False,
        },
    },
    "xrd_diff": {
        "experiments": [{"id": "XRD-0001", "name": "pristine"}, {"id": "XRD-0002", "name": "charged"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC, baseline="snip"),
            "raw_scans": [],
            "patterns": [],
            "scan_processing": {},
            "diff": {"reference_scan_id": "XRD-0001", "align": False, "smooth": 0},
        },
        "display": {"axis": "2theta", "norm_window": None, "norm_window_q": None, "window": [20.0, 40.0], "log_y": False, "normalise": "max", "show_grid": False},
    },
    "xrd_soc": {
        "experiments": [{"id": "XRD-0001", "name": "a"}, {"id": "XRD-0002", "name": "b"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC, normalise="max"),
            "raw_scans": [],
            "patterns": [],
            "scan_processing": {},
            "profile": {"experiment_id": "EXP-0001", "cycle": 2, "direction": "discharge"},
            "identify": {"enabled": False, "tolerance_deg": 0.15, "zero_shift_deg": 0.0, "k": 5, "use_intensity": True, "threshold": 0.5, "known": [], "shown": [], "internal_standard": None, "semiquant": "share", "semiquant_x": "bars", "show_unidentified": None, "hidden": [], "sensitivity": 4.0, "min_width_deg": 0.05, "track": True, "include_weak": False, "weak_style": "hollow"},
        },
        "display": {
            "axis": "2theta", "norm_window": None, "norm_window_q": None,
            "window": [15.0, 35.0],
            "normalise": "max",
            "references": ["REF-ab12cd34"],
            "show_sticks": True,
            "stick_height": 1.0, "stick_scale": "linear", "stick_min": 10.0, "panel_height": "medium", "guides": [], "guide_pct": 5.0,
            "measured_mode": "sticks",
            "order": "acquisition",
            "path_direction": "auto",
            "y_labels": "name",
            "label_text": "full_name",
            "side_names": False,
            "y_scale": 1.0,  # 1123c: the default ×1
            "clip_next": False,
            "show_scale": False,
            "show_grid": False,
        },
    },
    "xrd_heatmap": {
        "experiments": [{"id": "XRD-0001", "name": "a"}, {"id": "XRD-0002", "name": "b"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC),
            "raw_scans": [],
            "patterns": [],
            "scan_processing": {},
            "heatmap": {"normalise": "peak", "ref_two_theta": 28.4, "range": None, "ref_window": None, "ref_window_q": None, "clip_pct": 99.0,
                        "mode": "intensity", "ref_scan_id": None, "column_norm": False, "noise_k": 3.0,
                        "saturate_pct": 100.0, "colour_mode": "single", "split_pct": 20.0},
        },
        "display": {"axis": "2theta", "window": None, "color_scale": "sqrt", "order": "potential", "path_direction": "discharge_first",
                    "y_labels": "intensity", "label_text": "display_name", "show_grid": False},
    },
    "xrd_operando": {
        "experiments": [
            {"id": "XRD-0001", "name": "a"},
            {"id": "XRD-0002", "name": "b"},
            {"id": "XRD-0003", "name": "c"},
        ],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC, baseline="arpls"),
            "raw_scans": [],
            "patterns": [],
            "scan_processing": {},
        },
        "display": {
            "window": [15.0, 35.0],
            "y_mode": "time",
            "color_scale": "sqrt",
            "show_voltage": True,
            "show_grid": False,
        },
    },
    "xrd_peak_track": {
        "experiments": [
            {"id": "XRD-0001", "name": "a"},
            {"id": "XRD-0002", "name": "b"},
            {"id": "XRD-0003", "name": "c"},
        ],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC, baseline="poly"),
            "raw_scans": [],
            "patterns": [],
            "scan_processing": {},
            "tracking": {"center": 28.4, "window_deg": 1.0, "gate_deg": 0.3, "max_gap": 2},
        },
        "display": {"x_mode": "potential", "show_grid": False},
    },
    "xrd_phase_evol": {
        "experiments": [
            {"id": "XRD-0001", "name": "a"},
            {"id": "XRD-0002", "name": "b"},
            {"id": "XRD-0003", "name": "c"},
        ],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC, baseline="snip"),
            "raw_scans": [],
            "patterns": ["XRD-0001|V1|SNIP 60"],
            "scan_processing": {},
            "evolution": {"window_deg": 0.8, "normalise": "first"},
        },
        "display": {"x_mode": "potential", "references": ["REF-ab12cd34"], "path_direction": "auto", "show_grid": False},
    },
    "xrd_window_track": {  # 2026-11-17: named 2θ windows tracked across a series
        "experiments": [{"id": "XRD-0001", "name": "a"}, {"id": "XRD-0002", "name": "b"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "processing": dict(XRD_PROC, baseline="snip"), "raw_scans": [], "patterns": [], "scan_processing": {},
            "windows": ["LPSCl: 29.5–30.5", "V2S3: 15.0–16.0"], "ref_window": [29.5, 30.5], "windows_q": [], "ref_window_q": None, "relative_to_ref": True,
        },
        "display": {"x_mode": "path", "axis": "2theta", "show_grid": False},
    },
    "xps_overlay": {  # Phase 14f (spec v4): one XPS region across sample entries
        "experiments": [{"id": "XPS-0001", "name": "B21_prist_01"}, {"id": "XPS-0002", "name": "B21_21V_Ch_01"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "samples": ["XPS-0001", "XPS-0002"], "line": "S 2p", "show": "data", "normalise": "max",
            "align": {"mode": "peak", "window": [160.0, 163.0], "target": "first", "target_eV": None},
            "snapshot": {"XPS-0001": {"key": "XPS-0001:2", "shift": 2.8}, "XPS-0002": {"key": "XPS-0002:2", "shift": 2.6}},
            "pass_energy": 27.0,  # 2026-11-22: the pass energy shown (None in plots saved before: each copy in use)
            "xps_analysis": "",  # 2026-11-21: "" = the ★ primary analysis of each sample
        },
        "display": {"show_grid": False},
    },
    "xps_stack": {
        "experiments": [{"id": "XPS-0001", "name": "a"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "samples": ["XPS-0001"], "line": "C 1s", "show": "subtracted", "normalise": "area",
            "align": {"mode": "off", "window": None, "target": "typed", "target_eV": 284.8},
            "snapshot": {"XPS-0001": {"key": "XPS-0001:1", "shift": 0.0, "be": [284.0, 285.0], "y": [10.0, 12.5]}},
            "pass_energy": None, "xps_analysis": "Three doublets",  # a named analysis of each sample (its primary where a sample has none of that name)
        },
        "display": {"offset": 0.5, "show_grid": True},
    },
    "xps_shares": {
        "experiments": [{"id": "XPS-0001", "name": "a"}],
        "cycles": {"mode": "all", "one": 1, "pick": ""},
        "direction": "both",
        "units": {"capacity_mode": "nominal"},
        "analysis": {
            "samples": ["XPS-0001"], "line": "S 2p", "x_mode": "potential",
            "snapshot": {"XPS-0001": {"key": "XPS-0001:2", "shares": [["Li2S", 0.6, 0.02], ["PS4^3-", 0.4, 0.02]], "why": ""}},
            "pass_energy": 27.0, "xps_analysis": "", "x_order": "path", "reverse": False, "path_direction": "charge_first", "y_mode": "relative",
            "y_ref": "state:Li2S",
        },
        # round 1122c: "Missing values" (n.d. | gap | connect over gaps) and "Show upper bound" of a not-detected state
        "display": {"chart": "bars", "missing": "nd", "show_bound": False, "show_grid": False},
    },
}


def _full(kind: str) -> dict[str, Any]:
    d = {"spec_version": ps.SPEC_VERSION, "kind": kind, "spectra": None, "style_id": None, "provenance": {}, "potential_scale": "reference"}
    d.update(copy.deepcopy(EXAMPLES[kind]))
    return d


def test_every_kind_has_an_example_and_a_schema() -> None:
    assert set(EXAMPLES) == set(ps.KINDS) == set(ps.ANALYSIS_FIELDS) == set(ps.DISPLAY_FIELDS)


@pytest.mark.parametrize("kind", ps.KINDS)
def test_documented_example_parses_cleanly_and_round_trips_exactly(kind: str) -> None:
    raw = _full(kind)
    result = ps.parse(json.dumps(raw))
    assert result.ok, result.issues
    assert [i for i in result.issues if i.level != "info"] == []
    spec = result.spec
    assert spec is not None and spec.kind == kind
    out = ps.to_dict(spec)
    if kind not in ps.EIS_KINDS:
        assert out["spectra"] is None
    else:  # the examples write the full spectra object for "by cycles": the filter / select parts are kept as defaults
        assert out["spectra"] is not None
    assert out == {**raw, "spectra": out["spectra"]}
    # and the canonical text is a fixed point
    again = ps.parse(ps.to_json(spec))
    assert again.spec == spec and ps.to_json(again.spec) == ps.to_json(spec)  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", ps.KINDS)
def test_default_spec_is_valid_and_complete(kind: str) -> None:
    spec = ps.default_spec(kind, IDS)
    result = ps.parse(ps.to_json(spec))
    assert result.ok and result.spec == spec
    assert set(spec.analysis) == set(ps.ANALYSIS_FIELDS[kind]) and set(spec.display) == set(ps.DISPLAY_FIELDS[kind])
    assert (spec.spectra is not None) == (kind in ps.EIS_KINDS)


def test_canonical_json_ignores_key_order_and_is_compact() -> None:
    a = ps.parse(json.dumps(_full("dqdv"))).spec
    shuffled = dict(reversed(list(_full("dqdv").items())))
    b = ps.parse(json.dumps(shuffled)).spec
    assert a == b and ps.to_json(a) == ps.to_json(b)  # type: ignore[arg-type]
    assert " " not in ps.to_json(a).replace("B22 · ZQ6", "")  # type: ignore[arg-type]


def test_title_is_only_in_the_json_when_asked_for() -> None:
    spec = ps.default_spec("profile", IDS)
    spec = PlotSpec(**{**spec.__dict__, "title": "My plot"})
    assert "title" not in json.loads(ps.to_json(spec))
    assert json.loads(ps.to_json(spec, include_title=True))["title"] == "My plot"
    assert ps.parse(ps.to_json(spec, include_title=True)).spec.title == "My plot"  # type: ignore[union-attr]


# ------------------------------------------------------------------------------------------------------------- bad input


def test_invalid_json_and_non_objects_never_raise() -> None:
    for text in ("{not json", "", "[]", "3", "null"):
        r = ps.parse(text)
        assert r.spec is None and not r.ok and r.issues[0].level == "error"
    assert ps.parse(None).spec is None
    assert ps.parse("{not json").issues[0].code == "invalid_json"


def test_newer_version_is_unusable_but_the_stored_json_is_kept() -> None:
    raw = _full("profile") | {"spec_version": ps.SPEC_VERSION + 1, "future_field": {"a": 1}}
    r = ps.parse(json.dumps(raw))
    assert r.spec is None and r.issues[0].code == "newer_version" and r.raw == raw


@pytest.mark.parametrize("version", [0, -1, "1", None, True, 1.5])
def test_bad_version_values(version: Any) -> None:
    r = ps.parse(_full("profile") | {"spec_version": version})
    assert r.spec is None and r.issues[0].code == "bad_version"


def test_unknown_kind_is_reported_not_fatal() -> None:
    r = ps.parse(_full("profile") | {"kind": "polar_plot"})
    assert r.spec is None and r.issues[0].code == "unknown_kind" and r.raw is not None and r.raw["kind"] == "polar_plot"


def test_unknown_fields_are_preserved_and_written_back() -> None:
    raw = _full("dqdv")
    raw["future_top"] = {"x": [1, 2]}
    raw["analysis"]["future_param"] = 7
    raw["display"]["frequency_markers"] = {"ignored": True}  # not a dqdv field: kept as an unknown display field
    r = ps.parse(raw)
    assert r.ok
    codes = {(i.code, i.path) for i in r.issues}
    assert ("unknown_field", "future_top") in codes and ("unknown_field", "analysis.future_param") in codes
    out = ps.to_dict(r.spec)  # type: ignore[arg-type]
    assert out["future_top"] == {"x": [1, 2]} and out["analysis"]["future_param"] == 7
    assert out["display"]["frequency_markers"] == {"ignored": True}


def test_missing_fields_take_defaults() -> None:
    r = ps.parse({"spec_version": 1, "kind": "retention", "experiments": [{"id": "E1"}]})
    assert r.ok
    spec = r.spec
    assert spec is not None
    assert spec.analysis == ps.default_analysis("retention") and spec.display == ps.default_display("retention")
    assert spec.cycles == ps.CycleSelection() and spec.direction == "both" and spec.capacity_mode == "nominal"


def test_invalid_values_are_errors_reset_to_defaults_and_listed() -> None:
    raw = _full("dqdv")
    raw["analysis"]["savgol_order"] = 99
    raw["analysis"]["delta_v_mV"] = "two"
    raw["display"]["legend_position"] = "middle"
    raw["direction"] = "sideways"
    r = ps.parse(raw)
    assert not r.ok and r.spec is not None
    assert set(ps.bad_paths(r)) == {
        "analysis.savgol_order",
        "analysis.delta_v_mV",
        "display.legend_position",
        "direction",
    }
    assert r.spec.analysis["savgol_order"] == 3 and r.spec.analysis["delta_v_mV"] == 1.0
    assert r.spec.display["legend_position"] == "auto" and r.spec.direction == "both"
    fixed = ps.reset_fields(r)
    assert fixed is not None and fixed.analysis["savgol_order"] == 3


def test_reset_fields_resets_only_the_requested_paths() -> None:
    raw = _full("nyquist")
    raw["analysis"]["kk"]["threshold_pct"] = 5.0  # valid, not to be touched
    raw["display"]["frequency_markers"]["mode"] = "bogus"
    r = ps.parse(raw)
    assert ps.bad_paths(r) == ["display.frequency_markers.mode"]
    spec = ps.reset_fields(r, ["display.frequency_markers.mode"])
    assert spec is not None
    assert spec.display["frequency_markers"]["mode"] == "none" and spec.analysis["kk"]["threshold_pct"] == 5.0


def test_numbers_must_be_finite_and_in_range_and_bools_are_not_numbers() -> None:
    for bad in (float("nan"), float("inf"), -1.0, True):
        raw = _full("dqdv")
        raw["analysis"]["peak_prominence"] = bad
        assert "analysis.peak_prominence" in ps.bad_paths(ps.parse(raw)), bad
    raw = _full("dqdv")
    raw["analysis"]["max_peaks"] = 3.0  # an integral float is accepted as an int
    r = ps.parse(raw)
    assert r.ok and r.spec.analysis["max_peaks"] == 3 and isinstance(r.spec.analysis["max_peaks"], int)  # type: ignore[union-attr]


def test_cross_field_rules() -> None:
    raw = _full("drt_overlay")
    raw["analysis"]["drt"]["lambda_mode"] = "manual"
    assert "analysis.drt.lam" in ps.bad_paths(ps.parse(raw))
    raw["analysis"]["drt"]["lam"] = 1e-4
    assert ps.parse(raw).ok
    raw = _full("drt_cascade")
    raw["display"]["tau_min"], raw["display"]["tau_max"] = 1.0, 0.1
    assert "display.tau_min" in ps.bad_paths(ps.parse(raw))
    raw = _full("capacity_ce")
    raw["display"]["ce_range"] = [102.0, 80.0]
    assert "display.ce_range" in ps.bad_paths(ps.parse(raw))


def test_experiments_are_required_validated_and_deduplicated() -> None:
    assert ps.parse({"spec_version": 1, "kind": "profile"}).issues[-1].code == "no_experiments"
    r = ps.parse(
        {
            "spec_version": 1,
            "kind": "profile",
            "experiments": [{"id": "A", "name": "x"}, {"id": "A"}, "B", {"name": "no id"}],
        }
    )
    assert [e.id for e in r.spec.experiments] == ["A", "B"]  # type: ignore[union-attr]
    codes = [i.code for i in r.issues]
    assert "duplicate_experiment" in codes and "invalid_value" in codes
    assert not ps.parse({"spec_version": 1, "kind": "profile", "experiments": [{"name": "no id"}]}).ok


def test_spectra_rules_by_kind() -> None:
    r = ps.parse({"spec_version": 1, "kind": "nyquist", "experiments": [{"id": "A"}]})
    assert r.ok and r.spec.spectra == ps.SpectraSpec()  # type: ignore[union-attr]
    assert any(i.code == "spectra_default" for i in r.issues)
    r = ps.parse({"spec_version": 1, "kind": "profile", "experiments": [{"id": "A"}], "spectra": {"by": "cycles"}})
    assert r.spec.spectra is None and any(i.code == "spectra_ignored" for i in r.issues)  # type: ignore[union-attr]
    raw = _full("nyquist")
    raw["spectra"]["filter"]["mode"] = "sometimes"
    raw["spectra"]["select"]["one"] = 0
    assert set(ps.bad_paths(ps.parse(raw))) == {"spectra.filter.mode", "spectra.select.one"}


def test_cycles_rules() -> None:
    raw = _full("profile")
    raw["cycles"] = {"mode": "some", "one": -3, "pick": 5}
    assert set(ps.bad_paths(ps.parse(raw))) == {"cycles.mode", "cycles.one", "cycles.pick"}
    raw["cycles"] = {
        "mode": "pick",
        "pick": "1, every 5, last",
    }  # the expression syntax is the cycle parser's job, not the spec's
    assert ps.parse(raw).ok


# ----------------------------------------------------------------------------------------------------------- migrations


def test_migration_chain_runs_in_memory_and_stamps_the_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ps, "SPEC_VERSION", 3)

    def v1_to_v2(d: dict[str, Any]) -> dict[str, Any]:
        d = dict(d)
        d["direction"] = "discharge" if d.pop("discharge_only", False) else d.get("direction", "both")
        return d

    def v2_to_v3(d: dict[str, Any]) -> dict[str, Any]:
        d = dict(d)
        d.setdefault("display", {})["show_grid"] = True
        return d

    monkeypatch.setattr(ps, "SPEC_MIGRATIONS", {1: v1_to_v2, 2: v2_to_v3})
    raw = {"spec_version": 1, "kind": "profile", "experiments": [{"id": "A"}], "discharge_only": True}
    r = ps.parse(raw)
    assert r.ok and r.spec is not None
    assert r.spec.spec_version == 3 and r.spec.direction == "discharge" and r.spec.display["show_grid"] is True
    assert [i.code for i in r.issues if i.code == "migrated"] == ["migrated", "migrated"]
    assert raw["spec_version"] == 1 and "discharge_only" in raw  # the input is not modified
    assert not r.spec.extra  # the migration removed the old key


def test_missing_migration_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ps, "SPEC_VERSION", 2)
    monkeypatch.setattr(ps, "SPEC_MIGRATIONS", {})
    r = ps.parse({"spec_version": 1, "kind": "profile", "experiments": [{"id": "A"}]})
    assert r.spec is None and r.issues[0].code == "no_migration"


# ----------------------------------------------------------------------------------------------- catalog and provenance


def test_validate_against_the_project() -> None:
    spec = ps.default_spec("profile", _refs("EXP-1", "EXP-2"))
    assert ps.validate_against(spec, lambda eid: True) == []
    some = ps.validate_against(spec, lambda eid: eid == "EXP-1")
    assert [(i.level, i.code) for i in some] == [("warning", "missing_experiment")]
    assert "EXP-2 (name of EXP-2)" in some[0].message
    none = ps.validate_against(spec, lambda eid: False)
    assert [i.code for i in none] == ["missing_experiment", "missing_experiment", "all_experiments_missing"] and none[
        -1
    ].level == "error"


def _prov(**over: Any) -> dict[str, Any]:
    base = ps.make_provenance(
        app_version="0.1.0", engine="native", engine_version="1.3", tracking_version="1", figure_builder_revision="1",
        experiment_stamps={"EXP-1": ("d1", "m1"), "EXP-2": ("d2", "m2")},
    )  # fmt: skip
    base.update(over)
    return base


def test_stamp_is_stable_and_order_sensitive() -> None:
    assert ps.stamp(["a", "b"]) == ps.stamp(["a", "b"]) != ps.stamp(["b", "a"]) != ps.stamp(["ab"])
    assert len(ps.stamp(["x"])) == 24


def test_provenance_badges() -> None:
    stored = _prov()
    assert ps.compare_provenance(stored, _prov()) == []
    assert ps.compare_provenance({}, _prov(engine_version="9")) == []  # saved without provenance
    assert ps.compare_provenance(stored, _prov(app_version="0.2.0")) == []  # informational only

    cur = _prov(
        experiments={
            "EXP-1": {"data_stamp": "NEW", "meta_stamp": "m1"},
            "EXP-2": {"data_stamp": "d2", "meta_stamp": "NEW"},
        }
    )
    badges = {b.code: b for b in ps.compare_provenance(stored, cur)}
    assert set(badges) == {"data_updated", "metadata_changed"}
    assert "EXP-1" in badges["data_updated"].detail and "EXP-2" in badges["metadata_changed"].detail

    cur = _prov(engine_version="1.4")
    engine = ps.compare_provenance(stored, cur)
    assert [b.code for b in engine] == ["engine_changed"] and engine[0].text == "recomputed with engine v1.4"
    cycling = ps.default_spec("profile", ["EXP-1"])
    assert ps.compare_provenance(stored, cur, cycling) == []  # the EIS engine does not matter for a cycling plot
    assert [b.code for b in ps.compare_provenance(stored, cur, ps.default_spec("drt_overlay", ["EXP-1"]))] == [
        "engine_changed"
    ]

    tracking = _prov(tracking_version="2")
    assert [b.code for b in ps.compare_provenance(stored, tracking, ps.default_spec("drt_tracking", ["EXP-1"]))] == [
        "engine_changed"
    ]
    assert ps.compare_provenance(stored, tracking, ps.default_spec("drt_cascade", ["EXP-1"])) == []
    assert [b.code for b in ps.compare_provenance(stored, _prov(figure_builder_revision="2"), cycling)] == [
        "engine_changed"
    ]


# ------------------------------------------------------------------------------------- consistency with the rest of the app


def test_enumerations_match_the_modules_they_mirror() -> None:
    from kabal.storage.eis_analysis import LAMBDA_MODES

    assert ps.LAMBDA_MODES == LAMBDA_MODES
    assert ps.COLOR_SCALES == drt_display.COLOR_SCALES
    assert ps.KK_FIT_TYPES == lin_kk.FIT_TYPES
    assert set(ps.VIEW_ENUMS["spectrum_filter"]) == set(eis_select.FILTERS)
    assert {v for v in ps.VIEW_ENUMS["spectrum_filter"].values()} == set(ps.SPECTRUM_FILTER_MODES)
    from kabal.ui.drt_evolution import MATCH_MODES
    from kabal.ui.drt_evolution_plots import X_MODES

    assert set(ps.VIEW_ENUMS["x_mode"]) == set(X_MODES) and set(ps.VIEW_ENUMS["x_mode"].values()) == set(ps.X_MODES)
    assert set(ps.VIEW_ENUMS["track_match"]) == set(MATCH_MODES)


def test_defaults_are_the_constants_of_the_analysis_modules() -> None:
    from kabal.core.analysis.drt_tracking import FADE_ROBUST_SHARE, LINK_GATE_DECADES, MAX_GAP
    from kabal.core.analysis.engine import DEFAULT_KK_THRESHOLD_PCT

    kk = ps.default_analysis("nyquist")["kk"]
    assert kk["c"] == lin_kk.DEFAULT_C and kk["threshold_pct"] == DEFAULT_KK_THRESHOLD_PCT
    tr = ps.default_analysis("drt_tracking")["tracking"]
    assert (tr["gate_decades"], tr["max_gap"], tr["fade_share"]) == (LINK_GATE_DECADES, MAX_GAP, FADE_ROBUST_SHARE)
    from kabal.storage.eis_analysis import DRTOptions, KKOptions

    drt = ps.default_analysis("drt_overlay")["drt"]
    assert (drt["method"], drt["lambda_mode"], drt["same_lambda"]) == (
        DRTOptions().method,
        DRTOptions().lambda_mode,
        DRTOptions().same_lambda,
    )
    k = KKOptions()
    assert (kk["fit_type"], kk["c0_mode"], kk["exclude_flagged"]) == (k.fit_type, k.c0_mode, k.exclude_flagged)


def test_view_enum_tables_convert_both_ways() -> None:
    for table, mapping in ps.VIEW_ENUMS.items():
        for shown, value in mapping.items():
            assert ps.to_spec_enum(table, shown) == value
            assert ps.to_spec_enum(table, ps.to_view_enum(table, value)) == value
    assert ps.to_spec_enum("cycle_mode", "Pick…") == ps.to_spec_enum("cycle_mode", "Pick...") == "pick"
    with pytest.raises(KeyError):
        ps.to_spec_enum("direction", "Sideways")


def test_core_module_does_not_import_ui_or_storage_libraries() -> None:
    code = "import sys, kabal.core.plotspec; bad = [m for m in ('panel', 'duckdb', 'plotly', 'kabal.ui', 'kabal.storage') if m in sys.modules]; assert not bad, bad"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr


def test_color_by_cycle_needs_exactly_one_experiment() -> None:
    raw = _full("profile")
    raw["display"]["color_by"] = "cycle"
    assert "display.color_by" in ps.bad_paths(ps.parse(raw))  # two experiments in the example
    raw["experiments"] = [{"id": "EXP-0003", "name": "B23 · T02"}]
    ok = ps.parse(raw)
    assert ok.ok and ok.spec is not None and ok.spec.display["color_by"] == "cycle"
    raw["display"]["color_by"] = "rainbow"
    assert "display.color_by" in ps.bad_paths(ps.parse(raw))
    assert ps.default_display("retention")["color_by"] == "experiment" and ps.default_display("dqdv")["color_by"] == "experiment"


# --------------------------------------------------------------------------------------------------- potential scale (spec v2)


def test_spec_v2_stores_the_potential_scale_and_a_v1_spec_defaults_to_the_reference() -> None:
    assert ps.SPEC_VERSION == 4  # v3 = rate_summary (Phase 12e), v4 = XPS kinds and the retention reference
    old = ps.parse({"spec_version": 1, "kind": "profile", "experiments": [{"id": "A"}]})
    assert old.ok and old.spec is not None
    assert old.spec.spec_version == ps.SPEC_VERSION and old.spec.potential_scale == "reference"
    assert [i.code for i in old.issues if i.code == "migrated"] == ["migrated"] * (ps.SPEC_VERSION - 1)  # v1 -> v2 -> v3 -> v4
    new = ps.parse({"spec_version": 2, "kind": "xrd_soc", "experiments": [{"id": "S1"}], "potential_scale": "li"})
    assert new.spec is not None and new.spec.potential_scale == "li"
    assert ps.parse(ps.to_json(new.spec)).spec == new.spec  # round trip keeps it
    bad = ps.parse({"spec_version": 2, "kind": "profile", "experiments": [{"id": "A"}], "potential_scale": "volts"})
    assert bad.spec is not None and bad.spec.potential_scale == "reference" and ps.bad_paths(bad) == ["potential_scale"]


def test_the_recipe_key_depends_on_the_scale_only_for_plots_with_a_potential_axis() -> None:
    from dataclasses import replace

    prof = ps.default_spec("profile", _refs("EXP-1"))
    assert ps.recipe_key(prof) != ps.recipe_key(replace(prof, potential_scale="li"))
    cap = ps.default_spec("capacity_ce", _refs("EXP-1"))
    assert ps.recipe_key(cap) == ps.recipe_key(replace(cap, potential_scale="li"))
    assert set(ps.POTENTIAL_KINDS) <= set(ps.KINDS)
