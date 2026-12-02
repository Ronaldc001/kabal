"""CSV exports of DRT results and of the analysed spectrum (Phase 9b.1 item 6).

* ``drt_csv`` - columns ``tau_s, f_c_Hz, gamma_Ohm`` plus the sensitivity curves (gamma at lambda/10
  and lambda*10; these are *sensitivity* curves, not confidence intervals). A ``#`` header documents
  every parameter, the engine and its version, the KK threshold, the excluded points and the source
  file with its SHA-256.
* ``spectrum_csv`` - ``freq_Hz, Z'_Ohm, Z''_Ohm`` of the arrays the DRT actually used (after the
  optional KK exclusion): plain numeric columns, ONE header row, no comment lines. The sign
  convention (Z'' negative for capacitive behaviour; Kabal stores -Z'' internally), the source file
  with its SHA-256 and the exclusions go to a sidecar ``<name>_meta.txt``.

DRT: one spectrum gives a ``.csv`` (with ``#`` header), several a ``.zip``. Spectrum: always a ``.zip``
holding, per spectrum, the plain csv and its meta file.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any

import numpy as np

from kabal.core.analysis.drt import (
    GCV_TOLERANCE,
    ROBUST_R_REL,
    ROBUST_TAU_DECADES,
    criterion_constants_note,
    fc_from_tau,
)
from kabal.core.analysis.drt_tracking import (
    DIRECTIONS,
    FADE_ROBUST_SHARE,
    LINK_GATE_DECADES,
    MAX_GAP,
    TRACKING_VERSION,
    GroupTracks,
    SeriesSpectrum,
    Track,
    display_name,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.eis_analysis import DRTEntry, EISAnalysisService, KKOptions

NOT_FOUND_STATUS = (
    "NOT FOUND - optimum on the grid boundary; boundary value used; peaks unreliable, consider a manual lambda"
)
CRITERION_NAMES = {
    "gcv": "GCV",
    "gcvtol": f"GCV + {GCV_TOLERANCE * 100:g} % tolerance",
    "mgcv": "mGCV",
    "rgcv": "rGCV",
    "lcurve": "L-curve",
    "manual": "manual",
}


def safe_name(text: str, limit: int = 60) -> str:
    """Filesystem-safe fragment of ``text``."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")
    return (cleaned or "spectrum")[:limit]


def source_info(catalog: CatalogManager, dataset_id: str) -> tuple[str, str]:
    """``(source_filename, sha256)`` of the file a dataset was imported from."""
    ds = catalog.get_dataset(dataset_id) or {}
    return (ds.get("source_filename") or "not recorded", ds.get("file_hash") or "not recorded")


def _fmt(x: float) -> str:
    return f"{float(x):.10g}"


def drt_csv(
    entry: DRTEntry,
    *,
    label: str,
    spectrum_id: str,
    source_filename: str,
    source_sha256: str,
    kk_opts: KKOptions,
) -> str:
    """CSV text of one DRT result with a full parameter header."""
    r = entry.result
    search_crit = entry.search.lambda_criterion if entry.search is not None else r.lambda_criterion
    note = criterion_constants_note(search_crit)
    own = entry.search if entry.search is not None else r
    not_found = own.lambda_criterion != "manual" and not own.lambda_found
    c0 = "off"
    if r.c0_used:
        c0 = f"on (C0 = {_fmt(r.c0)} F)" if r.c0 is not None else "on"
    lines = [
        "# Kabal DRT export",
        "# tau convention: tau = 1/(2*pi*f_c); f_c_Hz = 1/(2*pi*tau_s)",
        f"# spectrum: {label}",
        f"# spectrum_id: {spectrum_id}",
        f"# source_file: {source_filename}",
        f"# source_sha256: {source_sha256}",
        (
            "# method: TR-RBF (Gaussian RBF, FWHM coefficient 0.5, derivative order 2, non-negative, "
            "R_inf and L0 fitted)"
        ),
        f"# rbf_epsilon: {_fmt(r.epsilon)}",
        f"# lambda: {_fmt(r.lam)}",
        f"# lambda_criterion: {CRITERION_NAMES.get(r.lambda_criterion, r.lambda_criterion)}",
        f"# lambda_found_inside_search_range: {str(not not_found).lower()}",
        f"# lambda_search_criterion: {CRITERION_NAMES.get(search_crit, search_crit)}",
        f"# lambda_criterion_status: {NOT_FOUND_STATUS if not_found else 'ok'}",
        (
            f"# robust_peak_rule: a matching peak within {ROBUST_TAU_DECADES:g} decade of tau in both the lambda/10 and "
            f"lambda*10 solutions with R within {ROBUST_R_REL * 100:g} % (documented defaults)"
        ),
        f"# lambda_criterion_constants: {note or 'none (GCV, L-curve and manual lambda have no tuning constant)'}",
        f"# series_c0: {c0}; mode {r.c0_mode}",
        f"# R_inf_Ohm: {_fmt(r.r_inf)}",
        f"# L0_H: {_fmt(r.l0)}",
        f"# points_used: {r.n_points} of {entry.n_total}",
        f"# excluded_points: {entry.excluded_count}",
        "# kk_exclusion_threshold_pct: "
        + (_fmt(entry.kk_threshold_pct) if entry.kk_threshold_pct is not None else "none (no exclusion)"),
        "# kk_exclusion_rule: larger of |Re| and |Im| residual above the threshold; removed "
        + _MODE_TEXT.get(entry.kk_exclude_mode or "", "none"),
        f"# kk_settings: c = {_fmt(kk_opts.c)}, fit_type = {kk_opts.fit_type}, series_c0_mode = {kk_opts.c0_mode}",
        f"# frequency_range_Hz: {_fmt(r.f_min_hz)} - {_fmt(r.f_max_hz)}",
        f"# engine: {r.engine} {r.engine_version}",
        (
            "# bands: gamma_lambda_div10_Ohm and gamma_lambda_x10_Ohm are gamma for lambda/10 and lambda*10 "
            "(sensitivity), not confidence intervals"
        ),
    ]
    for p in r.peaks():
        lines.append(
            f"# peak {p.label}: tau_s = {_fmt(p.tau_s)}, f_c_Hz = {_fmt(p.f_c_Hz)}, R_Ohm = {_fmt(p.r_peak_Ohm)}"
            + (", near measurement limit" if p.near_limit else "")
            + (", WARNING: lambda criterion not found" if not_found else "")
            + f", robust = {'yes' if p.robust else 'no' if p.robust is not None else 'n/a'}"
        )
    lo = r.gamma_div10 if r.gamma_div10 is not None else np.full_like(r.gamma, np.nan)
    hi = r.gamma_x10 if r.gamma_x10 is not None else np.full_like(r.gamma, np.nan)
    f_c = fc_from_tau(r.tau)
    lines.append("tau_s,f_c_Hz,gamma_Ohm,gamma_lambda_div10_Ohm,gamma_lambda_x10_Ohm")
    for t, fc, g, g_lo, g_hi in zip(r.tau, f_c, r.gamma, lo, hi, strict=True):
        lines.append(
            ",".join(
                [_fmt(t), _fmt(fc), _fmt(g), "" if np.isnan(g_lo) else _fmt(g_lo), "" if np.isnan(g_hi) else _fmt(g_hi)]
            )
        )
    return "\n".join(lines) + "\n"


def spectrum_csv(f: np.ndarray, z_re: np.ndarray, z_im: np.ndarray) -> str:
    """Plain CSV ``freq_Hz,Z'_Ohm,Z''_Ohm``: one header row, numeric columns, no comment lines.

    Z = Z' + j Z''; Z''_Ohm is negative for capacitive behaviour (see the sidecar meta file).
    """
    lines = ["freq_Hz,Z'_Ohm,Z''_Ohm"]
    for a, b, c in zip(f, z_re, z_im, strict=True):
        lines.append(f"{_fmt(a)},{_fmt(b)},{_fmt(c)}")
    return "\n".join(lines) + "\n"


#: How the excluded points were chosen (``KKOptions.exclude_mode``), for the provenance lines.
_MODE_TEXT = {
    "ends": "only the flagged runs at the high- and low-frequency ends",
    "any": "every flagged point",
}


def spectrum_meta(
    *,
    csv_name: str,
    n_points: int,
    label: str,
    spectrum_id: str,
    source_filename: str,
    source_sha256: str,
    excluded_count: int,
    n_total: int,
    kk_threshold_pct: float | None,
    kk_exclude_mode: str | None = None,
) -> str:
    """Sidecar text describing a spectrum csv (sign convention, source, exclusions)."""
    lines = [
        f"Kabal spectrum export (DRT input) - metadata of {csv_name}",
        "Columns: freq_Hz, Z'_Ohm, Z''_Ohm (one header row, no comment lines in the csv).",
        "Z = Z' + j Z''. Z''_Ohm is negative for capacitive behaviour (Kabal stores -Z'' internally).",
        f"spectrum: {label}",
        f"spectrum_id: {spectrum_id}",
        f"source_file: {source_filename}",
        f"source_sha256: {source_sha256}",
        f"points: {n_points} of {n_total}; excluded_points: {excluded_count}",
        "kk_exclusion_threshold_pct: "
        + (_fmt(kk_threshold_pct) if kk_threshold_pct is not None else "none (no exclusion)"),
        "kk_exclusion_rule: larger of |Re| and |Im| residual above the threshold; removed "
        + _MODE_TEXT.get(kk_exclude_mode or "", "none"),
    ]
    return "\n".join(lines) + "\n"


def package(files: dict[str, str], zip_name: str) -> tuple[str, bytes]:
    """One text file -> ``(name, bytes)``; several -> ``(zip_name, zip bytes)``."""
    if len(files) == 1:
        name, text = next(iter(files.items()))
        return name, text.encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return zip_name, buf.getvalue()


def export_names(kind: str, selection: list[dict[str, Any]], entries: dict[str, Any], stem: str) -> dict[str, str]:
    """``{spectrum_id: csv file name}`` for the spectra that have a result (unique names)."""
    names: dict[str, str] = {}
    used: set[str] = set()
    suffix = "drt" if kind == "drt" else "spectrum"
    for sel in selection:
        if sel["spectrum_id"] not in entries:
            continue
        base = f"{stem}_{safe_name(sel['label'])}_{suffix}"
        name, k = f"{base}.csv", 2
        while name in used:
            name, k = f"{base}_{k}.csv", k + 1
        used.add(name)
        names[sel["spectrum_id"]] = name
    return names


def meta_name(csv_name: str) -> str:
    """Sidecar file name of a spectrum csv: ``<name>_meta.txt``."""
    return csv_name[: -len(".csv")] + "_meta.txt"


def export_filename(kind: str, selection: list[dict[str, Any]], entries: dict[str, Any], stem: str) -> str:
    """Download name. DRT: the csv for one spectrum, ``<stem>_drt.zip`` for several.

    Spectrum: always a zip (csv + ``_meta.txt`` sidecar per spectrum).
    """
    names = list(export_names(kind, selection, entries, stem).values())
    if kind == "spectrum":
        return (names[0][: -len(".csv")] + ".zip") if len(names) == 1 else f"{stem}_spectrum.zip"
    return names[0] if len(names) == 1 else f"{stem}_drt.zip"


def build_export(
    kind: str,
    catalog: CatalogManager,
    service: EISAnalysisService,
    selection: list[dict[str, Any]],
    entries: dict[str, DRTEntry],
    kk_opts: KKOptions,
    stem: str,
) -> tuple[str, bytes]:
    """Build the export for the shown spectra.

    Args:
        kind: ``"drt"`` or ``"spectrum"``.
        selection: dicts with ``spectrum_id``, ``label`` and ``dataset_id`` for each shown spectrum.
        entries: computed DRT results keyed by spectrum id.
    """
    if kind not in ("drt", "spectrum"):
        raise ValueError(f"Unknown export kind {kind!r}")
    files: dict[str, str] = {}
    names = export_names(kind, selection, entries, stem)
    for sel in selection:
        sid = sel["spectrum_id"]
        entry = entries.get(sid)
        if entry is None:
            continue
        src_name, src_hash = source_info(catalog, sel["dataset_id"])
        if kind == "drt":
            files[names[sid]] = drt_csv(
                entry,
                label=sel["label"],
                spectrum_id=sid,
                source_filename=src_name,
                source_sha256=src_hash,
                kk_opts=kk_opts,
            )
        else:
            di = service.drt_input(sid, kk_opts)
            files[names[sid]] = spectrum_csv(di.f, di.z_re, di.z_im)
            files[meta_name(names[sid])] = spectrum_meta(
                csv_name=names[sid], n_points=len(di.f), label=sel["label"], spectrum_id=sid,
                source_filename=src_name, source_sha256=src_hash, excluded_count=di.excluded_count,
                n_total=di.n_total, kk_threshold_pct=kk_opts.threshold_pct if kk_opts.exclude_flagged else None,
                kk_exclude_mode=kk_opts.exclude_mode if kk_opts.exclude_flagged else None,
            )  # fmt: skip
    if not files:
        raise ValueError("Nothing to export: compute the DRT first.")
    return package(files, export_filename(kind, selection, entries, stem))


# ---------------------------------------------------------------------------------------------------- evolution (Phase 9b.2)

TRACK_COLUMNS = (
    "experiment,direction,track_id,track_name,spectrum_label,cycle,time_s,E_dc_V,tau_s,f_c_Hz,R_peak_Ohm,"
    "robust,near_limit,after_bridged_gap"
)


def _track_header(gt: GroupTracks, params: dict[str, Any]) -> list[str]:
    g = gt.group
    lines = [
        "# Kabal DRT peak tracks export",
        "# tau convention: tau = 1/(2*pi*f_c); f_c_Hz = 1/(2*pi*tau_s)",
        f"# experiment: {g.name} ({g.experiment_id})",
        f"# tracking rule version: {TRACKING_VERSION}",
        (
            "# tracking rule: peaks of consecutive spectra of one direction are linked one-to-one by |log10(tau)| "
            "distance to the last position of the track"
        ),
        f"# link_gate_decades: {params.get('gate', LINK_GATE_DECADES):g}",
        f"# max_gap_spectra: {params.get('max_gap', MAX_GAP)}",
        f"# faded_robust_share_up_to: {params.get('fade_share', FADE_ROBUST_SHARE):g}",
        f"# before_cycling_as_cycle_0: {'yes' if params.get('include_before') else 'no'}",
        f"# robust peak: reproduced at lambda/10 and lambda*10 within +-{ROBUST_TAU_DECADES:g} decade and {ROBUST_R_REL * 100:g} % in R",
        "# no physical meaning is attached to any track; names are the user's",
        *[f"# {m}" for m in g.meta],
    ]
    return lines


def _track_rows(gt: GroupTracks, direction: str, track: Track) -> list[str]:
    series, _tracks, assigned = gt.by_direction[direction]
    name = display_name(track, assigned)
    rows = []
    prev = None
    for pos in track.positions:
        p = track.members[pos]
        s = series[pos]
        e = "" if s.e_dc_V is None else _fmt(s.e_dc_V)
        bridged = prev is not None and pos != prev + 1
        rows.append(
            ",".join(
                [
                    safe_csv(gt.group.name),
                    direction,
                    str(track.track_id),
                    safe_csv(name),
                    safe_csv(s.label),
                    str(s.cycle),
                    _fmt(s.time_s),
                    e,
                    _fmt(p.tau_s),
                    _fmt(p.f_c_Hz),
                    _fmt(p.r_peak_Ohm),
                    "yes" if p.robust else "no",
                    "yes" if p.near_limit else "no",
                    "yes" if bridged else "no",
                ]
            )
        )
        prev = pos
    return rows


def safe_csv(text: str) -> str:
    """A CSV-safe text field (quoted when it holds a comma or a quote)."""
    if any(ch in text for ch in ',"\n'):
        return '"' + text.replace('"', '""') + '"'
    return text


def tracks_csv(gt: GroupTracks, params: dict[str, Any], only: tuple[str, int] | None = None) -> str:
    """Long-format CSV of the tracks of one experiment (all, or only ``(direction, track_id)``).

    One row per (track, spectrum); a spectrum where a track is absent has no row (nothing is zero-filled).
    """
    lines = _track_header(gt, params)
    if only is not None:
        d, tid = only
        track = next(t for t in gt.by_direction[d][1] if t.track_id == tid)
        lines.append(
            f"# track: {d} T{tid}; spectra present: {track.n}; robust share: {track.robust_share * 100:.0f} %; "
            f"faded: {'yes' if track.faded(params.get('fade_share', FADE_ROBUST_SHARE)) else 'no'}"
        )
    lines.append(TRACK_COLUMNS)
    for d in DIRECTIONS:
        if d not in gt.by_direction:
            continue
        for t in gt.by_direction[d][1]:
            if only is not None and (d, t.track_id) != only:
                continue
            lines.extend(_track_rows(gt, d, t))
    return "\n".join(lines) + "\n"


def tracks_files(gts: list[GroupTracks], params: dict[str, Any], per_track: bool, stem: str) -> dict[str, str]:
    """File name -> csv text: one combined file per experiment, or one file per track."""
    files: dict[str, str] = {}
    for gt in gts:
        base = f"{stem}_{safe_name(gt.group.name or gt.group.experiment_id)}" if len(gts) > 1 else stem
        if not per_track:
            if any(tracks for (_s, tracks, _a) in gt.by_direction.values()):
                files[f"{base}_tracks.csv"] = tracks_csv(gt, params)
            continue
        for d in DIRECTIONS:
            if d not in gt.by_direction:
                continue
            _series, tracks, assigned = gt.by_direction[d]
            for t in tracks:
                name = f"{base}_{d}_{safe_name(display_name(t, assigned))}.csv"
                k = 2
                while name in files:
                    name = f"{base}_{d}_{safe_name(display_name(t, assigned))}_{k}.csv"
                    k += 1
                files[name] = tracks_csv(gt, params, only=(d, t.track_id))
    return files


def build_tracks_export(
    gts: list[GroupTracks], params: dict[str, Any], per_track: bool, stem: str
) -> tuple[str, bytes]:
    """Tracks export: the combined csv (one experiment) or a zip (several files)."""
    files = tracks_files(gts, params, per_track, stem)
    if not files:
        raise ValueError("Nothing to export: no tracks (compute the DRT of at least two spectra of one direction).")
    return package(files, f"{stem}_tracks_per_track.zip" if per_track else f"{stem}_tracks.zip")


def heatmap_files(panels: list[dict[str, Any]], stem: str) -> dict[str, str]:
    """File name -> csv text: one matrix per heatmap panel (experiment x direction).

    ``panels`` are the dicts collected by ``build_heatmap_figure`` (``group``, ``direction``, ``spectra``, ``grid``, ``z``).
    """
    files: dict[str, str] = {}
    many = len({p["group"].experiment_id for p in panels}) > 1
    for p in panels:
        g = p["group"]
        base = f"{stem}_{safe_name(g.name or g.experiment_id)}" if many else stem
        meta = [f"experiment: {g.name or g.experiment_id}", *g.meta]
        files[f"{base}_heatmap_{p['direction']}.csv"] = heatmap_csv(
            p["direction"], p["spectra"], p["grid"], p["z"], meta
        )
    return files


def build_heatmap_export(panels: list[dict[str, Any]], stem: str) -> tuple[str, bytes]:
    """Heatmap export: one csv per panel, zipped when there are several."""
    files = heatmap_files(panels, stem)
    if not files:
        raise ValueError("Nothing to export: open the Heatmap view with computed DRT first.")
    return package(files, f"{stem}_heatmap.zip")


def heatmap_csv(direction: str, spectra: list[SeriesSpectrum], grid: np.ndarray, z: np.ndarray, meta: list[str]) -> str:
    """Matrix CSV of one heatmap panel: rows = common log10(tau) grid, columns = spectra; blank where undefined."""
    lines = [
        "# Kabal DRT heatmap export",
        f"# panel: {direction}",
        "# gamma in Ohm; each column is one measured spectrum, nothing is interpolated between spectra",
        "# a cell is blank outside the tau range of its own spectrum",
        *[f"# {m}" for m in meta],
        "# cycle: " + "; ".join(f"{s.cycle}" for s in spectra),
        "# time_s: " + "; ".join(_fmt(s.time_s) for s in spectra),
        "# E_dc_V: " + "; ".join("" if s.e_dc_V is None else _fmt(s.e_dc_V) for s in spectra),
        "log10_tau,tau_s,f_c_Hz," + ",".join(safe_csv(s.label) for s in spectra),
    ]
    for i, lt in enumerate(grid):
        tau = 10.0 ** float(lt)
        cells = ["" if not np.isfinite(v) else _fmt(v) for v in z[i]]
        lines.append(",".join([_fmt(lt), _fmt(tau), _fmt(float(fc_from_tau(tau))), *cells]))
    return "\n".join(lines) + "\n"
