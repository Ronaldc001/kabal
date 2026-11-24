"""XPS acquisitions, regions and points (Phase 14a, schema v17): CRUD over ``xps_acquisitions`` / ``xps_regions`` / ``xps_points``.

UI-independent. An acquisition (one PHI file) belongs to a batch / sample like an XRD scan; the experiment link, state and potential are
optional. Since schema v18 the files of one sample (same batch and name, ``core.xps.samples``) form ONE **sample entry**: the entry is
the row of its first file (``sample_id = acq_id``) and carries the sample's name, batch, state, potential, experiment link, calibration
and region choices; the other files point at it (``sample_id``) and lend their regions. The Library lists entries only. The stored points never change: the energy calibration is a stored choice (``calibration_json``) applied on read. Values read
from the file name are flagged in ``meta["filename_tokens"]`` (amber until confirmed). Invalid requests raise :class:`XpsStoreError`
with a message fit for the user (no silent failures).
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd

from kabal.core.xps import XPS_PARSER_VERSION
from kabal.core.xps import analyses as an
from kabal.core.xps.background import METHODS as BG_METHODS
from kabal.core.xps.background import BackgroundResult, BackgroundSpec, compute_background
from kabal.core.xps.calibrate_many import CalibrationSource, PlanRow
from kabal.core.xps.calibration import Calibration, CalibrationResult, compute_shift
from kabal.core.xps.calibration_check import NO_FIT, CheckRow, check_flags, measure_unfitted
from kabal.core.xps.diagnose import AltData, Diagnosis, diagnose
from kabal.core.xps.diagnose import Option as DiagnosisOption
from kabal.core.xps.doublets import FACTORY_DEFAULTS, DoubletDefault, doublet_for
from kabal.core.xps.doublets import validate as validate_doublet
from kabal.core.xps.filename import CHECK_SIGN_BELOW_V, CHECK_SIGN_MAX_V, check_sign_hint
from kabal.core.xps.fit import (
    FWHM_LIMIT_CEILING_EV,
    NORMAL,
    WEAK,
    WEIGHTING,
    FitError,
    FitLimits,
    FitModel,
    FitResult,
    component_line,
    components_at_limit,
    detect_and_fit,
    fit_region,
    no_doublet_message,
    place_component,
    poisson_sigma,
    share_fwhm,
    shared_fwhm_anchor,
    transfer_names,
)
from kabal.core.xps.identify import (
    SurveyPeak,
    find_survey_peaks,
    hover_candidates,
    identify_peaks,
    label_measured_lines,
)
from kabal.core.xps.line_match import (
    element_of,
    energy_candidates,
    line_base,
    match_by_energy,
    no_match_message,
    same_line,
)
from kabal.core.xps.lines import region_labels, region_line
from kabal.core.xps.model import PHI_DEPTH_PROFILE, STATES, ParsedXps
from kabal.core.xps.presets import CalibrationPreset, PresetError, make_preset, presets_from_json, presets_to_json
from kabal.core.xps.profile import (
    KIND_LABELS,
    SPUTTERED,
    cycle_tick_labels,
    cycle_times,
    fit_cycles,
    profile_note,
    relative_to_first,
    sample_kind,
    sputter_info,
)
from kabal.core.xps.quant import (
    SensitivityFactor,
    StateRatio,
    StateShare,
    atomic_percent,
    integrated_area,
    line_split,
    lines_of,
    state_ratios,
    state_shares,
    validate_sensitivity_factors,
)
from kabal.core.xps.region_lines import lines_in_window, parse_lines
from kabal.core.xps.regroup import RegroupItem, RegroupPlan, RegroupStep, plan_regroup
from kabal.core.xps.samples import (
    SCOPE_PROFILE,
    SCOPE_SURFACE,
    SampleRegion,
    chosen_regions,
    copy_at_pe,
    file_number,
    group_key,
    line_groups,
    order_regions,
    region_key,
    same_pe,
    split_region_key,
)
from kabal.core.xps.state_colors import clean_color, clean_colors, state_colors
from kabal.core.xps.state_seed import (
    SEED_WINDOW_EV,
    SEED_WINDOW_MAX_EV,
    centre_warnings,
    library_match,
    seed_model,
    transfer_model,
)
from kabal.core.xps.states import (
    StateName,
    StateSuggestion,
    clean_state_name,
    suggest_states,
    unique_names,
    validate_state_names,
)
from kabal.core.xps.templates import (
    FitTemplate,
    TemplateError,
    build_model,
    clean_template_name,
    fit_parsimonious,
    template_from_model,
    validate_template_name,
)
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

NAME_MAX_LEN = 200
#: ``filename`` = read from the file name and not confirmed yet (amber); ``user`` = typed or confirmed
POTENTIAL_SOURCES = ("user", "filename")
#: the tokens a file name can suggest (``meta["filename_tokens"]`` keys)
TOKEN_FIELDS = ("batch", "potential", "state", "composition")
#: SQL: the rows that are sample entries
ENTRY_SQL = "coalesce(sample_id, acq_id) = acq_id"


class XpsStoreError(ValueError):
    """An XPS request that cannot be honoured (message for the user)."""


#: "Choose chemical states" of a region with several lines tags each choice with its line: ``"V 2p · V5+"`` (round 1122f)
SEED_SEP = " · "


@dataclass
class SeedOutcome:
    """"Seed from chemical states": the fit, the states left out, how the library was read (``notes``) and amber ``warnings``."""

    result: FitResult
    skipped: list[str]
    notes: list[str]
    warnings: list[str]


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class XpsAcquisition:
    """One ``xps_acquisitions`` row (without the file bytes)."""

    acq_id: str
    name: str
    batch: str | None
    composition: str | None
    experiment_id: str | None
    state: str | None
    potential_V: float | None
    potential_source: str | None
    position_id: int | None
    position_name: str | None
    file_type: str
    n_cycles: int
    acquired_date: str | None
    source_filename: str | None
    file_hash: str | None
    file_format: str | None
    parser_version: str | None
    photon_energy_eV: float | None
    source_label: str | None
    calibration_json: str | None
    meta: dict[str, Any]
    notes: str | None
    created_at: str
    updated_at: str
    sample_id: str | None = None

    @property
    def entry_id(self) -> str:
        """The sample entry this file belongs to (its own id for the first file of a sample)."""
        return self.sample_id or self.acq_id

    @property
    def is_entry(self) -> bool:
        return self.entry_id == self.acq_id

    @property
    def region_choice(self) -> dict[str, str]:
        """``{line: region key}``: which copy of a line measured more than once is used (entry setting)."""
        ch = (self.meta.get("sample") or {}).get("region_choice") or {}
        return {str(k): str(v) for k, v in ch.items()} if isinstance(ch, dict) else {}

    @property
    def sample_settings(self) -> dict[str, Any]:
        s = self.meta.get("sample") or {}
        return s if isinstance(s, dict) else {}

    @property
    def file_number(self) -> str | None:
        """The instrument's file number (``120``), read from the file name and the header's ``FileDesc``."""
        return file_number(self.source_filename, (self.meta.get("header") or {}).get("FileDesc"))

    @property
    def calibration(self) -> Calibration:
        return Calibration.from_json(self.calibration_json)

    @property
    def unconfirmed_tokens(self) -> dict[str, Any]:
        """Values read from the file name that the user has not confirmed yet (``{"batch": "B25", "potential": 0.35, ...}``)."""
        tokens = self.meta.get("filename_tokens") or {}
        return {k: v.get("value") for k, v in tokens.items() if isinstance(v, dict) and not v.get("confirmed", True)}

    @property
    def state_label(self) -> str:
        return (self.state or "unknown").capitalize()

    @property
    def sample_kind(self) -> str:
        """``surface-only`` or ``sputtered`` (a depth profile whose SputterMode is not NoSputter); shown in the Library and Compare."""
        return sample_kind(self.file_type, self.meta.get("sputter_mode"))

    @property
    def sample_kind_label(self) -> str:
        return KIND_LABELS[self.sample_kind]


@dataclass(frozen=True)
class XpsRegionRow:
    """One ``xps_regions`` row; ``label`` is unique inside the acquisition (``Ti 2p (2)`` when a region repeats)."""

    acq_id: str
    region_index: int
    name: str
    atomic_number: int | None
    n_points: int
    start_eV: float
    step_eV: float
    pass_energy_eV: float | None
    raw_fields: dict[str, Any]
    label: str


_COLUMNS = [
    "acq_id", "name", "batch", "composition", "experiment_id", "state", "potential_V", "potential_source", "position_id",
    "position_name", "file_type", "n_cycles", "acquired_date", "source_filename", "file_hash", "file_format", "parser_version",
    "photon_energy_eV", "source_label", "calibration_json", "meta_json", "notes", "created_at", "updated_at", "sample_id",
]  # fmt: skip
_SELECT = ", ".join(_COLUMNS)

#: Fields a caller may change with :meth:`XpsStore.update_acquisition`.
EDITABLE_FIELDS = {"name", "batch", "composition", "experiment_id", "state", "potential_V", "potential_source", "notes"}


def _cal_dict(cal_json: str | None) -> dict[str, Any]:
    try:
        d = json.loads(cal_json) if cal_json else None
    except ValueError:
        d = None
    return d if isinstance(d, dict) else {"reference": "none"}


def _row_to_acq(row: tuple[Any, ...]) -> XpsAcquisition:
    d = dict(zip(_COLUMNS, row, strict=True))
    meta_json = d.pop("meta_json")
    try:
        meta = json.loads(meta_json) if meta_json else {}
    except ValueError:
        meta = {}
    d["n_cycles"] = int(d["n_cycles"])
    return XpsAcquisition(meta=meta if isinstance(meta, dict) else {}, **d)


def _clean(text: str | None) -> str | None:
    s = " ".join((text or "").split())
    return s or None


def entry_kind_label(files: list[tuple[str, str | None]]) -> str:
    """The kind of a sample entry from its files ``(file type, SputterMode)``: ``Surface-only``, ``Sputtered`` (a profile only),
    ``Surface + sputtered profile`` or ``Surface + profile (no sputtering)`` (answer 1 of the 14e review: one entry, two views)."""
    surface = any(t != PHI_DEPTH_PROFILE for t, _m in files)
    profiles = [sample_kind(t, m) for t, m in files if t == PHI_DEPTH_PROFILE]
    if not profiles:
        return KIND_LABELS["surface-only"]
    sputtered = profiles[0] == SPUTTERED
    if not surface:
        return KIND_LABELS[profiles[0]]
    return "Surface + sputtered profile" if sputtered else "Surface + profile (no sputtering)"


def atomic_rule(lines: list[dict[str, Any]]) -> tuple[dict[str, float], str | None, list[str]]:
    """Atomic % of the rows ``{"line", "area", "rsf", "pass_energy", "included"}`` under the rule of design section 8:
    ``(atomic % per line, why there is none, the included lines without an RSF)``. An RSF for EVERY included line that has an
    area, all at ONE pass energy; otherwise no atomic % at all (no RSF is ever assumed)."""
    with_area = [r for r in lines if r["area"] is not None and r["included"]]
    missing = [r["line"] for r in with_area if r["rsf"] is None]
    energies = sorted({r["pass_energy"] for r in with_area if r["pass_energy"] is not None})
    blocked = None
    if not any(r["included"] for r in lines):
        blocked = "every line is excluded (tick Include for the lines to quantify)"
    elif not with_area:
        blocked = "no included line has an area (step ② Background)"
    elif len(missing) == len(with_area):
        blocked = "no sensitivity factor entered yet (Sensitivity factors…); the app assumes none"
    elif missing:
        blocked = f"no sensitivity factor for {', '.join(missing)}"
    elif len(energies) > 1:
        blocked = (
            f"the lines were measured at different pass energies ({' / '.join(f'{v:g}' for v in energies)} eV); choose copies "
            "measured at one pass energy"
        )
    pct = {} if blocked else atomic_percent({r["line"]: (r["area"], r["rsf"]) for r in with_area})
    return pct, blocked, missing


class XpsStore:
    """CRUD of XPS acquisitions on top of a :class:`CatalogManager` connection."""

    def __init__(self, catalog: CatalogManager, analysis: str | None = None) -> None:
        """``analysis`` (2026-11-21, named analyses): ``None`` = the working state (the active analysis of each sample, what the XPS card
        edits); ``core.xps.analyses.PRIMARY`` = the ★ primary analysis of each sample (Compare, the Dashboard); a name = the analysis
        of that name in each sample (else its primary). A write through a projection lands in the projected analysis."""
        self.catalog = catalog
        self.analysis = analysis

    # ---- named analyses (2026-11-21; ``core.xps.analyses``)

    def _projected_id(self, acq: XpsAcquisition) -> str | None:
        """The analysis this store shows for an entry when it is not the active one, else ``None``."""
        if self.analysis is None or not acq.is_entry:
            return None
        aid = an.resolve(acq.sample_settings, self.analysis)
        return None if aid == an.registry(acq.sample_settings)["active"] else aid

    def _acq(self, row: tuple[Any, ...]) -> XpsAcquisition:
        acq = _row_to_acq(row)
        aid = self._projected_id(acq)
        if aid is None:
            return acq
        sample, cal = an.project(acq.sample_settings, _cal_dict(acq.calibration_json), aid)
        return replace(acq, meta={**acq.meta, "sample": sample}, calibration_json=json.dumps(cal))

    def _raw_entry(self, entry_id: str) -> XpsAcquisition:
        """The stored row of an entry, never projected."""
        with self.catalog.lock:
            row = self._con.execute(f"SELECT {_SELECT} FROM xps_acquisitions WHERE acq_id = ?", [entry_id]).fetchone()
        if row is None:
            raise XpsStoreError(f"XPS acquisition {entry_id} no longer exists.")
        acq = _row_to_acq(row)
        if not acq.is_entry:
            raise XpsStoreError(f"{entry_id} is a file of the sample {acq.entry_id}; change the sample entry instead.")
        return acq

    def _for_write(self, entry_id: str, meta: dict[str, Any], cal_json: str | None) -> tuple[str, str | None]:
        """``(meta_json, calibration_json)`` to store for an entry edited through this store: unchanged for the working state; for a
        projected analysis the edit goes into that analysis' snapshot and the working fields stay as they are."""
        if self.analysis is None:
            return json.dumps(meta, default=str), cal_json
        raw = self._raw_entry(entry_id)
        aid = self._projected_id(raw)
        if aid is None:
            return json.dumps(meta, default=str), cal_json
        edited = meta.get("sample") or {}
        edited_cal = _cal_dict(cal_json if cal_json is not None else raw.calibration_json)
        sample = an.write_back(raw.sample_settings, _cal_dict(raw.calibration_json), aid, edited, edited_cal)
        return json.dumps({**meta, "sample": sample}, default=str), raw.calibration_json

    def _write_analyses(self, entry_id: str, sample: dict[str, Any], cal: dict[str, Any] | None) -> XpsAcquisition:
        """Store the working sample settings (with their registry) and, when given, the working calibration."""
        raw = self._raw_entry(entry_id)
        meta = {**raw.meta, "sample": sample}
        cal_json = json.dumps(cal) if cal is not None else raw.calibration_json

        def _do() -> None:
            self._con.execute(
                "UPDATE xps_acquisitions SET meta_json = ?, calibration_json = ?, updated_at = ? WHERE acq_id = ?",
                [json.dumps(meta, default=str), cal_json, _now(), entry_id],
            )

        self._tx(_do)
        return self.require(entry_id)

    def list_analyses(self, entry_id: str) -> list[an.AnalysisInfo]:
        """The named analyses of a sample (★ primary, the active one is what the card edits)."""
        return an.infos(self._raw_entry(entry_id).sample_settings)

    def active_analysis(self, entry_id: str) -> an.AnalysisInfo:
        return next(i for i in self.list_analyses(entry_id) if i.active)

    def primary_analysis(self, entry_id: str) -> an.AnalysisInfo:
        return next(i for i in self.list_analyses(entry_id) if i.primary)

    def _analysis_op(self, entry_id: str, fn: Any) -> Any:
        try:
            return fn(self._raw_entry(entry_id))
        except an.AnalysisError as exc:
            raise XpsStoreError(str(exc)) from exc

    def switch_analysis(self, entry_id: str, analysis_id: str) -> XpsAcquisition:
        """Open another analysis: the current one is kept as it is, the other's calibration, backgrounds, fits and quantification
        choices become the working state."""
        def op(raw: XpsAcquisition) -> XpsAcquisition:
            sample, cal = an.switch(raw.sample_settings, _cal_dict(raw.calibration_json), analysis_id)
            return self._write_analyses(entry_id, sample, cal)

        out = self._analysis_op(entry_id, op)
        logger.info("XPS %s: analysis %s opened", entry_id, analysis_id)
        return out

    def new_analysis(self, entry_id: str, name: str) -> str:
        """A new, empty analysis (as measured, default backgrounds, no fits), opened; returns its id."""
        def op(raw: XpsAcquisition) -> str:
            sample, cal, new_id = an.add(raw.sample_settings, _cal_dict(raw.calibration_json), name)
            self._write_analyses(entry_id, sample, cal)
            return new_id

        return self._analysis_op(entry_id, op)

    def duplicate_analysis(self, entry_id: str, analysis_id: str | None = None, name: str | None = None) -> str:
        """An independent copy of an analysis (default: the active one), opened; returns its id."""
        def op(raw: XpsAcquisition) -> str:
            src = analysis_id or an.registry(raw.sample_settings)["active"]
            sample, cal, new_id = an.duplicate(raw.sample_settings, _cal_dict(raw.calibration_json), src, name)
            self._write_analyses(entry_id, sample, cal)
            return new_id

        return self._analysis_op(entry_id, op)

    def rename_analysis(self, entry_id: str, analysis_id: str, name: str) -> XpsAcquisition:
        return self._analysis_op(entry_id, lambda raw: self._write_analyses(entry_id, an.rename(raw.sample_settings, analysis_id, name), None))

    def set_primary_analysis(self, entry_id: str, analysis_id: str) -> XpsAcquisition:
        """★: the analysis Compare and the Dashboard use for this sample (unless a panel names another one)."""
        return self._analysis_op(entry_id, lambda raw: self._write_analyses(entry_id, an.set_primary(raw.sample_settings, analysis_id), None))

    def delete_analysis(self, entry_id: str, analysis_id: str) -> XpsAcquisition:
        """Delete an analysis (never the last one of a sample)."""
        def op(raw: XpsAcquisition) -> XpsAcquisition:
            sample, cal = an.delete(raw.sample_settings, _cal_dict(raw.calibration_json), analysis_id)
            return self._write_analyses(entry_id, sample, cal)

        out = self._analysis_op(entry_id, op)
        logger.info("XPS %s: analysis %s deleted", entry_id, analysis_id)
        return out

    def analysis_state(self, entry_id: str, analysis_id: str) -> dict[str, Any]:
        return self._analysis_op(entry_id, lambda r: an.state_of(r.sample_settings, _cal_dict(r.calibration_json), analysis_id))

    def export_analysis(self, entry_id: str, analysis_id: str | None = None) -> dict[str, Any]:
        """The parameters and results of one analysis (default: the active one), for ``Export analysis``: ``{"json": dict,
        "components": rows, "quantification": rows, "species": rows}`` (rows = lists of dicts, one CSV each)."""
        raw = self._raw_entry(entry_id)
        reg = an.registry(raw.sample_settings)
        aid = analysis_id or reg["active"]
        info = next((i for i in an.infos(raw.sample_settings) if i.analysis_id == aid), None)
        if info is None:
            raise XpsStoreError(f"This sample has no analysis {aid}.")
        view = XpsStore(self.catalog, analysis=f"id:{aid}")
        state = an.state_of(raw.sample_settings, _cal_dict(raw.calibration_json), aid)
        q = view.quantify(entry_id)
        components = []
        for r in q["lines"]:
            _model, result, _stale = view.fit_record(entry_id, r["key"])
            fitted = ((result or {}).get("model") or {}).get("components") or []
            for c in fitted:  # the fitted values of every component (its parameters, limits, links and chemical-state name)
                components.append({"line": r["line"], "region": r["key"], **{k: v for k, v in c.items() if not isinstance(v, (dict, list))}})
        out = an.export_dict(info.name, aid, info.primary, state)
        out.update(sample=raw.name, sample_id=entry_id, batch=raw.batch, calibration=view.calibration_label(view.require(entry_id).calibration),
                   quantification={k: v for k, v in q.items() if k != "lines"} | {"lines": [{k: v for k, v in r.items() if k != "shares"} for r in q["lines"]]})  # fmt: skip
        lines = [{k: v for k, v in r.items() if k not in ("shares",)} for r in q["lines"]]
        # round 1122c: a state a fit template dropped is written "n.d." with its upper bound in its own column, never a bare 0
        species = [{**s, "upper_bound_area": ""} for s in q["species"]]
        for r in q["lines"]:
            for state, d in view.not_detected(entry_id, r["key"]).items():
                species.append({
                    "line": r["line"], "state": state, "named": True, "fraction": "n.d.", "sigma": "", "atomic_pct": "n.d.",
                    "atomic_pct_sigma": "", "fit_status": r.get("fit_status"), "upper_bound_area": d.get("bound"),
                })  # fmt: skip
        return {"json": out, "components": components, "quantification": lines, "species": species}

    @property
    def _con(self) -> Any:
        return self.catalog.con

    def _tx(self, fn: Any) -> Any:
        con = self._con
        with self.catalog.lock:
            con.execute("BEGIN TRANSACTION")
            try:
                result = fn()
                con.execute("COMMIT")
                return result
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except Exception:
                    logger.exception("Rollback of an XPS change failed")
                raise

    def _next_id(self) -> str:
        row = self._con.execute("SELECT value FROM app_meta WHERE key = 'next_xps_seq'").fetchone()
        seq = 1
        if row and row[0]:
            try:
                seq = int(row[0])
            except ValueError:
                seq = 1
        top = self._con.execute("SELECT max(acq_id) FROM xps_acquisitions WHERE acq_id LIKE 'XPS-%'").fetchone()
        if top and top[0]:
            try:
                seq = max(seq, int(str(top[0]).split("-")[1]) + 1)
            except (ValueError, IndexError):
                pass
        self._con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('next_xps_seq', ?)", [str(seq + 1)])
        return f"XPS-{seq:04d}"

    # ----------------------------------------------------------------------------------------------------------- write

    def add_acquisition(
        self,
        parsed: ParsedXps,
        file_bytes: bytes | None = None,
        *,
        name: str | None = None,
        batch: str | None = None,
        composition: str | None = None,
        experiment_id: str | None = None,
        state: str | None = None,
        potential_V: float | None = None,
        potential_from_filename: bool = False,
        filename_tokens: dict[str, dict[str, Any]] | None = None,
        notes: str | None = None,
        group: bool = True,
    ) -> XpsAcquisition:
        """Store a parsed PHI file with its regions and points. ``filename_tokens`` flags the values read from the name
        (``{"batch": {"value": "B25", "confirmed": False}, ...}``); an unconfirmed filename potential gets source ``filename``.

        With ``group`` (default) a file whose batch and name match an existing sample entry joins it; else it starts a new entry.
        ``entry_id`` of the result says which."""
        clean_name = _clean(name or parsed.position_name or parsed.source_filename)
        if not clean_name:
            raise XpsStoreError("Enter a name for the acquisition.")
        if len(clean_name) > NAME_MAX_LEN:
            raise XpsStoreError(f"The name is too long (at most {NAME_MAX_LEN} characters).")
        if experiment_id and self.catalog.get_experiment(experiment_id) is None:
            raise XpsStoreError(f"Experiment {experiment_id} does not exist in this project.")
        st = state if state and state != "unknown" else None
        if st is not None and st not in STATES:
            raise XpsStoreError(f"Unknown state '{state}' (use one of {', '.join(STATES)}).")
        if potential_V is not None and not math.isfinite(potential_V):
            raise XpsStoreError("The potential must be a finite number of volts.")
        if not parsed.regions:
            raise XpsStoreError("The file has no regions.")
        meta: dict[str, Any] = {
            "header": parsed.header,
            "position_comment": parsed.position_comment,
            "sputter_mode": parsed.sputter_mode,
            # the ion source exactly as the header gives it (user's answer 11: monatomic Ar+ for the profiles, not GCIB)
            "sputter_source": sputter_info(parsed.header).source_text if parsed.is_depth_profile else None,
            "work_function_eV": parsed.work_function_eV,
            "analyser_angle_deg": parsed.analyser_angle_deg,
            "tables": {k: v.tolist() for k, v in parsed.tables.items()},
        }
        if parsed.warnings:
            meta["parser_warnings"] = list(parsed.warnings)
        if filename_tokens:
            meta["filename_tokens"] = filename_tokens
        frames = []
        for r in parsed.regions:
            be = r.binding_energy
            for c in range(r.n_cycles):
                frames.append(
                    pd.DataFrame(
                        {
                            "acq_id": "",
                            "region_index": np.int32(r.index),
                            "cycle_index": np.int32(c),
                            "point_index": np.arange(r.n_points, dtype=np.int32),
                            "be_eV": be,
                            "intensity_cps": r.intensity[c],
                        }
                    )
                )
        points = pd.concat(frames, ignore_index=True)
        pot_source = None if potential_V is None else ("filename" if potential_from_filename else "user")
        join = self.find_entry(batch, clean_name) if group else None

        def _do() -> str:
            acq_id = self._next_id()
            now = _now()
            entry_id = join.acq_id if join is not None else acq_id
            self._con.execute(
                f"INSERT INTO xps_acquisitions ({_SELECT}, file_blob) VALUES ({', '.join('?' * (len(_COLUMNS) + 1))})",
                [
                    acq_id, clean_name, _clean(batch), _clean(composition), experiment_id or None, st, potential_V, pot_source,
                    parsed.position_id, parsed.position_name, parsed.file_type, parsed.n_cycles, parsed.acquired_date,
                    parsed.source_filename or None, parsed.file_hash or None, parsed.file_format, XPS_PARSER_VERSION,
                    parsed.photon_energy_eV, parsed.source_label, Calibration().to_json(), json.dumps(meta, default=str),
                    _clean(notes), now, now, entry_id, file_bytes,
                ],
            )  # fmt: skip
            for r in parsed.regions:
                self._con.execute(
                    "INSERT INTO xps_regions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        acq_id, r.index, r.name, r.atomic_number, r.n_points, r.start_eV, r.step_eV, r.pass_energy_eV,
                        json.dumps(r.raw_fields, default=str),
                    ],
                )  # fmt: skip
            points["acq_id"] = acq_id
            self._con.register("_xps_points_in", points)
            try:
                self._con.execute(
                    "INSERT INTO xps_points SELECT acq_id, region_index, cycle_index, point_index, be_eV, intensity_cps "
                    "FROM _xps_points_in ORDER BY region_index, cycle_index, point_index"
                )
            finally:
                self._con.unregister("_xps_points_in")
            return acq_id

        acq_id = self._tx(_do)
        return self.require(acq_id)

    def update_acquisition(self, acq_id: str, **fields: Any) -> XpsAcquisition:
        """Change editable fields (see ``EDITABLE_FIELDS``); validated. A value the user sets counts as confirmed: its
        file-name flag is cleared."""
        bad = set(fields) - EDITABLE_FIELDS
        if bad:
            raise XpsStoreError(f"These acquisition fields cannot be edited here: {', '.join(sorted(bad))}.")
        acq = self.require_entry(acq_id)
        vals = dict(fields)
        if "name" in vals:
            vals["name"] = _clean(vals["name"])
            if not vals["name"]:
                raise XpsStoreError("Enter a name for the acquisition.")
            if len(vals["name"]) > NAME_MAX_LEN:
                raise XpsStoreError(f"The name is too long (at most {NAME_MAX_LEN} characters).")
        for key in ("batch", "composition", "notes"):
            if key in vals:
                vals[key] = _clean(vals[key])
        if vals.get("experiment_id"):
            if self.catalog.get_experiment(vals["experiment_id"]) is None:
                raise XpsStoreError(f"Experiment {vals['experiment_id']} does not exist in this project.")
        elif "experiment_id" in vals:
            vals["experiment_id"] = None
        if "state" in vals:
            st = vals["state"]
            st = None if st in (None, "", "unknown") else st
            if st is not None and st not in STATES:
                raise XpsStoreError(f"Unknown state '{vals['state']}' (use one of {', '.join(STATES)}).")
            vals["state"] = st
        if "potential_V" in vals:
            v = vals["potential_V"]
            if v is not None and (not isinstance(v, int | float) or not math.isfinite(v)):
                raise XpsStoreError("The potential must be a finite number of volts.")
            vals.setdefault("potential_source", None if v is None else "user")
        if vals.get("potential_source") is not None and vals["potential_source"] not in POTENTIAL_SOURCES:
            raise XpsStoreError("The potential source must be 'user' or 'filename'.")
        meta = dict(acq.meta)
        tokens = dict(meta.get("filename_tokens") or {})
        touched = {"batch": "batch", "composition": "composition", "state": "state", "potential_V": "potential"}
        for field_name, token in touched.items():
            keep_amber = token == "potential" and vals.get("potential_source") == "filename"
            if field_name in vals and token in tokens and isinstance(tokens[token], dict) and not keep_amber:
                tokens[token] = {**tokens[token], "confirmed": True}
        meta["filename_tokens"] = tokens
        sets = ", ".join(f"{k} = ?" for k in vals)

        meta_json, _cal = self._for_write(acq_id, meta, None)

        def _do() -> None:
            self._con.execute(
                f"UPDATE xps_acquisitions SET {sets}, meta_json = ?, updated_at = ? WHERE acq_id = ?",
                [*vals.values(), meta_json, _now(), acq_id],
            )

        self._tx(_do)
        return self.require(acq_id)

    def confirm_filename_tokens(self, acq_id: str) -> XpsAcquisition:
        """Confirm every value read from the file name as it is now (the potential's source becomes ``user``)."""
        acq = self.require_entry(acq_id)
        meta = dict(acq.meta)
        tokens = {
            k: ({**v, "confirmed": True} if isinstance(v, dict) else v) for k, v in (meta.get("filename_tokens") or {}).items()
        }
        meta["filename_tokens"] = tokens
        pot_source = "user" if acq.potential_V is not None else None
        meta_json, _cal = self._for_write(acq_id, meta, None)

        def _do() -> None:
            self._con.execute(
                "UPDATE xps_acquisitions SET meta_json = ?, potential_source = ?, updated_at = ? WHERE acq_id = ?",
                [meta_json, pot_source, _now(), acq_id],
            )

        self._tx(_do)
        return self.require(acq_id)

    def set_calibration(self, acq_id: str, cal: Calibration) -> XpsAcquisition:
        """Store the calibration of a sample entry (one shift for every region of every file of the sample). The calibration it
        replaces is kept as ``meta.sample.calibration_previous`` (one level of undo, see :meth:`undo_calibration`)."""
        entry = self.require_entry(acq_id)
        meta = dict(entry.meta)
        sample = dict(entry.sample_settings)
        if entry.calibration.to_json() != cal.to_json():
            sample["calibration_previous"] = json.loads(entry.calibration.to_json())
            meta["sample"] = sample
        meta_json, cal_json = self._for_write(acq_id, meta, cal.to_json())

        def _do() -> None:
            self._con.execute(
                "UPDATE xps_acquisitions SET calibration_json = ?, meta_json = ?, updated_at = ? WHERE acq_id = ?",
                [cal_json, meta_json, _now(), acq_id],
            )

        self._tx(_do)
        return self.require(acq_id)

    def previous_calibration(self, acq_id: str) -> Calibration | None:
        """The calibration the sample had before its last change, or ``None`` (nothing to undo)."""
        raw = self.require_entry(acq_id).sample_settings.get("calibration_previous")
        return Calibration.from_json(json.dumps(raw)) if isinstance(raw, dict) else None

    def undo_calibration(self, acq_id: str) -> XpsAcquisition:
        """Go back to the calibration the sample had before its last change (one level; the undone one becomes the new "previous", so
        a second undo redoes it). Raises ``XpsStoreError`` when there is nothing to undo."""
        prev = self.previous_calibration(acq_id)
        if prev is None:
            raise XpsStoreError("There is no earlier calibration of this sample to go back to.")
        return self.set_calibration(acq_id, prev)

    def plan_calibration(self, acq_ids: list[str], source: CalibrationSource) -> list[PlanRow]:
        """What calibrating each sample with ``source`` would do, without storing anything: the peak of the source's line is measured in
        the copy of that line in use on the sample and the shift that puts it at the reference is computed (one row per sample entry;
        a sample without that line, or whose peak cannot be measured, is listed with the reason and skipped when applied)."""
        rows: list[PlanRow] = []
        seen: set[str] = set()
        for i in acq_ids:
            e = self.get(i)
            e = self.get(e.entry_id) if (e is not None and not e.is_entry) else e
            if e is None or not e.is_entry or e.acq_id in seen:
                continue
            seen.add(e.acq_id)
            current = self.calibration_label(e.calibration)
            regs = self.sample_regions(e.acq_id, self.main_scope(e.acq_id))
            chosen = chosen_regions(regs, e.region_choice)
            reg = chosen.get(source.line) or next((v for k, v in chosen.items() if k.split(" (")[0] == source.line), None)
            if reg is None:
                rows.append(PlanRow(e.acq_id, e.name, False, current=current, reason=f"no {source.line} region"))
                continue
            cal = source.calibration(reg.key)
            res = self.calibration_result(e.acq_id, 0, cal)
            if not res.ok or res.measured_eV is None:
                rows.append(PlanRow(e.acq_id, e.name, False, current=current, reason=res.message))
                continue
            rows.append(PlanRow(e.acq_id, e.name, True, res.measured_eV, res.shift_eV, current, "", cal))
        return rows

    def apply_calibration_plan(self, rows: list[PlanRow]) -> list[str]:
        """Store the calibration of every ``ok`` row (one transaction each); returns the ids calibrated."""
        done: list[str] = []
        for r in rows:
            if r.ok and r.calibration is not None:
                self.set_calibration(r.acq_id, r.calibration)
                done.append(r.acq_id)
        logger.info("Calibrated %d XPS sample(s)", len(done))
        return done

    def calibration_check_row(self, entry_id: str) -> CheckRow:
        """One row of the "Calibration check" (2026-11-22, ``core.xps.calibration_check``): the sample's calibration method and
        reference line, the shift, the reference peak's calibrated position and FWHM (its current fit's largest component, the 2p3/2
        centre of a doublet; else measured on the background-subtracted peak, "(no fit)"), its pass energy and file."""
        e = self.require_entry(entry_id)
        cal = e.calibration
        kind = cal.reference
        method = {"c1s": "C 1s", "internal": "internal peak", "manual": "manual shift", "none": "none"}.get(kind, "")
        if kind == "preset":
            method = cal.preset_name or "preset"
        key = {"c1s": ("c1s", cal.reference_eV if cal.reference_eV is not None else 284.8),
               "preset": ("preset", cal.preset_name, cal.reference_eV), "internal": ("internal", cal.reference_eV)}.get(kind, (kind,))
        res = self.calibration_result(entry_id)
        row = CheckRow(e.acq_id, e.name, method, key, None, float(res.shift_eV) if res.ok else None)
        if kind in ("none", "manual"):
            row.problem = "no reference peak" if kind == "none" else "a typed shift: no reference peak"
            return row
        if not res.ok:
            row.problem = res.message
        ref_key = res.reference_region if res.ok else (cal.region_key if kind != "c1s" else None)
        if kind == "c1s" and ref_key is None:
            regs = self.sample_regions(entry_id, self.main_scope(entry_id))
            c1s = chosen_regions(regs, e.region_choice).get("C 1s")
            ref_key = c1s.key if c1s else None
        region = next((r for r in self.sample_regions(entry_id) if r.key == ref_key), None)
        if region is None:
            row.line = cal.preset_line if kind == "preset" else ("C 1s" if kind == "c1s" else None)
            row.problem = row.problem or "the reference region is not in this sample"
            return row
        row.line = region.line
        row.pass_energy_eV = region.pass_energy_eV
        row.filename = region.source_filename or region.source
        shift = row.shift_eV or 0.0
        got = self._fitted_components(entry_id, region.key)
        if got is not None and got[0]:
            main = max(got[0], key=lambda c: c.total_area)
            row.position_eV, row.fwhm_eV, row.source = float(main.center) + shift, float(main.fwhm), "fit"
            if got[3]:
                row.source = f"fit (outdated: {got[3]})"
            return row
        try:
            be, sub, _bg = self.subtracted(entry_id, region.key)
            pos, fwhm = measure_unfitted(be, sub)
        except (XpsStoreError, ValueError) as exc:
            row.problem = row.problem or f"{region.line}: {exc}"
            return row
        row.position_eV, row.fwhm_eV, row.source = pos + shift, fwhm, NO_FIT
        return row

    def calibration_check(self, entry_ids: list[str]) -> tuple[list[CheckRow], dict[str, float | None]]:
        """The rows of the samples ``entry_ids`` (a file id counts as its sample; each sample once) with their flags, and the
        spread of the calibrated positions and the median FWHM."""
        rows: list[CheckRow] = []
        seen: set[str] = set()
        for i in entry_ids:
            a = self.get(i)
            if a is None:
                continue
            eid = a.acq_id if a.is_entry else a.entry_id
            if eid in seen:
                continue
            seen.add(eid)
            try:
                rows.append(self.calibration_check_row(eid))
            except Exception as exc:  # one sample that cannot be read never hides the others; logged and said in its row
                logger.exception("XPS: calibration check of %s failed", eid)
                rows.append(CheckRow(eid, self.require_entry(eid).name, "?", ("?",), None, None, problem=str(exc)))
        return rows, check_flags(rows)

    def delete_acquisition(self, acq_id: str) -> bool:
        """Delete a sample entry with EVERY file of it (regions and points; one transaction), or one file that is not the entry.
        False when it did not exist."""
        acq = self.get(acq_id)
        if acq is None:
            return False
        ids = [m.acq_id for m in self.members(acq_id)] if acq.is_entry else [acq_id]
        marks = ", ".join("?" * len(ids))

        def _do() -> None:
            for table in ("xps_points", "xps_regions", "xps_acquisitions"):
                self._con.execute(f"DELETE FROM {table} WHERE acq_id IN ({marks})", ids)

        self._tx(_do)
        return True

    def set_region_choice(self, entry_id: str, line: str, key: str) -> XpsAcquisition:
        """Use the copy ``key`` of ``line`` (a line measured in more than one file, or twice in one)."""
        entry = self.require_entry(entry_id)
        if key not in {r.key for r in self.sample_regions(entry_id) if r.line == line}:
            raise XpsStoreError(f"{key} is not a {line} region of {entry_id}.")
        return self.set_sample_setting(entry_id, "region_choice", {**entry.region_choice, line: key})

    def set_sample_setting(self, entry_id: str, key: str, value: Any) -> XpsAcquisition:
        """Store one sample-level setting in ``meta["sample"]`` (``None`` removes it)."""
        entry = self.require_entry(entry_id)
        meta = dict(entry.meta)
        sample = dict(entry.sample_settings)
        if value is None:
            sample.pop(key, None)
        else:
            sample[key] = value
        meta["sample"] = sample
        meta_json, _cal = self._for_write(entry_id, meta, None)

        def _do() -> None:
            self._con.execute(
                "UPDATE xps_acquisitions SET meta_json = ?, updated_at = ? WHERE acq_id = ?",
                [meta_json, _now(), entry_id],
            )

        self._tx(_do)
        return self.require(entry_id)

    # ---- backgrounds (Phase 14b): one spec per region key, stored with the sample (``meta.sample.backgrounds``)

    def background_spec(self, entry_id: str, key: str) -> BackgroundSpec:
        """The stored background of one region of a sample, or the default (Shirley over the automatic range)."""
        entry = self.require_entry(entry_id)
        stored = (entry.sample_settings.get("backgrounds") or {}).get(key)
        return BackgroundSpec.from_dict(stored) if stored is not None else BackgroundSpec()

    def set_background(self, entry_id: str, key: str, spec: BackgroundSpec) -> XpsAcquisition:
        """Store the background of one region (validated: a known method, a finite range and split)."""
        entry = self.require_entry(entry_id)
        if key not in {r.key for r in self.sample_regions(entry_id)}:
            raise XpsStoreError(f"{key} is not a region of {entry_id}.")
        if spec.method not in BG_METHODS:
            raise XpsStoreError(f"Unknown background '{spec.method}'.")
        for name, v in (("start", spec.lo_eV), ("end", spec.hi_eV), ("split", spec.split_eV)):
            if v is not None and not math.isfinite(v):
                raise XpsStoreError(f"The background {name} must be a finite number of eV.")
        n = spec.avg_points
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 50:
            raise XpsStoreError("The endpoint averaging must be a whole number of points from 1 to 50.")
        if not (spec.tougaard_C > 0 and math.isfinite(spec.tougaard_C)):
            raise XpsStoreError("The Tougaard C must be a positive number of eV².")
        backgrounds = dict(entry.sample_settings.get("backgrounds") or {})
        backgrounds[key] = json.loads(spec.to_json())
        return self.set_sample_setting(entry_id, "backgrounds", backgrounds)

    def custom_backgrounds(self, entry_id: str) -> list[str]:
        """The narrow regions of a sample whose stored background is not the automatic Shirley (a typed end, another method, other
        averaging): what "Apply automatic Shirley to all regions" would replace. Region keys."""
        entry = self.require_entry(entry_id)
        stored = entry.sample_settings.get("backgrounds") or {}
        auto = BackgroundSpec()
        out = []
        for r in self.sample_regions(entry_id):
            if r.is_survey or r.key not in stored:
                continue
            spec = BackgroundSpec.from_dict(stored[r.key])
            if (spec.method, spec.lo_eV, spec.hi_eV, spec.avg_points) != (auto.method, None, None, auto.avg_points):
                out.append(r.key)
        return out

    def apply_auto_shirley(self, entry_id: str) -> list[tuple[str, str]]:
        """"Apply automatic Shirley to all regions" (2026-11-21, third round): every narrow region of every file of the sample gets a
        Shirley background over ITS OWN automatic range (the side minima of its main peak) with the default end averaging. A split the
        user typed (a window holding two lines) is kept. Returns ``(region key, "" or why no Shirley fits that region)`` per region;
        a region where no Shirley fits keeps the automatic Shirley stored (its message is shown, as for one region)."""
        entry = self.require_entry(entry_id)
        backgrounds = dict(entry.sample_settings.get("backgrounds") or {})
        regions = [r for r in self.sample_regions(entry_id) if not r.is_survey]
        for r in regions:
            old = BackgroundSpec.from_dict(backgrounds.get(r.key)) if r.key in backgrounds else BackgroundSpec()
            backgrounds[r.key] = json.loads(BackgroundSpec(split_eV=old.split_eV, tougaard_C=old.tougaard_C).to_json())
        self.set_sample_setting(entry_id, "backgrounds", backgrounds)
        logger.info("XPS: automatic Shirley applied to %d regions of %s", len(regions), entry_id)
        out = []
        for r in regions:
            try:
                res = self.background_result(entry_id, r.key)
                out.append((r.key, "" if res.ok else res.message))
            except Exception as exc:  # one region that cannot be computed never stops the others; logged and said
                logger.exception("XPS: the automatic Shirley of %s could not be computed", r.key)
                out.append((r.key, str(exc)))
        return out

    def background_result(self, entry_id: str, key: str, cycle_index: int | None = None) -> BackgroundResult:
        """The stored background of one region computed on its points (as-measured axis). ``cycle_index`` ``None`` = the region's
        cycle (:meth:`key_cycle`: the template cycle of a depth-profile region, else 0)."""
        if cycle_index is None:
            cycle_index = self.key_cycle(entry_id, key)
        be, y = self.key_data(key, cycle_index)
        partner = self.region_doublet(entry_id, key)
        return compute_background(self.background_spec(entry_id, key), be, y, partner.search_offset_eV if partner else None)

    def region_line(self, entry_id: str, key: str) -> str:
        return next((r.line for r in self.sample_regions(entry_id) if r.key == key), "")

    def region_doublet(self, entry_id: str, key: str) -> DoubletDefault | None:
        """The project's doublet default of the region's line (``None`` = a singlet)."""
        return doublet_for(self.region_line(entry_id, key), self.list_line_defaults())

    def line_doublet(self, line: str) -> DoubletDefault | None:
        """The project's doublet-table row of any line (round 1122f: a component's own line), ``None`` = a singlet."""
        return doublet_for(line_base(line) if line else "", self.list_line_defaults())

    # ---- mixed regions (round 1122f): the lines inside one region's window (``meta.sample.region_lines``)

    def auto_region_lines(self, entry_id: str, key: str) -> list[str]:
        """The region's line, then the levels of the shipped table inside its window whose line the project knows for this sample (a
        line of the chemical-state library or another measured region): ``core.xps.region_lines.lines_in_window``."""
        reg = next((r for r in self.sample_regions(entry_id) if r.key == key), None)
        if reg is None:
            return []
        shift = self.fit_axis(entry_id, key)[0]
        known = [s.line for s in self.list_state_names()] + [r.line for r in self.sample_regions(entry_id) if not r.is_survey]
        return lines_in_window(reg.line, min(reg.start_eV, reg.end_eV) + shift, max(reg.start_eV, reg.end_eV) + shift, known)

    def window_line_choices(self, entry_id: str, key: str) -> list[str]:
        """Round 1122g, "Add line ▾": every level of the shipped table inside the region's window (calibrated axis) that is not in
        "Lines in this region" yet, by energy."""
        reg = next((r for r in self.sample_regions(entry_id) if r.key == key), None)
        if reg is None:
            return []
        shift = self.fit_axis(entry_id, key)[0]
        every = lines_in_window(reg.line, min(reg.start_eV, reg.end_eV) + shift, max(reg.start_eV, reg.end_eV) + shift, None)
        have = {line_base(x) for x in self.region_lines(entry_id, key)}
        return [ln for ln in every if line_base(ln) not in have]

    def stored_region_lines(self, entry_id: str, key: str) -> list[str] | None:
        """The lines the user typed for this region, or ``None`` (the automatic list is used)."""
        got = (self.require_entry(entry_id).sample_settings.get("region_lines") or {}).get(key)
        return [str(x) for x in got] if isinstance(got, list) and got else None

    def region_lines(self, entry_id: str, key: str) -> list[str]:
        """"Lines in this region": the stored list, else the automatic one; the region's own line always first."""
        own = line_base(self.region_line(entry_id, key)) if self.region_line(entry_id, key) else ""
        got = self.stored_region_lines(entry_id, key) or self.auto_region_lines(entry_id, key)
        rest = [ln for ln in got if line_base(ln) != own]
        return ([own] if own else []) + rest

    def set_region_lines(self, entry_id: str, key: str, text: str | list[str] | None) -> list[str]:
        """Store "Lines in this region" (``None`` / empty = back to the automatic list). The region's own line is always kept."""
        entry = self.require_entry(entry_id)
        if key not in {r.key for r in self.sample_regions(entry_id)}:
            raise XpsStoreError(f"{key} is not a region of {entry_id}.")
        lines = parse_lines(", ".join(text) if isinstance(text, list) else str(text or ""))
        stored = dict(entry.sample_settings.get("region_lines") or {})
        if lines:
            stored[key] = lines
        else:
            stored.pop(key, None)
        self.set_sample_setting(entry_id, "region_lines", stored or None)
        return self.region_lines(entry_id, key)

    def set_component_line(self, entry_id: str, key: str, cid: str, line: str | None) -> XpsAcquisition:
        """Put one component on another line of the region (round 1122f): its singlet / doublet follows that line's doublet-table row
        (s: singlet; p, d, f: the row's splitting, ratio and FWHM policy) unless its override says otherwise."""
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        region = self.region_line(entry_id, key)
        target = line_base(line) if line and str(line).strip() else line_base(region)
        allowed = {line_base(x) for x in self.region_lines(entry_id, key)}
        if target not in allowed:
            raise XpsStoreError(f"{target} is not in this region's lines ({', '.join(sorted(allowed))}): add it to Lines in this region first.")
        try:
            new = replace(comp.apply_line(target, self.line_doublet(target), region), line_by_hand=True)  # round 1122g: by hand
        except FitError as exc:
            raise XpsStoreError(str(exc)) from exc
        return self.set_fit_model(entry_id, key, FitModel([new if c.cid == cid else c for c in model.components]))

    def state_line(self, entry_id: str, key: str, comp: Any, state: str) -> str | None:
        """The line a component named ``state`` belongs on (round 1122g, B b): its current line when the library has ``state`` on that
        line, else the first of "Lines in this region" that has ``state`` in the library; ``None`` = no such line in this region."""
        on = [line_base(r.line) for r in self.list_state_names() if r.name == state and r.line]
        if not on:
            return None
        region = self.region_line(entry_id, key)
        current = line_base(component_line(comp, region))
        if current in on:
            return current
        return next((line_base(ln) for ln in self.region_lines(entry_id, key) if line_base(ln) in on), None)

    def line_warnings(self, entry_id: str, key: str) -> list[str]:
        """Round 1122g (B e): a component named after a state that the library has only on another line of this region, while the
        component sits on the region's line (e.g. "V5+" left on O 1s), e.g. "V5+ is a V 2p state in your library but sits on O 1s
        (a singlet): set its Line to V 2p"."""
        region = self.region_line(entry_id, key)
        lines = {line_base(x) for x in self.region_lines(entry_id, key)}
        lib: dict[str, set[str]] = {}
        for r in self.list_state_names():
            if r.line:
                lib.setdefault(r.name, set()).add(line_base(r.line))
        out = []
        for c in self.fit_model(entry_id, key).components:
            on = lib.get(c.state or "")
            here = line_base(component_line(c, region))
            if not on or here in on:
                continue
            other = sorted(on & lines) or sorted(on)
            kind = "a doublet" if c.doublet else "a singlet"
            fix = f": set its Line to {other[0]}" if other[0] in lines else f" (add {other[0]} under Lines in this region, then set its Line)"
            out.append(f"{c.name}: {c.state} is a {' / '.join(other)} state in your library but sits on {here} ({kind}){fix}")
        return out

    def set_component_kind(self, entry_id: str, key: str, cid: str, kind: str | None) -> XpsAcquisition:
        """The per-component override "singlet" / "doublet" (``None`` = as its line says; round 1122f)."""
        if kind not in (None, "singlet", "doublet"):
            raise XpsStoreError("The peak type is singlet, doublet or as its line says.")
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        ln = component_line(comp, self.region_line(entry_id, key))
        dbl = self.line_doublet(ln)
        if kind == "doublet" and dbl is None:
            raise XpsStoreError(no_doublet_message(comp.name, ln))  # round 1122g (B e): an s level says so
        try:
            new = replace(comp, peak_kind=kind).apply_kind(dbl)
        except FitError as exc:
            raise XpsStoreError(str(exc)) from exc
        return self.set_fit_model(entry_id, key, FitModel([new if c.cid == cid else c for c in model.components]))

    # ---- peak fits (Phase 14c): one model (+ the last result) per region key, with the sample (``meta.sample.fits``)

    def _fit_record(self, entry_id: str, key: str) -> dict[str, Any]:
        entry = self.require_entry(entry_id)
        rec = (entry.sample_settings.get("fits") or {}).get(key)
        return rec if isinstance(rec, dict) else {}

    def fit_model(self, entry_id: str, key: str) -> FitModel:
        return FitModel.from_dict(self._fit_record(entry_id, key).get("model"))

    def fit_record(self, entry_id: str, key: str) -> tuple[FitModel, dict[str, Any] | None, bool]:
        """``(model, stored result or None, stale)``: the result is stale when something it depends on changed after the fit
        (``fit_outdated`` says what)."""
        model, result, why = self.fit_status(entry_id, key)
        return model, result, why is not None

    def fit_axis(self, entry_id: str, key: str | None = None) -> tuple[float, str | None]:
        """``(shift, warning)``: fits use the CALIBRATED axis (user's answer of 2026-11-16), i.e. the sample's calibration shift; the
        warning says when the sample is not calibrated (or its calibration cannot be computed), so the centres are as measured. With
        ``key`` the shift of that region's scope and cycle (a depth-profile region: the template cycle and its calibration rule)."""
        if key is not None and self.scope_of(entry_id, key) == SCOPE_PROFILE:
            used = self.cycle_calibration(entry_id, self.template_cycle(entry_id))
            if used.reference == "none":
                return 0.0, "This cycle is not calibrated: the centres are on the axis as measured (step ① Calibrate)."
            res = self.region_calibration(entry_id, key)
            if not res.ok:
                return 0.0, f"The calibration cannot be computed ({res.message}): the centres are on the axis as measured."
            return float(res.shift_eV), None
        entry = self.require_entry(entry_id)
        if entry.calibration.reference == "none":
            return 0.0, "This sample is not calibrated: the centres are on the axis as measured (step ① Calibrate)."
        cal = self.calibration_result(entry_id)
        if not cal.ok:
            return 0.0, f"The calibration cannot be computed ({cal.message}): the centres are on the axis as measured."
        return float(cal.shift_eV), None

    def _fit_context(self, entry_id: str, key: str) -> dict[str, Any]:
        """What a fit depends on besides its components (compared to tell an outdated fit): the background, the FWHM limits and the
        calibration shift of the axis it was made on."""
        shift, warn = self.fit_axis(entry_id, key)
        ctx = {
            "background": json.loads(self.background_spec(entry_id, key).to_json()), "limits": self.fit_limits().to_dict(),
            "shift_eV": round(shift, 6), "calibrated": warn is None, "weighting": WEIGHTING,
        }  # fmt: skip
        if self.scope_of(entry_id, key) == SCOPE_PROFILE:
            ctx["cycle"] = self.template_cycle(entry_id)  # a fit of a profile region is a fit of the template cycle
        return ctx

    def _context_change(self, entry_id: str, key: str, stored: dict[str, Any]) -> str | None:
        now = self._fit_context(entry_id, key)
        if stored.get("background") != now["background"]:
            return "the background changed"
        if FitLimits.from_dict(stored.get("limits")) != FitLimits.from_dict(now["limits"]):
            return "the FWHM limits changed"
        if stored.get("weighting") != now["weighting"]:
            return "made without the counting-noise weights (refit to use them)"
        if stored.get("cycle", now.get("cycle")) != now.get("cycle"):
            return f"the template cycle changed (now cycle {now.get('cycle')})"
        old = stored.get("shift_eV")
        if isinstance(old, int | float) and abs(float(old) - now["shift_eV"]) > 1e-6:
            moved = now["shift_eV"] - float(old)
            return f"the calibration changed: the centres moved by {moved:+.3f} eV with it"
        return None

    def fit_status(self, entry_id: str, key: str) -> tuple[FitModel, dict[str, Any] | None, str | None]:
        """``(model, stored result or None, why the result is outdated or None)``."""
        rec = self._fit_record(entry_id, key)
        model = FitModel.from_dict(rec.get("model"))
        result = rec.get("result") if isinstance(rec.get("result"), dict) else None
        why = None
        if result is not None:
            why = "the components changed" if not model.matches_digest(rec.get("model_digest")) else self._context_change(entry_id, key, rec)
        return model, result, why

    def copy_status(self, entry_id: str, key: str) -> str:
        """What has been done on one region (copy) of a sample (2026-11-21, second round: shown next to each copy in This region):
        ``fitted`` (a current fit), ``fit outdated`` (a fit made before a change), ``background`` (a background set, no fit) or ``""``."""
        entry = self.require_entry(entry_id)
        rec = (entry.sample_settings.get("fits") or {}).get(key)
        if isinstance(rec, dict) and isinstance(rec.get("result"), dict):
            return "fitted" if self.fit_status(entry_id, key)[2] is None else "fit outdated"
        return "background" if key in (entry.sample_settings.get("backgrounds") or {}) else ""

    def fit_candidates(self, entry_id: str, key: str) -> list[dict[str, Any]]:
        """The models the last "Detect peaks" tried (``{"n", "bic", "dbic", "kept", "note", "result", "in_use"}``), or ``[]`` once
        the background, the limits or the calibration changed since."""
        rec = self._fit_record(entry_id, key)
        cands = rec.get("candidates")
        ctx = rec.get("candidates_context")
        if not isinstance(cands, list) or not isinstance(ctx, dict) or self._context_change(entry_id, key, ctx) is not None:
            return []
        digest = FitModel.from_dict(rec.get("model")).digest()
        out = []
        for c in cands:
            if isinstance(c, dict) and isinstance(c.get("result"), dict):
                in_use = FitModel.from_dict(c["result"].get("model")).digest() == digest
                out.append({**c, "in_use": in_use})
        return out

    def use_candidate(self, entry_id: str, key: str, n: int) -> XpsAcquisition:
        """Use the model with ``n`` components that "Detect peaks" tried (its fitted values and quality)."""
        cand = next((c for c in self.fit_candidates(entry_id, key) if c.get("n") == n), None)
        if cand is None:
            raise XpsStoreError(f"No detected model with {n} components to use: press Detect peaks again.")
        if cand.get("info_only") or "comparison only" in str(cand.get("note") or ""):
            raise XpsStoreError(
                f"The model with {n} components adds a component where no peak stands out; its ΔBIC is information only. "
                "Add a component there with Place peak."
            )
        rec = dict(self._fit_record(entry_id, key))
        model = FitModel.from_dict(cand["result"].get("model"))
        rec.update(
            model=model.to_dict(), model_digest=model.digest(), result=cand["result"], fitted_at=_now(), **self._fit_context(entry_id, key)
        )
        return self._write_fit(entry_id, key, rec)

    def _write_fit(self, entry_id: str, key: str, record: dict[str, Any] | None) -> XpsAcquisition:
        entry = self.require_entry(entry_id)
        if key not in {r.key for r in self.sample_regions(entry_id)}:
            raise XpsStoreError(f"{key} is not a region of {entry_id}.")
        fits = dict(entry.sample_settings.get("fits") or {})
        if record is None:
            fits.pop(key, None)
        else:
            fits[key] = record
        return self.set_sample_setting(entry_id, "fits", fits)

    def set_fit_model(self, entry_id: str, key: str, model: FitModel) -> XpsAcquisition:
        """Store the components (an edit): a stored result stays, marked stale until the next fit."""
        rec = dict(self._fit_record(entry_id, key))
        rec["model"] = model.to_dict()
        return self._write_fit(entry_id, key, rec if model.components or rec.get("result") else None)

    def clear_fit(self, entry_id: str, key: str) -> XpsAcquisition:
        return self._write_fit(entry_id, key, None)

    def fit_snapshot(self, entry_id: str, key: str) -> dict[str, Any] | None:
        """The region's whole fit record (model and last result) as stored, for an undo (round 1122g); ``None`` = no fit."""
        rec = self._fit_record(entry_id, key)
        return json.loads(json.dumps(rec)) if rec else None

    def restore_fit(self, entry_id: str, key: str, snapshot: dict[str, Any] | None) -> XpsAcquisition:
        """Put back a record taken by :meth:`fit_snapshot` (the result comes back with it, so a fit that was current stays current)."""
        return self._write_fit(entry_id, key, json.loads(json.dumps(snapshot)) if snapshot else None)

    def remove_component(self, entry_id: str, key: str, cid: str) -> tuple[XpsAcquisition, str]:
        """Remove one component (round 1122g: the row's trash icon); links to it become own values with their current numbers.
        Returns the stored entry and the removed component's name."""
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        kept = [c for c in model.components if c.cid != cid]
        for c in kept:
            if c.center_ref == cid:
                c.center_ref = None
            if c.fwhm_ref == cid:
                c.fwhm_ref = None
            if c.area_ref == cid:
                c.area_ref = None
        return self.set_fit_model(entry_id, key, FitModel(kept)), comp.name

    def subtracted(
        self, entry_id: str, key: str, cycle_index: int | None = None, spec: BackgroundSpec | None = None,
    ) -> tuple[np.ndarray, np.ndarray, BackgroundResult]:  # fmt: skip
        """``(binding energy as measured, data − background)`` inside the background range, ascending, and the background. Raises
        ``XpsStoreError`` when there is no background to fit on.

        The components are stored on this as-measured axis and every centre shown or reported is the stored one + the calibration
        shift (``fit_axis``): a fit is translation-invariant, so this IS the fit on the calibrated axis, and a later calibration
        moves the centres with it (the fit then shows as outdated, ``fit_status``)."""
        if cycle_index is None:
            cycle_index = self.key_cycle(entry_id, key)
        be, y = self.key_data(key, cycle_index)
        if spec is None:
            bg = self.background_result(entry_id, key, cycle_index)
        else:  # round 1124 night ("Diagnose residual", fix e): another background, not stored
            partner = self.region_doublet(entry_id, key)
            bg = compute_background(spec, be, y, partner.search_offset_eV if partner else None)
        if not bg.ok:
            raise XpsStoreError(f"No background to fit on: {bg.message} (step ② Background).")
        be = np.asarray(be, dtype=float)
        y = np.asarray(y, dtype=float)
        if (spec or self.background_spec(entry_id, key)).method == "none":
            m = np.ones(be.shape, dtype=bool)
            sub = y
        else:
            m = ~np.isnan(bg.background)
            sub = y - bg.background
        order = np.argsort(be[m])
        return be[m][order], sub[m][order], bg

    def fit_data(
        self, entry_id: str, key: str, cycle_index: int | None = None, spec: BackgroundSpec | None = None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:  # fmt: skip
        """``(binding energy as measured, data − background, σ per point)`` for a weighted fit: σ from the counting noise of the
        measured data before the background is removed (``core.xps.fit.poisson_sigma``). ``cycle_index``: one cycle of a profile."""
        if cycle_index is None:
            cycle_index = self.key_cycle(entry_id, key)
        e, sub, _bg = self.subtracted(entry_id, key, cycle_index, spec)
        be, y = self.key_data(key, cycle_index)
        order = np.argsort(np.asarray(be, dtype=float))
        sig_all = poisson_sigma(np.asarray(y, dtype=float)[order])
        sig = np.interp(e, np.asarray(be, dtype=float)[order], sig_all)
        return e, sub, sig

    def _store_result(
        self, entry_id: str, key: str, res: FitResult, detected: bool = False, not_detected: list[dict] | None = None,
        template: str | None = None, not_measured: list[dict] | None = None,
    ) -> FitResult:  # fmt: skip
        """Store a fit; "Detect peaks" (``detected``) also stores the models it tried, a plain fit keeps the earlier ones."""
        ctx = self._fit_context(entry_id, key)
        rec = {
            "model": res.model.to_dict(), "model_digest": res.model.digest(), "result": res.to_dict(), "fitted_at": _now(), **ctx,
        }  # fmt: skip
        old = self._fit_record(entry_id, key)
        if detected:
            rec["candidates"] = [c.to_dict() for c in res.candidates]
            rec["candidates_context"] = ctx
        elif "candidates" in old:
            rec["candidates"], rec["candidates_context"] = old["candidates"], old.get("candidates_context")
        # round 1122c: states a fit template dropped ("not detected", with the upper bound of their area) stay while they are not in
        # the model; a new model from Detect peaks / Seed (``detected`` / ``not_detected=[]``) starts without them
        nd = not_detected if not_detected is not None else ([] if detected else old.get("not_detected") or [])
        present = {(c.state or "").casefold() for c in res.model.components}
        nd = [d for d in nd if isinstance(d, dict) and str(d.get("state", "")).casefold() not in present]
        if nd:
            rec["not_detected"] = nd
        if old.get("template") and not detected and not_detected is None:
            rec["template"] = old["template"]
        if template is not None:
            rec["template"] = template
        # round 1122g (B f): the template's states outside the measured BE range ("not measured": a gap, never "not detected")
        nm = not_measured if not_measured is not None else ([] if detected or not_detected is not None else old.get("not_measured") or [])
        nm = [d for d in nm if isinstance(d, dict) and str(d.get("state", "")).casefold() not in present]
        if nm:
            rec["not_measured"] = nm
        if res.ok:
            self._write_fit(entry_id, key, rec)
        return res

    def run_fit(self, entry_id: str, key: str) -> FitResult:
        """Fit the stored components on the background-subtracted data and store the fitted values and the quality."""
        e, y, sig = self.fit_data(entry_id, key)
        res = fit_region(e, y, self.fit_model(entry_id, key), limits=self.fit_limits(), sigma=sig)
        return self._store_result(entry_id, key, res)

    # ---- "Diagnose residual" (round 1124 night; core/xps/diagnose.py): advisory, nothing is stored until apply_diagnosis

    def model_elements(self, entry_id: str, key: str) -> list[str]:
        """The elements of the lines of the region's components (default ticks of "Diagnose residual", fix a)."""
        line = self.region_line(entry_id, key)
        out: list[str] = []
        for c in self.fit_model(entry_id, key).components:
            el = element_of(component_line(c, line))
            if el and el not in out:
                out.append(el)
        return out

    def region_elements(self, entry_id: str, key: str) -> list[str]:
        """The elements of the region's lines (the chips of "Diagnose residual"), in line order."""
        out: list[str] = []
        for ln in self.region_lines(entry_id, key):
            el = element_of(ln)
            if el and el not in out:
                out.append(el)
        return out

    def diagnose_residual(self, entry_id: str, key: str, elements: list[str] | None = None) -> Diagnosis:
        """Diagnose the residual of the region's current fit (``core.xps.diagnose.diagnose``); ``elements`` = the elements whose
        library states fix a may add (``None`` = those already in the model). Stores nothing. Raises when the region has no current
        fit (an outdated fit must be refitted first: press Fit)."""
        model, result, why = self.fit_status(entry_id, key)
        if not model.components or result is None:
            raise XpsStoreError("Fit the region first: Diagnose residual looks at the residual of the current fit.")
        if why is not None:
            raise XpsStoreError(f"The fit is outdated ({why}): press Fit first, then Diagnose residual.")
        e, y, sig = self.fit_data(entry_id, key)
        line = self.region_line(entry_id, key)
        lines = self.region_lines(entry_id, key) or [line]
        doublets = {ln: (self.region_doublet(entry_id, key) if same_line(ln, line) else self.line_doublet(ln)) for ln in lines}
        spec = self.background_spec(entry_id, key)
        alt: list[AltData] = []
        candidates: list[tuple[str, BackgroundSpec]] = []
        if spec.method in ("shirley", "tougaard") and (spec.lo_eV is not None or spec.hi_eV is not None):
            candidates.append(("Shirley over the range detected again (side minima of the main peak)",
                               replace(spec, method="shirley", lo_eV=None, hi_eV=None)))  # fmt: skip
        if spec.method != "tougaard":
            candidates.append(("Tougaard background over the same range", replace(spec, method="tougaard")))
        for label, alt_spec in candidates:
            try:
                ae, ay, asig = self.fit_data(entry_id, key, spec=alt_spec)
            except XpsStoreError as exc:  # listed as left out, with the reason (never dropped silently)
                logger.info("XPS diagnose: background option %s not usable: %s", label, exc)
                empty = np.zeros(0)
                alt.append(AltData(label, alt_spec, empty, empty, empty, error=str(exc)))
                continue
            alt.append(AltData(label, alt_spec, ae, ay, asig))
        shift = self.fit_axis(entry_id, key)[0]
        diag = diagnose(
            e, y, sig, model, region_line=line, lines=lines, rows=self.list_state_names(), doublets=doublets,
            elements=set(elements) if elements is not None else None, shift_eV=shift, limits=self.fit_limits(), alt_data=alt,
        )  # fmt: skip
        logger.info("XPS diagnose %s %s: %d features, %d options, %d left out", entry_id, key, len(diag.features), len(diag.options),
                    len(diag.left_out))  # fmt: skip
        return diag

    def diagnosis_snapshot(self, entry_id: str, key: str) -> dict[str, Any]:
        """What "Apply" of a diagnosis option may change (the fit record and the stored background), for Undo."""
        stored = (self.require_entry(entry_id).sample_settings.get("backgrounds") or {}).get(key)
        return {"fit": self.fit_snapshot(entry_id, key), "background": json.loads(json.dumps(stored)) if stored is not None else None}

    def restore_diagnosis(self, entry_id: str, key: str, snapshot: dict[str, Any]) -> XpsAcquisition:
        """Undo of :meth:`apply_diagnosis`: the background and the fit record as they were."""
        entry = self.require_entry(entry_id)
        backgrounds = dict(entry.sample_settings.get("backgrounds") or {})
        if snapshot.get("background") is None:
            backgrounds.pop(key, None)
        else:
            backgrounds[key] = snapshot["background"]
        self.set_sample_setting(entry_id, "backgrounds", backgrounds)
        return self.restore_fit(entry_id, key, snapshot.get("fit"))

    def apply_diagnosis(self, entry_id: str, key: str, option: DiagnosisOption) -> FitResult:
        """Replace the region's fit with that of a diagnosis option (and, for a background option, its background first)."""
        res = option.result
        if res is None or not res.ok:
            raise XpsStoreError("This option has no fit to apply.")
        if option.background is not None:
            self.set_background(entry_id, key, option.background)
        logger.info("XPS diagnose %s %s: applied %s", entry_id, key, option.label)
        return self._store_result(entry_id, key, res)

    def detect_fit(self, entry_id: str, key: str, weak: bool = False) -> FitResult:
        """"Detect peaks": replace the components by detected ones, fitted (``core.xps.fit.detect_and_fit``); ``weak`` lowers the
        threshold a peak must pass (the "Weak signal" option)."""
        e, y, sig = self.fit_data(entry_id, key)
        old = self.fit_model(entry_id, key).components
        res = detect_and_fit(
            e, y, self.region_line(entry_id, key) or "Peak", self.region_doublet(entry_id, key), limits=self.fit_limits(), sigma=sig,
            settings=WEAK if weak else NORMAL,
        )  # fmt: skip
        if old and res.ok:  # names the user gave move to the new component at the same place (user's answer of 2026-11-16)
            line = self.region_line(entry_id, key) or "Peak"
            transfer_names(old, res.model.components, line)
            for cand in res.candidates:
                transfer_names(old, cand.result.model.components, line)
        return self._store_result(entry_id, key, res, detected=True)

    def splitting_sources(self, entry_id: str, key: str) -> list[dict[str, Any]]:
        """The splittings of the same line fitted elsewhere in the project (other regions or samples), to fix this region's doublets
        at one of them (answer of 2026-11-17: 151 Ti 2p ← 149 Ti 2p). From each stored fit and from the models its "Detect peaks"
        tried (a 1-doublet model can hold the value wanted). Each row: ``label``, ``value``, ``source`` (the text recorded)."""
        line = self.region_line(entry_id, key).split(" (")[0]
        out: list[dict[str, Any]] = []
        for entry in self.list_acquisitions():
            regs = {r.key: r for r in self.sample_regions(entry.acq_id)}
            for rkey, rec in (entry.sample_settings.get("fits") or {}).items():
                region = regs.get(rkey)
                if region is None or region.line.split(" (")[0] != line or (entry.acq_id == entry_id and rkey == key):
                    continue
                file = region.source
                models: list[tuple[str, dict]] = []
                if isinstance(rec.get("result"), dict) and rec["result"].get("ok"):
                    models.append(("fit", rec["result"].get("model") or {}))
                for cand in rec.get("candidates") or []:
                    if isinstance(cand, dict) and not cand.get("info_only") and isinstance(cand.get("result"), dict):
                        n = cand.get("n")
                        models.append((f"{n}-component model tried by Detect peaks", cand["result"].get("model") or {}))
                seen: set[tuple[str, float]] = set()
                for kind, m in models:
                    for c in FitModel.from_dict(m).components:
                        if not c.doublet or (kind, round(c.splitting, 4)) in seen:
                            continue
                        seen.add((kind, round(c.splitting, 4)))
                        where = f"{entry.name} (file {file}) · {c.name}"
                        out.append({
                            "label": f"{where} · {c.splitting:.3f} eV" + ("" if kind == "fit" else f" · {kind}"),
                            "value": float(c.splitting),
                            "source": f"{where}, {'its fit' if kind == 'fit' else 'the ' + kind} ({entry.acq_id}, {rkey})",
                        })  # fmt: skip
        return out

    def fix_splitting(self, entry_id: str, key: str, value: float, source: str, cids: list[str] | None = None) -> XpsAcquisition:
        """Fix the splitting of the doublets ``cids`` (all doublets of the region when ``None``) at ``value``, recording ``source``.
        The fit becomes outdated until refitted."""
        model = self.fit_model(entry_id, key)
        targets = [c for c in model.components if c.doublet and (cids is None or c.cid in cids)]
        if not targets:
            raise XpsStoreError("No doublet to fix the splitting of.")
        try:
            new = {c.cid: c.with_fixed_splitting(value, source) for c in targets}
        except FitError as exc:
            raise XpsStoreError(str(exc)) from exc
        model.components = [new.get(c.cid, c) for c in model.components]
        return self.set_fit_model(entry_id, key, model)

    def seed_plan(self, entry_id: str, key: str) -> dict[str, Any]:
        """What "Seed from chemical states" would use for a region (round 1122c): ``{"line", "match"`` (``LibraryMatch``: the states
        of the line, matched ignoring case, spaces and a spin-orbit suffix), ``"fallback"`` (same-element entries with an energy in the
        region's calibrated range, offered only when nothing matches), ``"range"`` (calibrated, eV) and ``"message"`` (why nothing
        matched: the line looked for and the closest library lines, or "")``}``."""
        line = self.region_line(entry_id, key)
        rows = self.list_state_names()
        match = library_match(line, rows, self.region_doublet(entry_id, key))
        lines = self.region_lines(entry_id, key)  # round 1122f: every line of the region, its own first
        matches = {line_base(line): match} | {ln: library_match(ln, rows, self.line_doublet(ln)) for ln in lines[1:]}
        any_state = any(m.states for m in matches.values())
        shift = self.fit_axis(entry_id, key)[0]
        reg = next((r for r in self.sample_regions(entry_id) if r.key == key), None)
        lo, hi = (min(reg.start_eV, reg.end_eV) + shift, max(reg.start_eV, reg.end_eV) + shift) if reg is not None else (0.0, 0.0)
        fallback = [] if any_state else energy_candidates(line, rows, lo, hi)
        return {"line": line, "match": match, "lines": lines, "matches": matches, "fallback": fallback, "range": (lo, hi),
                "message": "" if any_state else no_match_message(line, rows)}  # fmt: skip

    def seed_states(
        self, entry_id: str, key: str, window_eV: float = SEED_WINDOW_EV, chosen: list[str] | None = None, by_energy: bool = False,
    ) -> SeedOutcome:  # fmt: skip
        """"Seed from chemical states" (``core.xps.state_seed``): the region's components replaced by one per chemical state of its
        line (centre ± ``window_eV``, named), then fitted. ``chosen`` = the state names ticked in "Choose chemical states" (all when
        ``None``); ``by_energy`` = the user accepted the energy fallback (same-element entries in the region's range). Raises with the
        line looked for and the closest library lines when nothing matches."""
        plan = self.seed_plan(entry_id, key)
        line = plan["line"]
        matches: dict[str, Any] = {ln: m for ln, m in plan["matches"].items() if m.states}
        if not matches:
            if not (by_energy and plan["fallback"]):
                raise XpsStoreError(plan["message"])
            matches = {line_base(line): match_by_energy(line, plan["fallback"])}
        own = line_base(line)

        def chosen_for(ln: str) -> list[str] | None:  # "V 2p · V5+" = that line's state; a plain name = the region line's (round 1122f)
            if chosen is None:
                return None
            plain = [c for c in chosen if SEED_SEP not in c]
            tagged = [c.split(SEED_SEP, 1)[1] for c in chosen if SEED_SEP in c and line_base(c.split(SEED_SEP, 1)[0]) == ln]
            return tagged + (plain if ln == own else [])

        if chosen is not None and not any(m.chosen(chosen_for(ln)).states for ln, m in matches.items()):
            raise XpsStoreError("Tick at least one chemical state to seed.")
        e, y, sig = self.fit_data(entry_id, key)
        shift = self.fit_axis(entry_id, key)[0]
        comps: list[Any] = []
        skipped: list[str] = []
        notes: list[str] = []
        warnings: list[str] = []
        for ln, m in matches.items():
            try:
                part = seed_model(e, y, ln, [], shift, self.line_doublet(ln), window_eV, self.fit_limits(), match=m, chosen=chosen_for(ln))
            except ValueError as exc:
                raise XpsStoreError(str(exc)) from exc
            tag = "" if ln == own else f"{ln}: "
            skipped.extend(tag + s for s in part.skipped)
            notes.extend(tag + s for s in part.notes)
            warnings.extend(tag + s for s in part.warnings)
            for c in part.model.components:
                comps.append(replace(c, cid=f"c{len(comps) + 1}", line=None if ln == own else ln))
        model = FitModel(comps)
        if not model.components:
            raise XpsStoreError("No library energy of " + " / ".join(matches) + " lies in the fitted range: " + "; ".join(skipped) + ".")
        self.set_fit_model(entry_id, key, model)
        res = fit_region(e, y, model, limits=self.fit_limits(), sigma=sig)
        if res.ok:
            self._store_result(entry_id, key, res, not_detected=[])
        logger.info("XPS: %s %s seeded with %d chemical states (%s)", entry_id, key, len(model.components), ", ".join(matches))
        return SeedOutcome(res, skipped, notes, warnings)

    def seed_from_states(self, entry_id: str, key: str, window_eV: float = SEED_WINDOW_EV) -> tuple[FitResult, list[str]]:
        """:meth:`seed_states` with every state of the line; returns the fit and the states skipped."""
        out = self.seed_states(entry_id, key, window_eV)
        return out.result, out.skipped

    def _same_region(self, entry_id: str, line: str) -> SampleRegion | None:
        """The copy in use of ``line`` in a sample (``C 1s (2)`` and ``C 1s`` count as one line), or None."""
        entry = self.require_entry(entry_id)
        chosen = chosen_regions(self.sample_regions(entry_id, self.main_scope(entry_id)), entry.region_choice)
        return chosen.get(line) or next((r for k, r in chosen.items() if same_line(k, line)), None)

    def fit_targets(self, line: str, pass_energy_eV: float | None, exclude: str | None = None) -> list[dict[str, Any]]:
        """Every sample of the project as a possible target of a template or a fit model (round 1122e, "Choose samples…"):
        ``{"entry_id", "name", "ok", "reason"}``; ``ok`` = it has ``line`` at ``pass_energy_eV`` (any PE when ``None``). Only the
        region and its pass energy are checked here (fast); the background and the rest are checked by the Preview."""
        out: list[dict[str, Any]] = []
        for acq in self.list_acquisitions():
            if acq.acq_id == exclude:
                continue
            row: dict[str, Any] = {"entry_id": acq.acq_id, "name": acq.name, "ok": False, "reason": ""}
            try:
                region = self._same_region(acq.acq_id, line)
                if region is None:
                    row["reason"] = f"no {line} region"
                elif pass_energy_eV is not None and not same_pe(region.pass_energy_eV, pass_energy_eV):
                    copies = [r for r in self.sample_regions(acq.acq_id, self.main_scope(acq.acq_id)) if same_line(r.line, line)]
                    if copy_at_pe(copies, pass_energy_eV) is None:
                        pes = " / ".join(sorted({f"{r.pass_energy_eV:g}" for r in copies if r.pass_energy_eV is not None}))
                        row["reason"] = f"{line} only at PE {pes or '?'} eV, not {pass_energy_eV:g} eV"
                    else:
                        row["ok"] = True
                else:
                    row["ok"] = True
            except XpsStoreError as exc:
                row["reason"] = str(exc)
            out.append(row)
        return out

    def plan_fit_transfer(self, source_id: str, key: str, target_ids: list[str]) -> list[dict[str, Any]]:
        """What "Apply this fit model to ticked samples" would do (2026-11-21, third round): per target ``{"entry_id", "name", "key",
        "ok", "reason", "replaces", "pe"}`` (``replaces`` = the target region already holds components). The source itself is left out.

        Pass energies are never mixed (2026-11-22): each target gets the copy of the line at the SOURCE's pass energy (the copy in use
        when it has it, else another copy at that PE); a target without the line at that PE is skipped and says so."""
        line = self.region_line(source_id, key)
        if not self.fit_model(source_id, key).components:
            raise XpsStoreError(f"{self.require_entry(source_id).name} has no {line} components to apply: fit it first.")
        src_pe = next((r.pass_energy_eV for r in self.sample_regions(source_id) if r.key == key), None)
        out = []
        for tid in target_ids:
            if tid == source_id:
                continue
            row: dict[str, Any] = {"entry_id": tid, "name": tid, "key": None, "ok": False, "reason": "", "replaces": False, "pe": None}
            try:
                row["name"] = self.require_entry(tid).name
                region = self._same_region(tid, line)
                if region is not None and not same_pe(region.pass_energy_eV, src_pe):
                    copies = [r for r in self.sample_regions(tid, self.main_scope(tid)) if same_line(r.line, line)]
                    at_pe = copy_at_pe(copies, src_pe)
                    if at_pe is None:
                        pes = " / ".join(sorted({f"{r.pass_energy_eV:g}" for r in copies if r.pass_energy_eV is not None}))
                        src_txt = "?" if src_pe is None else f"{src_pe:g}"
                        row["reason"] = (f"no {line} at PE {src_txt} eV (only {pes} eV; the model comes from PE {src_txt} eV and pass "
                                         "energies are not mixed)")  # fmt: skip
                        out.append(row)
                        continue
                    region = at_pe
                if region is None:
                    row["reason"] = f"no {line} region"
                else:
                    row["pe"] = region.pass_energy_eV
                    row["key"] = region.key
                    act = self.active_analysis(tid)  # round 1122e: the Preview marks a target whose active analysis is the ★ primary
                    row["analysis"], row["primary"] = act.name, bool(act.primary)
                    bg = self.background_result(tid, region.key)
                    if not bg.ok:
                        row["reason"] = f"no background ({bg.message})"
                    else:
                        row["ok"] = True
                        row["replaces"] = bool(self.fit_model(tid, region.key).components)
            except XpsStoreError as exc:
                row["reason"] = str(exc)
            out.append(row)
        return out

    def apply_fit_model(self, source_id: str, key: str, target_ids: list[str], window_eV: float = SEED_WINDOW_EV) -> list[dict[str, Any]]:
        """"Apply this fit model to ticked samples": the source region's components, constraints and names copied to the same region
        (the copy in use) of each target (``core.xps.state_seed.transfer_model``: same calibrated centres, ± ``window_eV``), each target
        refitted and stored in its active analysis. Returns the plan rows with ``fitted`` (bool), ``r2``, ``not_significant`` (component
        names) and ``reason`` (why not fitted)."""
        source = self.fit_model(source_id, key)
        src_shift = self.fit_axis(source_id, key)[0]
        rows = self.plan_fit_transfer(source_id, key, target_ids)
        for row in rows:
            row.update(fitted=False, r2=None, not_significant=[])
            if not row["ok"]:
                continue
            tid, tkey = row["entry_id"], row["key"]
            try:
                e, y, sig = self.fit_data(tid, tkey)
                model = transfer_model(source, src_shift, e, y, self.fit_axis(tid, tkey)[0], window_eV)
                self.set_fit_model(tid, tkey, model)
                res = fit_region(e, y, model, limits=self.fit_limits(), sigma=sig)
            except (XpsStoreError, ValueError) as exc:
                row["reason"] = str(exc)
                continue
            if res.ok:
                self._store_result(tid, tkey, res)
                names = {c.cid: c.name for c in res.model.components}
                row.update(fitted=True, r2=res.metrics.get("r2"), not_significant=[names.get(c, c) for c in res.not_significant])
            else:
                row["reason"] = f"the fit failed: {res.message} (the components are stored, unfitted)"
        logger.info("XPS: the %s model of %s applied to %d samples", key, source_id, sum(1 for r in rows if r["fitted"]))
        return rows

    # ---- per-component constraints and fit templates (round 1122c, part 3)

    def components_at_limit(self, entry_id: str, key: str) -> dict[str, list[str]]:
        """``{cid: ["FWHM max", ...]}`` of the stored model: free values that ended on a bound (``core.xps.fit.components_at_limit``,
        the fit range = the background range)."""
        model = self.fit_model(entry_id, key)
        if not model.components:
            return {}
        try:
            e = self.subtracted(entry_id, key)[0]
        except XpsStoreError:
            return {}
        if not e.size:
            return {}
        return components_at_limit(model, float(e.min()), float(e.max()), self.fit_limits())

    def set_center_window(self, entry_id: str, key: str, cid: str, window_eV: float | None) -> XpsAcquisition:
        """A component's centre kept within ± ``window_eV`` of its library energy (its state's main peak, calibrated) or, without
        one, of the middle of its current window / its centre; ``None`` = anywhere in the fit range."""
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        if window_eV is None:
            comp.center_min = comp.center_max = None
        else:
            w = abs(float(window_eV))
            if not (0 < w <= SEED_WINDOW_MAX_EV):
                raise XpsStoreError(f"The centre window must be more than 0 and at most {SEED_WINDOW_MAX_EV:g} eV.")
            shift = self.fit_axis(entry_id, key)[0]
            lib = {s.name.casefold(): s.be_eV for s in library_match(self.region_line(entry_id, key), self.list_state_names(),
                                                                     self.region_doublet(entry_id, key)).states}  # fmt: skip
            be = lib.get((comp.state or "").casefold())
            if be is not None:
                anchor = be - shift
            elif comp.center_min is not None and comp.center_max is not None:
                anchor = (comp.center_min + comp.center_max) / 2.0
            else:
                anchor = comp.center
            comp.center_min, comp.center_max = anchor - w, anchor + w
            comp.center = min(max(comp.center, comp.center_min), comp.center_max)
        return self.set_fit_model(entry_id, key, model)

    def set_center_bounds(self, entry_id: str, key: str, cid: str, lo: float | None, hi: float | None) -> XpsAcquisition:
        """Round 1124: the lowest / highest centre (on the fit's own axis, as stored) a free centre may take, typed as Min / Max;
        ``None`` on a side = unbounded there. The centre is pulled inside. ``set_center_window`` is the same bound as ± a half-width."""
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        for v in (lo, hi):
            if v is not None and not math.isfinite(float(v)):
                raise XpsStoreError("Centre range: type a number of eV, or leave the box empty.")
        if lo is not None and hi is not None and not lo < hi:
            raise XpsStoreError("Centre range: Min must be lower than Max.")
        comp.center_min = None if lo is None else float(lo)
        comp.center_max = None if hi is None else float(hi)
        if comp.center_min is not None:
            comp.center = max(comp.center, comp.center_min)
        if comp.center_max is not None:
            comp.center = min(comp.center, comp.center_max)
        return self.set_fit_model(entry_id, key, model)

    def set_fwhm_bounds(self, entry_id: str, key: str, cid: str, fwhm_min: float | None, fwhm_max: float | None) -> XpsAcquisition:
        """A component's FWHM bounds typed by the user (``None`` = the project's limit on that side); a template keeps typed bounds."""
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        for v in (fwhm_min, fwhm_max):
            if v is not None and not (math.isfinite(v) and 0 < v <= FWHM_LIMIT_CEILING_EV):
                raise XpsStoreError(f"An FWHM bound must be a positive number of eV, at most {FWHM_LIMIT_CEILING_EV:g}.")
        lim = self.fit_limits()
        lo = fwhm_min if fwhm_min is not None else lim.fwhm_min
        hi = fwhm_max if fwhm_max is not None else lim.fwhm_max
        if hi <= lo:
            raise XpsStoreError(f"The largest FWHM ({hi:g} eV) must be above the smallest ({lo:g} eV).")
        comp.fwhm_min, comp.fwhm_max, comp.fwhm_bounds_typed = fwhm_min, fwhm_max, True
        comp.fwhm = min(max(comp.fwhm, lo), hi)
        return self.set_fit_model(entry_id, key, model)

    def set_fwhm_link(self, entry_id: str, key: str, cid: str, target: str | None) -> XpsAcquisition:
        """FWHM link of a component: ``None`` = its own; ``"shared"`` = one FWHM for every component of the region (they all follow
        the first); else the cid of another component (the same FWHM as it)."""
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        anchor = shared_fwhm_anchor(model)
        if target == "shared":
            return self.set_fit_model(entry_id, key, share_fwhm(model))
        if anchor is not None and target is None and comp.cid == anchor:  # leaving the shared group from its anchor: next one leads
            followers = [c for c in model.components if c.fwhm_ref == comp.cid]
            followers[0].fwhm_ref = None
            for c in followers[1:]:
                c.fwhm_ref = followers[0].cid
            return self.set_fit_model(entry_id, key, model)
        if target is not None:
            other = model.by_id(target)
            if other is None or other.cid == comp.cid:
                raise XpsStoreError("Choose another component to follow.")
            if other.fwhm_ref is not None:
                raise XpsStoreError(f"{other.name} follows another component's FWHM: link to a component with its own FWHM.")
            if any(c.fwhm_ref == comp.cid for c in model.components):
                raise XpsStoreError(f"Other components follow {comp.name}'s FWHM: unlink them first.")
            comp.fwhm_ref, comp.fwhm = other.cid, other.fwhm
        else:
            comp.fwhm_ref = None
        return self.set_fit_model(entry_id, key, model)

    #: the largest ΔBE (eV) a centre link may carry: a chemical shift, not a jump to another line
    CENTER_OFFSET_MAX_EV = 20.0

    def _link_target(self, model: FitModel, comp: Any, target: str, attr: str, label: str) -> Any:
        other = model.by_id(target)
        if other is None or other.cid == comp.cid:
            raise XpsStoreError(f"Choose another component for the {label} to follow.")
        if getattr(other, attr) is not None:
            raise XpsStoreError(f"{other.name}'s {label} follows another component: link to a component whose {label} is its own.")
        if any(getattr(c, attr) == comp.cid for c in model.components):
            raise XpsStoreError(f"Other components follow {comp.name}'s {label}: unlink them first.")
        return other

    def set_center_link(self, entry_id: str, key: str, cid: str, mode: str, offset_eV: float | None = None) -> XpsAcquisition:
        """A component's centre (round 1122c follow-up): ``"free"`` (within its window), ``"locked"`` (fixed at its current value) or
        the cid of another component, followed at a fixed offset ΔBE = this centre − that centre (``offset_eV``; default: the current
        difference). For a doublet the link is on the main peak; the partner follows through the splitting. The component's window
        is kept: it is where the centre goes back to when the link is removed (or its anchor is dropped from a template fit)."""
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        if mode in ("free", "locked"):
            if comp.center_ref is not None:
                ref = model.by_id(comp.center_ref)
                comp.center = (ref.center if ref is not None else comp.center) + comp.center_offset
            comp.center_ref, comp.fix_center = None, mode == "locked"
            return self.set_fit_model(entry_id, key, model)
        other = self._link_target(model, comp, mode, "center_ref", "centre")
        off = round(comp.center - other.center, 3) if offset_eV is None else float(offset_eV)
        if not (math.isfinite(off) and abs(off) <= self.CENTER_OFFSET_MAX_EV):
            raise XpsStoreError(f"ΔBE must be a number of eV within ± {self.CENTER_OFFSET_MAX_EV:g}.")
        comp.center_ref, comp.center_offset, comp.fix_center, comp.center = other.cid, off, False, other.center + off
        return self.set_fit_model(entry_id, key, model)

    def set_center_offset(self, entry_id: str, key: str, cid: str, offset_eV: float) -> XpsAcquisition:
        """ΔBE of a linked centre (eV, this centre − its anchor's)."""
        comp = self.fit_model(entry_id, key).by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        if comp.center_ref is None:
            raise XpsStoreError(f"{comp.name}'s centre is not linked: choose the component it follows first (Centre link).")
        return self.set_center_link(entry_id, key, cid, comp.center_ref, offset_eV)

    def set_area_link(self, entry_id: str, key: str, cid: str, target: str | None, ratio: float | None = None) -> XpsAcquisition:
        """A component's area = ``ratio`` × another component's area (``target`` = its cid; ``None`` = its own area). The default
        ratio is the current one. For doublets the ratio is between the main peaks, so the totals keep it too; each doublet's own
        partner ratio is unchanged."""
        model = self.fit_model(entry_id, key)
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        if target is None:
            comp.area_ref = None
            return self.set_fit_model(entry_id, key, model)
        other = self._link_target(model, comp, target, "area_ref", "area")
        k = (comp.area / other.area if other.area > 0 and comp.area > 0 else 1.0) if ratio is None else float(ratio)
        if not (math.isfinite(k) and k > 0):
            raise XpsStoreError("The area ratio k must be a positive number.")
        comp.area_ref, comp.area_ratio, comp.fix_area, comp.area = other.cid, round(k, 6), False, other.area * k
        return self.set_fit_model(entry_id, key, model)

    def set_area_ratio(self, entry_id: str, key: str, cid: str, ratio: float) -> XpsAcquisition:
        comp = self.fit_model(entry_id, key).by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        if comp.area_ref is None:
            raise XpsStoreError(f"{comp.name}'s area is not linked: choose the component it follows first (Area link).")
        return self.set_area_link(entry_id, key, cid, comp.area_ref, ratio)

    def list_fit_templates(self) -> list[FitTemplate]:
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_fit_templates'").fetchone()
        if not row or not row[0]:
            return []
        try:
            raw = json.loads(row[0])
        except ValueError:
            logger.warning("Unreadable XPS fit templates in the project; the list is shown empty.")
            return []
        return [t for t in (FitTemplate.from_dict(d) for d in raw if isinstance(raw, list)) if t is not None]

    def _write_templates(self, rows: list[FitTemplate]) -> None:
        with self.catalog.lock:
            self._con.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_fit_templates', ?)", [json.dumps([t.to_dict() for t in rows])]
            )

    def fit_template(self, name: str) -> FitTemplate:
        t = next((t for t in self.list_fit_templates() if t.name.casefold() == clean_template_name(name).casefold()), None)
        if t is None:
            raise XpsStoreError(f"No fit template called '{name}'.")
        return t

    def save_fit_template(self, entry_id: str, key: str, name: str) -> FitTemplate:
        """"Save as template": the region's model (states by name, doublet settings, line shape, constraints and links) under
        ``name`` (``core.xps.templates``), with the region's pass energy and its source."""
        rows = self.list_fit_templates()
        why = validate_template_name(name, [t.name for t in rows])
        if why:
            raise XpsStoreError(why)
        reg = next((r for r in self.sample_regions(entry_id) if r.key == key), None)
        try:
            t = template_from_model(
                name, self.region_line(entry_id, key), self.fit_model(entry_id, key), self.fit_axis(entry_id, key)[0],
                reg.pass_energy_eV if reg is not None else None, f"{self.require_entry(entry_id).name} ({key})", _now(),
            )  # fmt: skip
        except TemplateError as exc:
            raise XpsStoreError(str(exc)) from exc
        self._write_templates([*rows, t])
        logger.info("XPS: fit template '%s' saved from %s %s", t.name, entry_id, key)
        return t

    def rename_fit_template(self, name: str, new_name: str) -> FitTemplate:
        """Round 1124: a template under another name (same states, line, constraints); fits made with it are not touched (a fit keeps
        its own model; nothing links it back to the template)."""
        rows = self.list_fit_templates()
        old = self.fit_template(name)
        why = validate_template_name(new_name, [t.name for t in rows if t.name != old.name])
        if why:
            raise XpsStoreError(why)
        renamed = replace(old, name=clean_template_name(new_name))
        self._write_templates([renamed if t.name == old.name else t for t in rows])
        return renamed

    def delete_fit_template(self, name: str) -> None:
        rows = self.list_fit_templates()
        keep = [t for t in rows if t.name.casefold() != clean_template_name(name).casefold()]
        if len(keep) == len(rows):
            raise XpsStoreError(f"No fit template called '{name}'.")
        self._write_templates(keep)

    def plan_template(self, name: str, target_ids: list[str]) -> list[dict[str, Any]]:
        """What "Apply template to ticked samples" would do: per sample ``{"entry_id", "name", "key", "ok", "reason", "replaces",
        "pe"}``. Each sample gets the copy of the template's line at the template's pass energy (the copy in use when it has it);
        pass energies are never mixed: a sample without the line at that PE is skipped and says so. A template saved without a pass
        energy uses the copies in use, and refuses when they differ."""
        t = self.fit_template(name)
        out = []
        for tid in target_ids:
            row: dict[str, Any] = {"entry_id": tid, "name": tid, "key": None, "ok": False, "reason": "", "replaces": False, "pe": None}
            try:
                row["name"] = self.require_entry(tid).name
                region = self._same_region(tid, t.line)
                if region is None:
                    row["reason"] = f"no {t.line} region"
                    out.append(row)
                    continue
                if t.pass_energy_eV is not None and not same_pe(region.pass_energy_eV, t.pass_energy_eV):
                    copies = [r for r in self.sample_regions(tid, self.main_scope(tid)) if same_line(r.line, t.line)]
                    at_pe = copy_at_pe(copies, t.pass_energy_eV)
                    if at_pe is None:
                        pes = " / ".join(sorted({f"{r.pass_energy_eV:g}" for r in copies if r.pass_energy_eV is not None}))
                        row["reason"] = (f"no {t.line} at PE {t.pass_energy_eV:g} eV (only {pes} eV; the template comes from PE "
                                         f"{t.pass_energy_eV:g} eV and pass energies are not mixed)")  # fmt: skip
                        out.append(row)
                        continue
                    region = at_pe
                row["pe"], row["key"] = region.pass_energy_eV, region.key
                act = self.active_analysis(tid)
                row["analysis"] = act.name + (" ★" if act.primary else "")
                row["primary"] = bool(act.primary)
                bg = self.background_result(tid, region.key)
                if not bg.ok:
                    row["reason"] = f"no background ({bg.message})"
                else:
                    row["ok"] = True
                    row["replaces"] = bool(self.fit_model(tid, region.key).components)
            except XpsStoreError as exc:
                row["reason"] = str(exc)
            out.append(row)
        pes = {round(float(r["pe"]), 3) for r in out if r["ok"] and r["pe"] is not None}
        if len(pes) > 1:
            raise XpsStoreError("The ticked samples' " + t.line + " copies were measured at different pass energies ("
                                + " / ".join(f"{p:g}" for p in sorted(pes)) + " eV): pass energies are not mixed. Tick samples of "
                                "one pass energy, or save the template from a region so it carries its pass energy.")  # fmt: skip
        return out

    def apply_template(self, name: str, target_ids: list[str], prune: bool = True) -> list[dict[str, Any]]:
        """"Apply template to ticked samples": in each sample every state of the template is seeded at its library energy + the
        sample's calibration, with the template's constraints, and fitted; with ``prune`` the non-significant components are removed
        and the rest refitted until all are significant (``core.xps.templates.fit_parsimonious``). Dropped states are stored as "not
        detected" with the upper bound of their area. Writes into each sample's active analysis only. Returns the plan rows with
        ``fitted``, ``r2``, ``kept``, ``dropped`` (``DroppedState`` dicts), ``at_limit`` (``{state: [...]}``), ``notes``."""
        t = self.fit_template(name)
        rows = self.plan_template(name, target_ids)
        lib_rows = self.list_state_names()
        for row in rows:
            row.update(fitted=False, r2=None, kept=[], dropped=[], at_limit={}, notes=[], left_out=[])
            if not row["ok"]:
                continue
            tid, tkey = row["entry_id"], row["key"]
            try:
                e, y, sig = self.fit_data(tid, tkey)
                shift = self.fit_axis(tid, tkey)[0]
                match = library_match(self.region_line(tid, tkey), lib_rows, self.region_doublet(tid, tkey))
                by_line = {ln: {s.name.casefold(): s.be_eV for s in library_match(ln, lib_rows, self.line_doublet(ln)).states}
                           for ln in t.lines[1:]}  # round 1122f: the template's other lines  # fmt: skip
                raw_be = self.key_data(tkey)[0]
                measured = (float(np.min(raw_be)), float(np.max(raw_be))) if np.size(raw_be) else None
                left: list[dict] = []
                model, notes = build_model(t, e, y, shift, {s.name.casefold(): s.be_eV for s in match.states}, self.fit_limits(),
                                           by_line, measured_eV=measured, left_out=left)  # fmt: skip
                row["notes"], row["left_out"] = notes, left
                if not model.components:
                    row["reason"] = "no state of the template could be placed: " + "; ".join(f"{d['state']} ({d['reason']})" for d in left)
                    continue
                self.set_fit_model(tid, tkey, model)
                tf = fit_parsimonious(e, y, model, self.fit_limits(), sig, prune=prune)
            except (XpsStoreError, TemplateError, ValueError) as exc:
                row["reason"] = str(exc)
                continue
            if not tf.result.ok:
                row["reason"] = f"the fit failed: {tf.result.message} (the components are stored, unfitted)"
                continue
            line_of = {st.name.casefold(): t.state_line(st) for st in t.states}
            nd = [{**d.to_dict(), "state": d.name, "template": t.name, "line": line_of.get(d.name.casefold(), t.line)} for d in tf.dropped]
            self.set_fit_model(tid, tkey, tf.result.model)
            nm = [{"state": d["state"], "line": d["line"], "reason": d["reason"], "template": t.name} for d in left if d["kind"] == "not_measured"]
            self._store_result(tid, tkey, tf.result, not_detected=nd, template=t.name, not_measured=nm)
            row.update(fitted=True, r2=tf.result.metrics.get("r2"), kept=[c.state or c.name for c in tf.result.model.components],
                       dropped=[d.to_dict() for d in tf.dropped], at_limit=tf.at_limit, notes=[*notes, *tf.notes],
                       not_significant=[c.state or c.name for c in tf.result.model.components
                                        if c.cid in tf.result.not_significant])  # fmt: skip
        logger.info("XPS: template '%s' applied to %d samples", t.name, sum(1 for r in rows if r["fitted"]))
        return rows

    def not_measured(self, entry_id: str, key: str) -> dict[str, dict[str, Any]]:
        """``{state name: {"line", "reason", "template"}}``: the template's states outside this region's measured BE range (round 1122g,
        B f): not measured, so Compare leaves a gap there, never "not detected"."""
        rec = self._fit_record(entry_id, key)
        return {str(d["state"]): d for d in rec.get("not_measured") or [] if isinstance(d, dict) and d.get("state")}

    def not_detected(self, entry_id: str, key: str) -> dict[str, dict[str, Any]]:
        """``{state name: {"bound", "area", "sigma", "reason", "template"}}``: the states a fit template dropped from this region."""
        rec = self._fit_record(entry_id, key)
        return {str(d["state"]): d for d in rec.get("not_detected") or [] if isinstance(d, dict) and d.get("state")}

    def centre_warnings(self, entry_id: str, key: str, window_eV: float = SEED_WINDOW_EV) -> list[str]:
        """The named components of a region centred more than ``window_eV`` from their library energy (``core.xps.state_seed``)."""
        return centre_warnings(
            self.fit_model(entry_id, key), self.region_line(entry_id, key), self.list_state_names(), self.fit_axis(entry_id, key)[0],
            window_eV, self.region_doublet(entry_id, key),
        )  # fmt: skip

    def place_peak(self, entry_id: str, key: str, at_eV: float) -> tuple[FitResult, str]:
        """"Place peak": add a component (a doublet on a doublet line) at ``at_eV`` on the STORED axis, then fit everything.
        Returns the fit and the new component's name; when the fit fails the component stays (unfitted) and the result says why."""
        e, y, sig = self.fit_data(entry_id, key)
        model = self.fit_model(entry_id, key)
        try:
            comp = place_component(
                e, y, model, at_eV, self.region_line(entry_id, key) or "Peak", self.region_doublet(entry_id, key), limits=self.fit_limits()
            )
        except FitError as exc:
            raise XpsStoreError(str(exc)) from exc
        model.components.append(comp)
        self.set_fit_model(entry_id, key, model)
        res = fit_region(e, y, model, limits=self.fit_limits(), sigma=sig)
        if res.ok:
            self._store_result(entry_id, key, res)
        return res, comp.name

    # ---- the FWHM limits of a free component (project setting; user's answer of 2026-11-16: 0.5–6 eV by default)

    def fit_limits(self) -> FitLimits:
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_fit_limits'").fetchone()
        if not row or not row[0]:
            return FitLimits()
        try:
            return FitLimits.from_dict(json.loads(row[0]))
        except ValueError:
            logger.warning("Unreadable XPS fit limits in the project; the defaults are used.")
            return FitLimits()

    def save_fit_limits(self, limits: FitLimits) -> FitLimits:
        """Store the FWHM limits (validated). Fits made with other limits show as outdated until refitted."""
        why = limits.validate()
        if why:
            raise XpsStoreError(why)
        with self.catalog.lock:
            self._con.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_fit_limits', ?)", [json.dumps(limits.to_dict())]
            )
        return limits

    # ---- chemical-state names (project list the user types; user's answer of 2026-11-16)

    def list_state_names(self) -> list[StateName]:
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_state_names'").fetchone()
        if not row or not row[0]:
            return []
        try:
            raw = json.loads(row[0])
        except ValueError:
            logger.warning("Unreadable XPS chemical-state names in the project; the list is shown empty.")
            return []
        if not isinstance(raw, list):
            return []
        return [s for s in (StateName.from_dict(d) for d in raw) if s is not None]

    def state_name_usage(self) -> dict[str, int]:
        """``{name: number of fit components of any sample that carry it}``."""
        out: dict[str, int] = {}
        for entry in self.list_acquisitions():
            for rec in (entry.sample_settings.get("fits") or {}).values():
                if not isinstance(rec, dict):
                    continue
                for c in FitModel.from_dict(rec.get("model")).components:
                    if c.state:
                        out[c.state] = out.get(c.state, 0) + 1
        return out

    def save_state_names(self, rows: list[StateName]) -> list[StateName]:
        """Store the list (validated). A name that components still carry cannot be removed or renamed: they would lose it."""
        clean = [
            StateName(clean_state_name(r.name), " ".join((r.note or "").split()), clean_state_name(r.line), r.be_eV,
                      " ".join((r.source or "").split()), clean_state_name(r.group))
            for r in rows
        ]  # fmt: skip
        why = validate_state_names(clean)
        if why:
            raise XpsStoreError(why)
        kept = {r.name for r in clean}
        lost = {n: k for n, k in self.state_name_usage().items() if n not in kept}
        if lost:
            names = ", ".join(f"'{n}' ({k} component{'s' if k != 1 else ''})" for n, k in sorted(lost.items()))
            raise XpsStoreError(f"Still given to fit components: {names}. Give them another name first, then remove it.")
        with self.catalog.lock:
            self._con.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_state_names', ?)", [json.dumps([r.to_dict() for r in clean])]
            )
        return clean

    # ---- chemical-state colours (round 1122g): one colour per state name in the project (``core.xps.state_colors``)

    def stored_state_colors(self) -> dict[str, str]:
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_state_colors'").fetchone()
        if not row or not row[0]:
            return {}
        try:
            return clean_colors(json.loads(row[0]))
        except ValueError:
            logger.warning("Unreadable XPS chemical-state colours in the project; the default palette is used.")
            return {}

    def state_color_map(self, names: list[str] | None = None) -> dict[str, str]:
        """``{state name: '#RRGGBB'}`` for ``names`` (default: every name of the library): the colour picked by the user, else the
        default palette by the name's place in the library, so a state has the same colour in every sample and in Compare."""
        library = unique_names(self.list_state_names())
        return state_colors(library if names is None else names, self.stored_state_colors(), library)

    def set_state_color(self, name: str, color: str | None) -> dict[str, str]:
        """Store one state's colour (``None`` = back to the default palette); returns the stored colours."""
        key = " ".join(str(name or "").split())
        if not key:
            raise XpsStoreError("A colour needs a chemical-state name.")
        stored = self.stored_state_colors()
        if color is None or not str(color).strip():
            stored.pop(key, None)
        else:
            c = clean_color(color)
            if c is None:
                raise XpsStoreError(f"'{color}' is not a colour (#RRGGBB).")
            stored[key] = c
        with self.catalog.lock:
            self._con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_state_colors', ?)", [json.dumps(stored)])
        return stored

    def state_suggestions(self, entry_id: str, key: str, cid: str) -> list[StateSuggestion]:
        """Library names whose energy for this region's line is within 0.5 eV of the component's centre on the CALIBRATED axis
        (``core.xps.states.suggest_states``); none for an unknown component."""
        comp = self.fit_model(entry_id, key).by_id(cid)
        if comp is None:
            return []
        shift = self.fit_axis(entry_id)[0]
        line = component_line(comp, self.region_line(entry_id, key))  # round 1122f: the component's own line
        dbl = self.line_doublet(line)
        return suggest_states(line, comp.center + shift, self.list_state_names(),
                              splitting_eV=dbl.splitting_eV if dbl is not None else None)  # fmt: skip

    def set_component_state(self, entry_id: str, key: str, cid: str, state: str | None) -> XpsAcquisition:
        """Give a component (single peak or doublet) a chemical-state name of the project's list, or none. A label only: the fit
        stays current."""
        name = clean_state_name(state) or None
        if name is not None and name not in {s.name for s in self.list_state_names()}:
            raise XpsStoreError(f"'{name}' is not in the chemical-state list: add it there first (Chemical states…).")
        rec = dict(self._fit_record(entry_id, key))
        model = FitModel.from_dict(rec.get("model"))
        comp = model.by_id(cid)
        if comp is None:
            raise XpsStoreError("That component no longer exists.")
        comp.state = name
        # round 1122g (B b): the component moves to the state's line (and takes that line's doublet), unless its Line was set by hand
        target = self.state_line(entry_id, key, comp, name) if name is not None and not comp.line_by_hand else None
        region = self.region_line(entry_id, key)
        if target is not None and line_base(component_line(comp, region)) != target:
            try:
                moved = comp.apply_line(target, self.line_doublet(target), region)
            except FitError as exc:
                raise XpsStoreError(str(exc)) from exc
            model.components = [moved if c.cid == cid else c for c in model.components]
            rec["model"] = model.to_dict()
            return self._write_fit(entry_id, key, rec)  # the components changed: the stored result shows as outdated
        rec["model"] = model.to_dict()
        if isinstance(rec.get("result"), dict):  # the stored result carries the label too (same components)
            res_model = FitModel.from_dict(rec["result"].get("model"))
            for c in res_model.components:
                if c.cid == cid:
                    c.state = name
            rec["result"] = {**rec["result"], "model": res_model.to_dict()}
        return self._write_fit(entry_id, key, rec)

    # ---- quantification (Phase 14d): shares by chemical state inside a region, atomic % with the user's RSFs

    def list_sensitivity_factors(self) -> list[SensitivityFactor]:
        """The project's RSF table (empty until the user enters one: no value is assumed)."""
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_sensitivity_factors'").fetchone()
        if not row or not row[0]:
            return []
        try:
            raw = json.loads(row[0])
        except ValueError:
            logger.warning("Unreadable XPS sensitivity factors in the project; the table is shown empty.")
            return []
        if not isinstance(raw, list):
            return []
        return [r for r in (SensitivityFactor.from_dict(d) for d in raw) if r is not None]

    def save_sensitivity_factors(self, rows: list[SensitivityFactor]) -> list[SensitivityFactor]:
        clean = [SensitivityFactor(" ".join(r.line.split()), r.rsf, " ".join(r.source.split())) for r in rows]
        why = validate_sensitivity_factors(clean)
        if why:
            raise XpsStoreError(why)
        with self.catalog.lock:
            self._con.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_sensitivity_factors', ?)",
                [json.dumps([r.to_dict() for r in clean])],
            )
        return clean

    def _fitted_components(self, entry_id: str, key: str) -> tuple[list[Any], Any, dict[str, float], str | None] | None:
        """``(fitted components with the current names, area covariance, {cid: σ of the total area}, why outdated)`` of a region's
        stored fit, or None when it has no successful fit."""
        model, result, why = self.fit_status(entry_id, key)
        if result is None or not result.get("ok"):
            return None
        fitted = FitModel.from_dict(result.get("model"))
        # the names live on the stored model (a label edit updates both); the current model wins when it has the same components
        names = {c.cid: c.state for c in model.components}
        lines = {c.cid: c.line for c in model.components}  # round 1122f: the line is a label too (it does not change the fit)
        for c in fitted.components:
            c.state = names.get(c.cid, c.state)
            c.line = lines.get(c.cid, c.line)
        sigma = result.get("sigma") or {}
        area_sigma = {}
        for c in fitted.components:
            s = sigma.get(f"{c.cid}.area")
            if s is not None:
                area_sigma[c.cid] = float(s) * ((1.0 + c.ratio) if c.doublet else 1.0)
        return fitted.components, result.get("area_cov"), area_sigma, why

    def region_shares(self, entry_id: str, key: str, line: str | None = None) -> tuple[list[StateShare], str | None]:
        """The chemical-state shares of one region from its stored fit, and why there are none or they may be wrong (no fit, or an
        outdated one: the shares of the last fit are still given, flagged). Round 1122f: the shares of ONE line, adding up to 1 within
        it: ``line`` (default the region's line); the components of another line in the same window are never mixed in."""
        got = self._fitted_components(entry_id, key)
        if got is None:
            return [], "not fitted (step ③ Fit)"
        comps, cov, area_sigma, why = got
        region = self.region_line(entry_id, key)
        shares = state_shares(comps, cov, area_sigma, region, line_base(line or region))
        return shares, (f"outdated: {why}" if why else None)

    def region_fit_lines(self, entry_id: str, key: str) -> list[str]:
        """The lines of a region's fitted components (its own line first when it has components), round 1122f."""
        got = self._fitted_components(entry_id, key)
        return lines_of(got[0], self.region_line(entry_id, key)) if got is not None else []

    def nd_bounds(self, entry_id: str, key: str, reference: str | float | None = None, line: str | None = None) -> dict[str, float]:
        """The upper bounds of the states a fit template dropped from this region ("not detected", round 1122c), in the units the
        Chemical states chart plots: with ``reference`` ``None`` the share the state would have with that area (bound ÷ (fitted total
        + bound), a fraction); with a state label, bound ÷ that component's area; with a number (another line's area), bound ÷ it.
        A state whose bound cannot be expressed (no reference area) is left out. ``line`` (round 1122g): another line fitted inside this
        region's window (default: the region's own line)."""
        own = line_base(self.region_line(entry_id, key))
        region = line_base(line) if line else own
        nd = {k: d for k, d in self.not_detected(entry_id, key).items() if line_base(d.get("line") or own) == region}
        got = self._fitted_components(entry_id, key)
        if not nd or got is None:
            return {}
        comps = [c for c in got[0] if line_base(component_line(c, own)) == region]  # round 1122f: this line's components only
        total = sum(c.total_area for c in comps)
        if reference is None:
            den = None
        elif isinstance(reference, str):
            den = sum(c.total_area for c in comps if (c.state or c.name) == reference) or None
        else:
            den = float(reference) if reference and reference > 0 else None
        out = {}
        for state, d in nd.items():
            try:
                b = float(d.get("bound"))
            except (TypeError, ValueError):
                continue
            if not math.isfinite(b):
                continue
            if reference is None:
                if total + b > 0:
                    out[state] = b / (total + b)
            elif den:
                out[state] = b / den
        return out

    def region_ratios(
        self, entry_id: str, key: str, reference: str | float, line: str | None = None,
    ) -> tuple[list[StateRatio], str | None]:  # fmt: skip
        """Each chemical state's area ÷ ``reference`` (a state label of this region, or the area of another line), ±1σ (2026-11-21), and
        why there are none or they may be wrong (``core.xps.quant.state_ratios``). ``line`` (round 1122g): the components of another
        line fitted in this region's window (default: the region's own line)."""
        got = self._fitted_components(entry_id, key)
        if got is None:
            return [], "not fitted (step ③ Fit)"
        comps, cov, area_sigma, why = got
        region = self.region_line(entry_id, key)
        ratios = state_ratios(comps, reference, cov, area_sigma, region, line_base(line or region))  # round 1122f: this line only
        if not ratios:
            return [], (f"no component named {reference}" if isinstance(reference, str) else "the reference line has no positive area")
        return ratios, (f"outdated: {why}" if why else None)

    def line_area(self, entry_id: str, line: str, pe: float | None = None) -> tuple[float | None, str | None]:
        """The area (data − background over the background range) of a sample's ``line`` (the copy in use), as in Quantify, and why
        there is none (no such region, no background). With ``pe`` (2026-11-22) the copy at that pass energy, else none: areas
        measured at different pass energies are never compared."""
        entry = self.require_entry(entry_id)
        regs = self.sample_regions(entry_id, self.main_scope(entry_id))
        regions = chosen_regions(regs, entry.region_choice)
        region = regions.get(line) or next((r for k, r in regions.items() if k.split(" (")[0] == line), None)
        if region is not None and pe is not None and not same_pe(region.pass_energy_eV, pe):
            copies = [r for r in regs if r.line.split(" (")[0] == line.split(" (")[0]]
            region = copy_at_pe(copies, pe)
            if region is None:
                return None, f"no {line} at PE {pe:g} eV (areas at different pass energies are not compared)"
        if region is None or region.is_survey:
            return None, f"no {line} region"
        try:
            e, y, _bg = self.subtracted(entry_id, region.key)
        except XpsStoreError as exc:
            return None, f"{line}: {exc}"
        area = integrated_area(e, y)
        return (area, None) if math.isfinite(area) and area > 0 else (None, f"{line} has no positive area")

    def quantify(self, entry_id: str) -> dict[str, Any]:
        """The sample's quantification: one row per line in use (survey left out) with its area (data − background, integrated
        over the background range), RSF, atomic % and chemical-state shares; and one row per chemical state with its share of the
        line and atomic %. Plain dicts, for the UI and for Compare (14f).

        Atomic % (design section 8) needs an RSF for EVERY INCLUDED line that has an area, all measured at ONE pass energy;
        otherwise none is given and ``atomic_blocked`` says why (no RSF is ever assumed). A line the user excluded
        (``set_line_included``) takes no part: atomic % is normalised over the included lines (``excluded_lines`` names the others)."""
        entry = self.require_entry(entry_id)
        excluded = set(self.excluded_lines(entry_id))
        rsf = {r.line.casefold(): r for r in self.list_sensitivity_factors()}
        lines = []
        regs = self.sample_regions(entry_id, self.main_scope(entry_id))
        n_copies = {line: len(copies) for line, copies in line_groups(regs).items()}
        chosen = {k: r for k, r in chosen_regions(regs, entry.region_choice).items() if not r.is_survey}
        for line, region in chosen.items():
            row: dict[str, Any] = {
                "line": line, "key": region.key, "source": region.source, "pass_energy": region.pass_energy_eV, "area": None,
                "note": None, "included": line not in excluded, "copy": region.source_text, "copies": n_copies.get(line, 1),
            }  # fmt: skip
            try:
                e, y, _bg = self.subtracted(entry_id, region.key)
                row["area"] = integrated_area(e, y)
            except XpsStoreError as exc:
                row["note"] = str(exc)
            f = rsf.get(line.casefold())
            row["rsf"], row["rsf_source"] = (f.rsf, f.source) if f else (None, None)
            shares, status = self.region_shares(entry_id, region.key)
            row["shares"], row["fit_status"] = [s.to_dict() for s in shares], status
            lines.append(row)
            lines.extend(self._other_line_rows(entry_id, row, rsf, excluded, {line_base(k) for k in chosen}))
        pct, blocked, missing = atomic_rule(lines)
        for r in lines:
            r["atomic_pct"] = pct.get(r["line"])
        species = []
        for r in lines:
            for s in r["shares"]:
                at = None if r["atomic_pct"] is None else r["atomic_pct"] * s["fraction"]
                at_sigma = None if (at is None or s["sigma"] is None) else r["atomic_pct"] * s["sigma"]
                species.append({
                    "line": r["line"], "state": s["state"], "named": s["named"], "fraction": s["fraction"], "sigma": s["sigma"],
                    "atomic_pct": at, "atomic_pct_sigma": at_sigma, "fit_status": r["fit_status"],
                })  # fmt: skip
        used = [r["line"] for r in lines if r["atomic_pct"] is not None]
        return {
            "lines": lines, "species": species, "atomic_lines": used, "lines_without_rsf": missing, "atomic_blocked": blocked,
            "excluded_lines": [r["line"] for r in lines if not r["included"]],
        }  # fmt: skip

    def _other_line_rows(
        self, entry_id: str, row: dict[str, Any], rsf: dict[str, Any], excluded: set[str], measured: set[str],
    ) -> list[dict[str, Any]]:  # fmt: skip
        """Round 1122f: a window holding the components of several lines (V 2p in the O 1s window) is split by the fit: each line's
        area = the window's area × that line's part of the fitted total, and each line gets its own row with its own shares. The
        region's row keeps its line's part. A line with its own measured region is listed (from this window) but not included in
        atomic % (its own region is used)."""
        got = self._fitted_components(entry_id, row["key"])
        region_line = row["line"]
        if got is None:
            return []
        comps, cov, area_sigma, why = got
        split = line_split(comps, region_line)
        if len(split) < 2:
            return []
        own = line_base(region_line)
        full = row["area"]
        if full is not None:
            row["area"] = full * split.get(own, 0.0)
        row["note"] = f"area split by the fit: {100 * split.get(own, 0.0):.1f} % of the window is {own}" + (
            f"; {row['note']}" if row["note"] else "")
        row["split"] = split.get(own, 0.0)
        out = []
        for ln, frac in split.items():
            if ln == own:
                continue
            dup = line_base(ln) in measured
            label = f"{ln} (in {own} window)" if dup else ln
            f = rsf.get(ln.casefold())
            shares = state_shares(comps, cov, area_sigma, region_line, ln)
            out.append({
                "line": label, "key": row["key"], "source": row["source"], "pass_energy": row["pass_energy"],
                "area": None if full is None else full * frac, "split": frac, "window_of": own,
                "note": (f"from the {own} window: {100 * frac:.1f} % of its fitted area"
                         + (f"; {ln} has its own region, which is used in atomic %" if dup else "")),
                "included": (not dup) and label not in excluded, "copy": row["copy"], "copies": 1,
                "rsf": f.rsf if f else None, "rsf_source": f.source if f else None,
                "shares": [s.to_dict() for s in shares], "fit_status": f"outdated: {why}" if why else None,
            })  # fmt: skip
        return out

    # ---- depth profiles (Phase 14e): every cycle of a .pro is stored (14a); cycle 0 is the template of the guided steps

    def profile_file(self, entry_id: str) -> XpsAcquisition | None:
        """The depth-profile file of a sample entry (the first ``DEPTHPRO`` member; a second one stays a member, listed in Edit info),
        or ``None``."""
        return next((m for m in self.members(entry_id) if m.file_type == PHI_DEPTH_PROFILE), None)

    def is_profile(self, entry_id: str) -> bool:
        """The sample entry holds a PHI depth-profile file (``FileType: DEPTHPRO``), sputtered or not."""
        return self.profile_file(entry_id) is not None

    def kind_label(self, entry_id: str) -> str:
        """``Surface-only`` / ``Sputtered`` / ``Surface + sputtered profile`` / ``Surface + profile (no sputtering)``."""
        return entry_kind_label([(m.file_type, m.meta.get("sputter_mode")) for m in self.members(entry_id)])

    def has_surface(self, entry_id: str) -> bool:
        """The sample entry holds at least one surface spectrum (``FileType: SPECTRUM``)."""
        return any(m.file_type != PHI_DEPTH_PROFILE for m in self.members(entry_id))

    def main_scope(self, entry_id: str) -> str:
        """``surface`` when the entry has surface spectra, else ``profile`` (a profile-only entry)."""
        return SCOPE_SURFACE if self.has_surface(entry_id) else SCOPE_PROFILE

    def scope_of(self, entry_id: str, key: str) -> str:
        """``profile`` for a region of the entry's depth-profile file, else ``surface``."""
        prof = self.profile_file(entry_id)
        return SCOPE_PROFILE if (prof is not None and split_region_key(key)[0] == prof.acq_id) else SCOPE_SURFACE

    def template_cycle(self, entry_id: str) -> int:
        """The cycle the guided steps work on in the Depth profile view (a sample setting, default 0; clamped to the cycles)."""
        prof = self.profile_file(entry_id)
        if prof is None:
            return 0
        raw = self.require_entry(entry_id).sample_settings.get("template_cycle", 0)
        try:
            c = int(raw)
        except (TypeError, ValueError):
            c = 0
        return min(max(c, 0), int(prof.n_cycles) - 1)

    def set_template_cycle(self, entry_id: str, cycle: int) -> XpsAcquisition:
        prof = self.profile_file(entry_id)
        if prof is None:
            raise XpsStoreError(f"{entry_id} has no depth profile.")
        if not 0 <= int(cycle) < int(prof.n_cycles):
            raise XpsStoreError(f"The template cycle must be from 0 to {int(prof.n_cycles) - 1}.")
        return self.set_sample_setting(entry_id, "template_cycle", int(cycle) or None)

    def key_cycle(self, entry_id: str, key: str) -> int:
        """The cycle a region is shown and fitted on: the template cycle for a depth-profile region, else 0."""
        return self.template_cycle(entry_id) if self.scope_of(entry_id, key) == SCOPE_PROFILE else 0

    # ---- per-cycle calibration of a profile (answer 3 of the 14e review): "from cycle N use reference X"

    def calibration_rules(self, entry_id: str) -> list[tuple[int, Calibration]]:
        """The profile's rules ``(from cycle, calibration)``, sorted; cycles before the first rule use the sample's calibration."""
        raw = self.require_entry(entry_id).sample_settings.get("profile_calibration") or []
        out = []
        for r in raw if isinstance(raw, list) else []:
            try:
                out.append((int(r["from_cycle"]), Calibration.from_json(json.dumps(r["calibration"]))))
            except (KeyError, TypeError, ValueError):
                continue
        return sorted(out, key=lambda t: t[0])

    def set_calibration_rules(self, entry_id: str, rules: list[tuple[int, Calibration]]) -> XpsAcquisition:
        """Store the per-cycle rules (validated: cycles 1 … n − 1, one rule per cycle)."""
        prof = self.profile_file(entry_id)
        if prof is None:
            raise XpsStoreError(f"{entry_id} has no depth profile.")
        seen = set()
        for c, _cal in rules:
            if not 1 <= int(c) < int(prof.n_cycles):
                raise XpsStoreError(f"A rule starts at cycle 1 to {int(prof.n_cycles) - 1} (cycle 0 uses the sample's calibration).")
            if c in seen:
                raise XpsStoreError(f"Two rules start at cycle {c}.")
            seen.add(c)
        payload = [{"from_cycle": int(c), "calibration": json.loads(cal.to_json())} for c, cal in sorted(rules, key=lambda t: t[0])]
        return self.set_sample_setting(entry_id, "profile_calibration", payload or None)

    def cycle_calibration(self, entry_id: str, cycle: int) -> Calibration:
        """The calibration that applies to one cycle of the profile: the last rule starting at or before it, else the sample's."""
        use = self.require_entry(entry_id).calibration
        for c, cal in self.calibration_rules(entry_id):
            if c <= cycle:
                use = cal
        return use

    def calibration_label(self, cal: Calibration) -> str:
        """``C 1s → 284.8 eV`` / ``preset “S 2p3/2 (LPSCl)” → 161.6 eV`` / ``none`` (for plots and tables)."""
        if cal.reference == "none":
            return "none (as measured)"
        if cal.reference == "c1s":
            return f"C 1s → {cal.reference_eV if cal.reference_eV is not None else 284.8:g} eV"
        if cal.reference == "preset":
            return f"preset “{cal.preset_name}” → {cal.reference_eV:g} eV" if cal.reference_eV is not None else "preset"
        if cal.reference == "internal":
            return f"internal peak → {cal.reference_eV:g} eV" if cal.reference_eV is not None else "internal peak"
        return f"shift {cal.manual_shift_eV or 0:+g} eV"

    def region_calibration(self, entry_id: str, key: str) -> CalibrationResult:
        """The calibration shift that applies to the region shown: the profile's (template cycle, its rule) for a profile region,
        else the sample's calibration on the surface spectra."""
        if self.scope_of(entry_id, key) == SCOPE_PROFILE:
            c = self.template_cycle(entry_id)
            return self.calibration_result(entry_id, c, self.cycle_calibration(entry_id, c), scope=SCOPE_PROFILE)
        return self.calibration_result(entry_id)

    def profile_info(self, entry_id: str) -> dict[str, Any]:
        """What the header says about the series: cycles, the decoded times per cycle (UNVERIFIED, ``None`` when the table does not
        give one time per cycle or the series was not sputtered), the tick labels of the "Sputter cycle" axis, the ion source
        exactly as written, ``SputterMode``, sputtered or not, and the monatomic Ar⁺ note (sputtered series only)."""
        prof = self.profile_file(entry_id)
        if prof is None:
            raise XpsStoreError(f"{entry_id} has no depth profile.")
        mode = prof.meta.get("sputter_mode")
        tables = prof.meta.get("tables") or {}
        times = cycle_times({k: np.asarray(v, dtype=float) for k, v in tables.items()}, mode)
        info = sputter_info(prof.meta.get("header") or {})
        sputtered = prof.sample_kind == SPUTTERED
        return {
            "profile_id": prof.acq_id, "file_number": prof.file_number, "template_cycle": self.template_cycle(entry_id),
            "n_cycles": int(prof.n_cycles), "times_s": times, "tick_labels": cycle_tick_labels(int(prof.n_cycles), times),
            "source_text": info.source_text, "sputter_mode": mode, "sputtered": sputtered, "kind_label": prof.sample_kind_label,
            "note": profile_note(info, sputtered),
        }  # fmt: skip

    def cycle_calibrations(self, entry_id: str) -> list[CalibrationResult]:
        """The sample's calibration computed on EACH cycle (design section 5: one shift per cycle; neutralisation can drift). A cycle
        whose reference cannot be measured keeps no shift and says why; it is never interpolated."""
        prof = self.profile_file(entry_id)
        n = int(prof.n_cycles) if prof is not None else 1
        return [self.calibration_result(entry_id, c, self.cycle_calibration(entry_id, c), scope=SCOPE_PROFILE) for c in range(n)]

    def profile_areas(self, entry_id: str) -> dict[str, Any]:
        """Per line in use (survey left out): the area of every cycle (data − the region's background, computed on that cycle,
        integrated over the background range), the areas relative to cycle 0, and the atomic % of every cycle under the rule of
        :func:`atomic_rule` (the same RSFs, pass-energy and Include settings as step ④)."""
        entry = self.require_entry(entry_id)
        prof = self.profile_file(entry_id)
        if prof is None:
            raise XpsStoreError(f"{entry_id} has no depth profile.")
        n = int(prof.n_cycles)
        excluded = set(self.excluded_lines(entry_id))
        rsf = {r.line.casefold(): r for r in self.list_sensitivity_factors()}
        lines = []
        for line, region in chosen_regions(self.sample_regions(entry_id, SCOPE_PROFILE), entry.region_choice).items():
            if region.is_survey:
                continue
            areas: list[float | None] = []
            notes: list[str] = []
            for c in range(n):
                try:
                    e, y, _bg = self.subtracted(entry_id, region.key, c)
                    areas.append(integrated_area(e, y))
                except XpsStoreError as exc:
                    areas.append(None)
                    notes.append(f"cycle {c}: {exc}")
            f = rsf.get(line.casefold())
            lines.append({
                "line": line, "key": region.key, "pass_energy": region.pass_energy_eV, "areas": areas,
                "relative": relative_to_first(areas), "notes": notes, "included": line not in excluded,
                "rsf": f.rsf if f else None,
            })  # fmt: skip
        atomic: list[dict[str, float]] = []
        blocked: list[str | None] = []
        for c in range(n):
            rows = [{**r, "area": r["areas"][c]} for r in lines]
            pct, why, _missing = atomic_rule(rows)
            atomic.append(pct)
            blocked.append(why)
        for r in lines:
            r["atomic_pct"] = [atomic[c].get(r["line"]) for c in range(n)]
        first_block = next((b for b in blocked if b), None)
        return {"n_cycles": n, "lines": lines, "atomic_blocked": first_block}

    def _profile_fit_record(self, entry_id: str, key: str) -> dict[str, Any]:
        rec = (self.require_entry(entry_id).sample_settings.get("profile_fits") or {}).get(key)
        return rec if isinstance(rec, dict) else {}

    def _profile_context(self, entry_id: str, key: str) -> dict[str, Any]:
        """What a fit of every cycle depends on: the template (the region's fit model), the background, the FWHM limits, the
        weighting and the shift of every cycle."""
        return {
            "template_digest": self.fit_model(entry_id, key).digest(),
            "background": json.loads(self.background_spec(entry_id, key).to_json()), "limits": self.fit_limits().to_dict(),
            "weighting": WEIGHTING, "template_cycle": self.template_cycle(entry_id),
            "shifts": [round(r.shift_eV, 6) if r.ok else None for r in self.cycle_calibrations(entry_id)],
        }  # fmt: skip

    def fit_profile(self, entry_id: str, key: str) -> list[FitResult]:
        """Fit every cycle of one region with the region's fit model as the template (design 7.3, sequential first pass,
        ``core.xps.profile.fit_cycles``), weighted like step ③, and store the results with the sample (``meta.sample.profile_fits``).
        Raises when the region has no components yet (fit cycle 0 in step ③ first)."""
        if not self.is_profile(entry_id):
            raise XpsStoreError(f"{entry_id} is not a depth profile.")
        template = self.fit_model(entry_id, key)
        if not template.components:
            raise XpsStoreError(
                f"{self.region_line(entry_id, key) or key} has no components yet: fit cycle 0 in step ③ first; its components are "
                "the template for every cycle."
            )
        prof = self.profile_file(entry_id)
        if prof is None or self.scope_of(entry_id, key) != SCOPE_PROFILE:
            raise XpsStoreError(f"{self.region_line(entry_id, key) or key} is not a region of the depth profile.")
        n = int(prof.n_cycles)
        t0 = self.template_cycle(entry_id)
        cycles = []
        for c in range(n):
            try:
                cycles.append(self.fit_data(entry_id, key, c))
            except XpsStoreError as exc:
                raise XpsStoreError(f"Cycle {c}: {exc}") from exc
        results = fit_cycles(cycles, template, self.fit_limits(), start=t0)
        fits = dict(self.require_entry(entry_id).sample_settings.get("profile_fits") or {})
        fits[key] = {"context": self._profile_context(entry_id, key), "cycles": [r.to_dict() for r in results], "fitted_at": _now()}
        self.set_sample_setting(entry_id, "profile_fits", fits)
        return results

    def profile_fit_status(self, entry_id: str, key: str) -> tuple[list[dict[str, Any]], str | None]:
        """``(stored result of every cycle, why they are outdated or None)``; ``([], None)`` when the cycles were never fitted."""
        rec = self._profile_fit_record(entry_id, key)
        cycles = rec.get("cycles")
        if not isinstance(cycles, list) or not cycles:
            return [], None
        old, now = rec.get("context") or {}, self._profile_context(entry_id, key)
        why = None
        if old.get("template_digest") != now["template_digest"]:
            why = "the template (the fit of cycle 0) changed"
        elif old.get("background") != now["background"]:
            why = "the background changed"
        elif FitLimits.from_dict(old.get("limits")) != FitLimits.from_dict(now["limits"]) or old.get("weighting") != now["weighting"]:
            why = "the fit settings changed"
        elif old.get("template_cycle", 0) != now["template_cycle"]:
            why = "the template cycle changed"
        elif old.get("shifts") != now["shifts"]:
            why = "the calibration changed"
        return [c for c in cycles if isinstance(c, dict)], why

    def profile_shares(self, entry_id: str, key: str) -> dict[str, Any]:
        """The chemical-state shares of one region in every cycle, from the stored fits of every cycle (names from the template:
        a name given in step ③ applies to every cycle). ``{"states": [names], "cycles": [{state: (fraction, σ)} or None],
        "centres": [{component: centre on the calibrated axis of that cycle}], "not_significant": [[names]], "stale": why}``."""
        results, why = self.profile_fit_status(entry_id, key)
        names = {c.cid: c.state for c in self.fit_model(entry_id, key).components}
        shifts = [r.shift_eV if r.ok else 0.0 for r in self.cycle_calibrations(entry_id)] if results else []
        order: list[str] = []
        per_cycle: list[dict[str, tuple[float, float | None]] | None] = []
        centres: list[dict[str, float]] = []
        flagged: list[list[str]] = []
        for c, res in enumerate(results):
            if not res.get("ok"):
                per_cycle.append(None)
                centres.append({})
                flagged.append([])
                continue
            fitted = FitModel.from_dict(res.get("model"))
            for comp in fitted.components:
                comp.state = names.get(comp.cid, comp.state)
            sigma = res.get("sigma") or {}
            area_sigma = {
                comp.cid: float(sigma[f"{comp.cid}.area"]) * ((1.0 + comp.ratio) if comp.doublet else 1.0)
                for comp in fitted.components if f"{comp.cid}.area" in sigma
            }  # fmt: skip
            shares = state_shares(fitted.components, res.get("area_cov"), area_sigma)
            row = {}
            for s in shares:
                row[s.state] = (s.fraction, s.sigma)
                if s.state not in order:
                    order.append(s.state)
            per_cycle.append(row)
            shift = shifts[c] if c < len(shifts) else 0.0
            centres.append({comp.name: comp.center + shift for comp in fitted.components})
            not_sig = set(res.get("not_significant") or [])
            flagged.append([comp.name for comp in fitted.components if comp.cid in not_sig])
        return {"states": order, "cycles": per_cycle, "centres": centres, "not_significant": flagged, "stale": why}

    def excluded_lines(self, entry_id: str) -> list[str]:
        """The lines of a sample the user left out of atomic % (a sample setting; every line is included by default)."""
        raw = self.require_entry(entry_id).sample_settings.get("quant_excluded") or []
        return [str(x) for x in raw] if isinstance(raw, list) else []

    def set_line_included(self, entry_id: str, line: str, included: bool) -> XpsAcquisition:
        """Include a line in atomic % or leave it out (e.g. a weak Li 1s); the others are normalised without it."""
        lines = {r.line for r in self.sample_regions(entry_id) if not r.is_survey}
        if line not in lines:
            raise XpsStoreError(f"{line} is not a line of this sample.")
        excluded = [x for x in self.excluded_lines(entry_id) if x != line] + ([] if included else [line])
        return self.set_sample_setting(entry_id, "quant_excluded", excluded or None)

    # ---- the doublet table (project setting, like the calibration presets; design 7.2)

    def list_line_defaults(self) -> list[DoubletDefault]:
        """The project's doublet table, or the factory defaults when the project has none."""
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_line_defaults'").fetchone()
        if not row or not row[0]:
            return list(FACTORY_DEFAULTS)
        try:
            return [DoubletDefault.from_dict(d) for d in json.loads(row[0])]
        except (ValueError, TypeError):
            logger.warning("Unreadable XPS doublet table in the project; the factory defaults are used.")
            return list(FACTORY_DEFAULTS)

    def save_line_defaults(self, rows: list[DoubletDefault]) -> list[DoubletDefault]:
        """Store the doublet table (validated; line names unique). Fits already stored keep their own values."""
        seen: set[str] = set()
        for d in rows:
            why = validate_doublet(d)
            if why:
                raise XpsStoreError(why)
            if d.line.casefold() in seen:
                raise XpsStoreError(f"{d.line} is in the table twice.")
            seen.add(d.line.casefold())
        with self.catalog.lock:
            self._con.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_line_defaults', ?)", [json.dumps([d.to_dict() for d in rows])]
            )
        return rows

    # ---- round 1124: a doublet-table edit reaching the doublets that already exist

    @staticmethod
    def changed_doublet_lines(old: list[DoubletDefault], new: list[DoubletDefault]) -> list[DoubletDefault]:
        """The rows of ``new`` whose values (splitting, bounds, ratio, FWHM policy, broader-partner limit) differ from the same line's
        row in ``old`` (a line new to the table is not a change: no doublet follows it yet)."""
        before = {line_base(d.line).casefold(): d for d in old}
        out = []
        for d in new:
            o = before.get(line_base(d.line).casefold())
            if o is not None and {**o.to_dict(), "source": ""} != {**d.to_dict(), "source": ""}:
                out.append(d)
        return out

    def _doublet_users(self, line: str, entry_id: str | None) -> list[tuple[str, str, str]]:
        """``(sample, region key, component id)`` of the doublet components on ``line`` that follow the table: all samples, or only
        ``entry_id``. A doublet whose splitting was fixed from another fit, or one set to singlet by hand, does not follow it."""
        out = []
        for entry in self.list_acquisitions():
            if entry_id is not None and entry.acq_id != entry_id:
                continue
            for key in (entry.sample_settings.get("fits") or {}):
                try:
                    region = self.region_line(entry.acq_id, key)
                    model = self.fit_model(entry.acq_id, key)
                except XpsStoreError:
                    continue
                for c in model.components:
                    if c.doublet and c.splitting_source is None and c.peak_kind != "singlet" and same_line(component_line(c, region), line):
                        out.append((entry.acq_id, key, c.cid))
        return out

    def doublet_update_plan(self, changed: list[DoubletDefault], entry_id: str) -> list[dict[str, Any]]:
        """For each changed row: ``{"line", "this" (doublets of ``entry_id``), "all" (of every sample)}``; rows nobody uses are left out."""
        plan = []
        for d in changed:
            n_all = len(self._doublet_users(d.line, None))
            if n_all:
                plan.append({"line": d.line, "this": len(self._doublet_users(d.line, entry_id)), "all": n_all})
        return plan

    def apply_doublet_update(self, lines: list[str], entry_id: str, all_samples: bool) -> int:
        """Give the existing doublets of ``lines`` the doublet table's values now stored (this sample, or every sample). Their fits are
        marked outdated (a stored result stays until the next Fit). Returns the number of doublets changed."""
        done = 0
        for line in lines:
            row = self.line_doublet(line)
            if row is None:
                continue
            by_region: dict[tuple[str, str], set[str]] = {}
            for aid, key, cid in self._doublet_users(line, None if all_samples else entry_id):
                by_region.setdefault((aid, key), set()).add(cid)
            for (aid, key), cids in by_region.items():
                model = self.fit_model(aid, key)
                model = FitModel([c.apply_doublet(row) if c.cid in cids else c for c in model.components])
                self.set_fit_model(aid, key, model)
                done += len(cids)
        return done

    def reset_line_defaults(self) -> list[DoubletDefault]:
        with self.catalog.lock:
            self._con.execute("DELETE FROM app_meta WHERE key = 'xps_line_defaults'")
        return list(FACTORY_DEFAULTS)

    def regroup_plan(self) -> RegroupPlan:
        """The merges :meth:`regroup_entries` would make: sample entries sharing a batch and name (a depth profile and the surface
        spectra of one position imported separately), and the groups left alone because their values contradict each other."""
        return plan_regroup(
            RegroupItem(e.acq_id, e.batch, e.name, e.experiment_id, e.state, e.potential_V, e.composition)
            for e in self.list_acquisitions()
        )

    def regroup_entries(self, plan: RegroupPlan | None = None) -> RegroupPlan:
        """Merge the entries of ``plan`` (default: :meth:`regroup_plan`): each absorbed entry and its files become files of the target,
        which keeps its own settings and takes the values it lacked (experiment link, state, potential, composition), the absorbed
        entry's backgrounds / fits / region choices (the target's win on a clash) and its calibration when the target has none. The
        absorbed entry's named analyses are kept, renamed “<name> (from <entry>)” (2026-11-21; the target's active and ★ primary
        analyses do not change). The points and files are never changed; :meth:`detach_file` undoes one merge."""
        if self.analysis is not None:
            raise XpsStoreError("Regrouping is done on the samples themselves, not on a view of one analysis.")
        plan = plan or self.regroup_plan()
        for step in plan.steps:
            target = self.require_entry(step.target)
            sample = dict(target.sample_settings)
            cal = target.calibration
            for aid in step.absorbed:
                old = self.require_entry(aid)
                sample, adopted = an.adopt(sample, old.sample_settings, _cal_dict(old.calibration_json), old.name)
                logger.info("XPS regroup: analyses of %s kept in %s as %s", aid, step.target, ", ".join(adopted))
                for k, v in old.sample_settings.items():
                    if k == "analyses":
                        continue  # adopted above, renamed
                    if isinstance(v, dict) and isinstance(sample.get(k), dict):
                        sample[k] = {**v, **sample[k]}
                    elif k not in sample:
                        sample[k] = v
                if cal.reference == "none" and old.calibration.reference != "none":
                    cal = old.calibration
            meta = {**target.meta, "sample": sample}

            def _do(step: RegroupStep = step, meta: dict[str, Any] = meta, cal: Calibration = cal) -> None:
                now = _now()
                for aid in step.absorbed:  # the entry's own row and the files that had joined it
                    self._con.execute(
                        "UPDATE xps_acquisitions SET sample_id = ?, calibration_json = ?, updated_at = ? WHERE coalesce(sample_id, acq_id) = ?",
                        [step.target, Calibration().to_json(), now, aid],
                    )
                self._con.execute(
                    "UPDATE xps_acquisitions SET meta_json = ?, calibration_json = ?, updated_at = ? WHERE acq_id = ?",
                    [json.dumps(meta, default=str), cal.to_json(), now, step.target],
                )

            self._tx(_do)
            if step.fill:
                self.update_acquisition(step.target, **step.fill)
            logger.info("XPS regroup: %s absorbed into %s", ", ".join(step.absorbed), step.target)
        return plan

    def detach_file(self, acq_id: str) -> XpsAcquisition:
        """Make a file that is not the first of its sample an entry of its own (two samples grouped by mistake). It keeps the batch /
        name / state values stored when it was imported, with no calibration; its regions leave the old entry."""
        if self.analysis is not None:
            raise XpsStoreError("Detach a file from the sample itself, not from a view of one analysis.")
        acq = self.require(acq_id)
        if acq.is_entry:
            raise XpsStoreError(f"{acq_id} is the sample entry itself; detach its other files instead.")
        entry = self.require(acq.entry_id)
        prefix = f"{acq_id}:"
        # the old entry forgets the file's regions: choices, backgrounds, fits and a calibration reference that pointed at them
        sample = dict(entry.meta.get("sample") or {})
        for name in ("region_choice", "backgrounds", "fits"):
            kept = {k: v for k, v in (sample.get(name) or {}).items() if not (isinstance(v, str) and v.startswith(prefix))}
            sample[name] = {k: v for k, v in kept.items() if not k.startswith(prefix)}
        meta = {**entry.meta, "sample": sample}
        cal = entry.calibration
        if cal.region_key is not None and cal.region_key.startswith(prefix):
            cal = replace(cal, region_key=None)

        def _do() -> None:
            self._con.execute(
                "UPDATE xps_acquisitions SET sample_id = acq_id, calibration_json = ?, updated_at = ? WHERE acq_id = ?",
                [Calibration().to_json(), _now(), acq_id],
            )
            self._con.execute(
                "UPDATE xps_acquisitions SET meta_json = ?, calibration_json = ?, updated_at = ? WHERE acq_id = ?",
                [json.dumps(meta), cal.to_json(), _now(), entry.acq_id],
            )

        self._tx(_do)
        return self.require(acq_id)

    # ------------------------------------------------------------------------------------------------------------ read

    def get(self, acq_id: str) -> XpsAcquisition | None:
        with self.catalog.lock:
            row = self._con.execute(f"SELECT {_SELECT} FROM xps_acquisitions WHERE acq_id = ?", [acq_id]).fetchone()
        return self._acq(row) if row else None

    def require(self, acq_id: str) -> XpsAcquisition:
        acq = self.get(acq_id)
        if acq is None:
            raise XpsStoreError(f"XPS acquisition {acq_id} no longer exists.")
        return acq

    def require_entry(self, acq_id: str) -> XpsAcquisition:
        """The sample entry ``acq_id``; a file that belongs to another entry is refused (sample values live on the entry)."""
        acq = self.require(acq_id)
        if not acq.is_entry:
            raise XpsStoreError(f"{acq_id} is a file of the sample {acq.entry_id}; change the sample entry instead.")
        return acq

    def find_entry(self, batch: str | None, name: str | None) -> XpsAcquisition | None:
        """The sample entry with this batch and name (case and spacing ignored), or ``None``. Surface spectra and a depth profile of
        one position are ONE entry (answer 1 of the 14e review), shown in two views."""
        key = group_key(batch, name)
        return next((e for e in self.list_acquisitions() if group_key(e.batch, e.name) == key), None)

    def members(self, entry_id: str) -> list[XpsAcquisition]:
        """Every file of a sample entry: the entry's own file first, then import (id) order."""
        with self.catalog.lock:
            rows = self._con.execute(
                f"SELECT {_SELECT} FROM xps_acquisitions WHERE coalesce(sample_id, acq_id) = ? ORDER BY (acq_id <> ?), acq_id",
                [entry_id, entry_id],
            ).fetchall()
        return [self._acq(r) for r in rows]

    def sample_regions(self, entry_id: str, scope: str | None = None) -> list[SampleRegion]:
        """Every region of every file of a sample: the survey(s) first, then file order (``core.xps.samples.order_regions``). With
        ``scope`` only the surface spectra (``surface``) or only the depth-profile file (``profile``)."""
        out: list[SampleRegion] = []
        members = self.members(entry_id)
        prof = next((m for m in members if m.file_type == PHI_DEPTH_PROFILE), None)
        for order, m in enumerate(members):
            if scope == SCOPE_PROFILE and (prof is None or m.acq_id != prof.acq_id):
                continue
            if scope == SCOPE_SURFACE and m.file_type == PHI_DEPTH_PROFILE:
                continue
            source = m.file_number or m.acq_id
            for r in self.regions(m.acq_id):
                out.append(
                    SampleRegion(
                        region_key(m.acq_id, r.region_index), m.acq_id, r.region_index, r.name, r.atomic_number, r.n_points,
                        r.start_eV, r.step_eV, r.pass_energy_eV, source, m.source_filename, order,
                    )
                )  # fmt: skip
        return order_regions(out)

    def acquisition_details(self, entry_id: str) -> list[dict[str, Any]]:
        """One row per file and region of a sample (2026-11-21, third round: "Acquisition details"): file number and name, region,
        line, pass energy, energy step, points, binding-energy range, the date of the file (the PHI header has no time of day) and
        whether the region is the copy in use. Sweeps and dwell time are NOT decoded (design section 1.2): ``sweeps_raw`` is the
        header field that is probably the sweep count (``SpectralRegDef2`` field 3), shown as unconfirmed and never used."""
        entry = self.require_entry(entry_id)
        in_use = {r.key for r in chosen_regions(self.sample_regions(entry_id), entry.region_choice).values()}
        out: list[dict[str, Any]] = []
        for m in self.members(entry_id):
            for r in self.regions(m.acq_id):
                key = region_key(m.acq_id, r.region_index)
                end = r.start_eV + r.step_eV * (r.n_points - 1)
                def2 = r.raw_fields.get("def2") if isinstance(r.raw_fields, dict) else None
                sweeps = def2[1] if isinstance(def2, list) and len(def2) > 1 else None
                out.append({
                    "key": key, "file": m.file_number or m.acq_id, "filename": m.source_filename or "", "region": r.label,
                    "line": region_line(r.name, r.atomic_number).label, "pass_energy": r.pass_energy_eV, "step": abs(r.step_eV),
                    "points": r.n_points, "be_hi": max(r.start_eV, end), "be_lo": min(r.start_eV, end), "date": m.acquired_date,
                    "time": None, "sweeps_raw": None if sweeps in (None, "") else str(sweeps), "in_use": key in in_use,
                    "profile": m.file_type == PHI_DEPTH_PROFILE,
                })  # fmt: skip
        return out

    def key_data(self, key: str, cycle_index: int = 0) -> tuple[np.ndarray, np.ndarray]:
        """``(binding energy as stored, counts per second)`` of the region ``XPS-0003:2``."""
        acq_id, idx = split_region_key(key)
        return self.region_data(acq_id, idx, cycle_index)

    def entry_summaries(self) -> dict[str, dict[str, Any]]:
        """For the Library, in two queries: ``{entry id: {"files": [file number or id, ...], "filenames": [...], "regions": [(name,
        atomic number), ...]}}`` over every file of each entry."""
        with self.catalog.lock:
            files = self._con.execute(
                "SELECT coalesce(sample_id, acq_id), acq_id, source_filename, json_extract_string(meta_json, '$.header.FileDesc'), "
                "file_type, json_extract_string(meta_json, '$.sputter_mode') FROM xps_acquisitions ORDER BY acq_id"
            ).fetchall()
            regs = self._con.execute(
                "SELECT coalesce(a.sample_id, a.acq_id), r.name, r.atomic_number FROM xps_regions r "
                "JOIN xps_acquisitions a USING (acq_id) ORDER BY a.acq_id, r.region_index"
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        kinds: dict[str, list[tuple[str, str | None]]] = {}
        for entry, acq_id, filename, desc, ftype, mode in files:
            d = out.setdefault(entry, {"files": [], "filenames": [], "regions": []})
            d["files"].append(file_number(filename, desc) or acq_id)
            d["filenames"].append(filename or acq_id)
            kinds.setdefault(entry, []).append((ftype, mode))
        for entry, ks in kinds.items():
            out[entry]["kind_label"] = entry_kind_label(ks)
        for entry, name, z in regs:
            out.setdefault(entry, {"files": [], "filenames": [], "regions": []})["regions"].append((name, z))
        return out

    def list_files(self) -> list[XpsAcquisition]:
        """Every stored file (entries and the files that joined them), in id order."""
        with self.catalog.lock:
            rows = self._con.execute(f"SELECT {_SELECT} FROM xps_acquisitions ORDER BY acq_id").fetchall()
        return [self._acq(r) for r in rows]

    def list_acquisitions(self, experiment_id: str | None = None, batch: str | None = None) -> list[XpsAcquisition]:
        """Sample entries in batch / date / name order; ``batch=""`` selects the ones without a batch."""
        where, params = [ENTRY_SQL], []
        if experiment_id:
            where.append("experiment_id = ?")
            params.append(experiment_id)
        if batch is not None:
            where.append("coalesce(batch, '') = ?")
            params.append(batch)
        sql = f"SELECT {_SELECT} FROM xps_acquisitions" + (" WHERE " + " AND ".join(where) if where else "")
        with self.catalog.lock:
            rows = self._con.execute(
                sql + " ORDER BY coalesce(batch, ''), coalesce(acquired_date, ''), name, acq_id", params
            ).fetchall()
        return [self._acq(r) for r in rows]

    def find_by_hash(self, file_hash: str) -> list[XpsAcquisition]:
        with self.catalog.lock:
            rows = self._con.execute(f"SELECT {_SELECT} FROM xps_acquisitions WHERE file_hash = ?", [file_hash]).fetchall()
        return [self._acq(r) for r in rows]

    def file_bytes(self, acq_id: str) -> bytes | None:
        with self.catalog.lock:
            row = self._con.execute("SELECT file_blob FROM xps_acquisitions WHERE acq_id = ?", [acq_id]).fetchone()
        return bytes(row[0]) if row and row[0] is not None else None

    def regions(self, acq_id: str) -> list[XpsRegionRow]:
        with self.catalog.lock:
            rows = self._con.execute(
                "SELECT acq_id, region_index, name, atomic_number, n_points, start_eV, step_eV, pass_energy_eV, raw_fields_json "
                "FROM xps_regions WHERE acq_id = ? ORDER BY region_index",
                [acq_id],
            ).fetchall()
        labels = region_labels([r[2] for r in rows], [r[3] for r in rows])
        out = []
        for r, label in zip(rows, labels, strict=True):
            try:
                raw = json.loads(r[8]) if r[8] else {}
            except ValueError:
                raw = {}
            out.append(XpsRegionRow(r[0], int(r[1]), r[2], r[3], int(r[4]), float(r[5]), float(r[6]), r[7], raw, label))
        return out

    def region_data(self, acq_id: str, region_index: int, cycle_index: int = 0) -> tuple[np.ndarray, np.ndarray]:
        """``(binding energy as stored, counts per second)`` of one region and cycle, full resolution."""
        with self.catalog.lock:
            rows = self._con.execute(
                "SELECT be_eV, intensity_cps FROM xps_points WHERE acq_id = ? AND region_index = ? AND cycle_index = ? "
                "ORDER BY point_index",
                [acq_id, region_index, cycle_index],
            ).fetchnumpy()
        if rows["be_eV"].size == 0:
            raise XpsStoreError(f"Region {region_index} (cycle {cycle_index}) of {acq_id} has no data points.")
        return np.asarray(rows["be_eV"], dtype=float), np.asarray(rows["intensity_cps"], dtype=float)

    def calibration_result(
        self, acq_id: str, cycle_index: int = 0, cal: Calibration | None = None, scope: str | None = None
    ) -> CalibrationResult:
        """The shift of the stored calibration (or of ``cal``) of a sample entry, for one cycle. Regions are named by key; a peak region
        stored by index (a calibration made before v18) is a region of the entry's own file. For C 1s the copy in use counts.

        ``scope``: the regions the peak is measured in (``None`` = the entry's main scope: its surface spectra, or its profile when it
        has no spectra). In the profile scope a peak region of a surface file is replaced by the profile's region of the same line."""
        entry = self.require_entry(acq_id)
        use = cal if cal is not None else entry.calibration
        if use.region_key is None and use.region_index is not None:
            use = replace(use, region_key=region_key(entry.acq_id, use.region_index))
        scope = scope or self.main_scope(acq_id)
        regs = self.sample_regions(acq_id, scope)
        if scope == SCOPE_PROFILE and use.reference in ("internal", "preset") and use.region_key not in {r.key for r in regs}:
            line = next((r.line for r in self.sample_regions(acq_id) if r.key == use.region_key), use.preset_line)
            same = next((r.key for r in regs if line and r.line.split(" (")[0] == str(line).split(" (")[0]), None)
            use = replace(use, region_key=same)
        in_use = {r.key for r in chosen_regions(regs, entry.region_choice).values()}
        ordered = [r for r in regs if r.key in in_use] + [r for r in regs if r.key not in in_use]
        if use.reference == "c1s":
            needed = {r.key for r in ordered if r.line == "C 1s"}
        elif use.reference in ("internal", "preset"):
            needed = {use.region_key}
        else:
            needed = set()
        data = {r.key: self.key_data(r.key, cycle_index) for r in ordered if r.key in needed}
        return compute_shift(use, [(r.key, r.name, r.atomic_number) for r in ordered], data)

    def survey_labels(self, entry_id: str, key: str, shift_eV: float = 0.0) -> list[SurveyPeak]:
        """The peaks of a survey region with their labels (``core.xps.identify``), on the axis moved by ``shift_eV`` (the
        calibration): a peak inside one of the sample's narrow regions takes that region's line; others get tabulated candidates."""
        be, y = self.key_data(key)
        regs = [r for r in self.sample_regions(entry_id) if not r.is_survey]
        windows = [(r.line, min(r.start_eV, r.end_eV) + shift_eV, max(r.start_eV, r.end_eV) + shift_eV) for r in regs]
        elements = {e for r in regs if (e := region_line(r.name, r.atomic_number).element)}
        peaks = [(e + shift_eV, h) for e, h in find_survey_peaks(be, y)]
        found = identify_peaks(peaks, elements, regions=windows)
        return label_measured_lines(found, np.asarray(be, dtype=float) + shift_eV, y, windows, elements)

    def hover_info(self, entry_id: str, be_stored: np.ndarray) -> list[str]:
        """The identification hover of each point (``core.xps.identify.hover_candidates``): energies compared on the calibrated
        axis (the stored axis + the sample's calibration shift; as measured when the sample is not calibrated)."""
        shift = self.fit_axis(entry_id)[0]
        regs = [r for r in self.sample_regions(entry_id) if not r.is_survey]
        windows = [(r.line, min(r.start_eV, r.end_eV) + shift, max(r.start_eV, r.end_eV) + shift) for r in regs]
        elements = {e for r in regs if (e := region_line(r.name, r.atomic_number).element)}
        library = [(s.name, s.line, float(s.be_eV), s.source) for s in self.list_state_names() if s.be_eV is not None]
        return hover_candidates(np.asarray(be_stored, dtype=float) + shift, windows, library, elements)

    def composition_names(self) -> list[str]:
        """Compositions in use by experiments, XRD scans and XPS acquisitions (for the autocomplete)."""
        return self.catalog.composition_names()

    # ------------------------------------------------------------------------------------------------- project settings

    def check_sign_threshold(self) -> float:
        """The project's "check sign" threshold (V): a discharged sample with 0 < E < this value is flagged (default 0.2 V)."""
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_check_sign_below_V'").fetchone()
        try:
            v = float(row[0]) if row and row[0] not in (None, "") else CHECK_SIGN_BELOW_V
        except ValueError:
            v = CHECK_SIGN_BELOW_V
        return v if 0.0 < v <= CHECK_SIGN_MAX_V else CHECK_SIGN_BELOW_V

    def set_check_sign_threshold(self, value: float) -> float:
        """Store the "check sign" threshold (0 < value <= 5 V)."""
        try:
            v = float(value)
        except (TypeError, ValueError) as e:
            raise XpsStoreError("The check-sign threshold must be a number of volts.") from e
        if not (0.0 < v <= CHECK_SIGN_MAX_V):
            raise XpsStoreError(f"The check-sign threshold must be above 0 V and at most {CHECK_SIGN_MAX_V:g} V.")
        with self.catalog.lock:
            self._con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_check_sign_below_V', ?)", [str(v)])
        return v

    # ---- calibration presets (project setting: the user's own references with their sources)

    def list_presets(self) -> list[CalibrationPreset]:
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_calibration_presets'").fetchone()
        return presets_from_json(row[0] if row else None)

    def _write_presets(self, presets: list[CalibrationPreset]) -> None:
        with self.catalog.lock:
            self._con.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_calibration_presets', ?)", [presets_to_json(presets)]
            )

    def save_preset(
        self, name: str, line: str, reference_eV: float | None, source: str, preset_id: str | None = None
    ) -> CalibrationPreset:
        """Add a preset (or replace the one with ``preset_id``). Names are unique (case ignored). Raises ``XpsStoreError``."""
        try:
            preset = make_preset(name, line, reference_eV, source, preset_id)
        except PresetError as e:
            raise XpsStoreError(str(e)) from e
        presets = self.list_presets()
        if any(p.name.casefold() == preset.name.casefold() and p.preset_id != preset.preset_id for p in presets):
            raise XpsStoreError(f"A preset called '{preset.name}' already exists.")
        kept = [p for p in presets if p.preset_id != preset.preset_id]
        self._write_presets([*kept, preset])
        return preset

    def delete_preset(self, preset_id: str) -> bool:
        """Remove a preset. Calibrations already made from it keep their snapshot."""
        presets = self.list_presets()
        kept = [p for p in presets if p.preset_id != preset_id]
        if len(kept) == len(presets):
            return False
        self._write_presets(kept)
        return True

    def needs_sign_check(self, acq: XpsAcquisition) -> bool:
        return check_sign_hint(acq.state, acq.potential_V, self.check_sign_threshold())


__all__ = ["EDITABLE_FIELDS", "ENTRY_SQL", "XpsAcquisition", "XpsRegionRow", "XpsStore", "XpsStoreError"]
