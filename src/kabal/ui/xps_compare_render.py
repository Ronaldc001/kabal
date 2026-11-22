"""XPS figures across samples (Phase 14f), shared by the Compare view and the Dashboard panels (one code path, so a ☆ panel looks
like the plot it was saved from).

Settings (the ``analysis`` of an XPS PlotSpec): ``samples`` (sample-entry ids), ``line`` (``S 2p``), ``show`` (``data`` |
``subtracted``), ``normalise`` (``none`` | ``max`` | ``area``), ``align`` (``{"mode": "off" | "peak", "window": [lo, hi], "target":
"first" | "typed", "target_eV"}``) and, for the shares, ``x_mode`` (``samples`` | ``potential``). ``display``: ``offset`` (stacked),
``show_grid``.

Each sample uses its own stored calibration, background and fit (the XRD "active processing" rule). The spectrum of a sample is the
copy of the line in use on its surface spectra; a profile-only sample shows its template cycle, marked "sputtered".
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import plotly.graph_objects as go

from kabal.core import plot_text as ptx
from kabal.core.typeset import typeset
from kabal.core.xps.calibration import mixed_references_warning
from kabal.core.xps.compare import align_shifts, normalise, stack_offsets
from kabal.core.xps.line_match import line_base
from kabal.core.xrd.path import format_potential, path_order, scan_order, state_missing
from kabal.storage.xps import XpsAcquisition, XpsStore, XpsStoreError
from kabal.ui.plot_style import apply_plotly_publication_theme, get_dataset_color

logger = logging.getLogger(__name__)

XPS_PLOT_TYPES = {"XPS overlay": "xps_overlay", "XPS stacked": "xps_stack", "XPS chemical states": "xps_shares"}
XPS_KIND_LABELS = {v: k for k, v in XPS_PLOT_TYPES.items()}
X_TITLE = "Binding energy (eV)"


@dataclass
class SampleSpectrum:
    entry: XpsAcquisition
    key: str
    label: str
    x: np.ndarray  # calibrated binding energy (+ the alignment shift once aligned)
    y: np.ndarray
    sputtered: bool
    calibration: Any
    cal_ok: bool
    notes: list[str] = field(default_factory=list)
    #: the copy drawn (its file, pass energy and step go into the hover text, 2026-11-22)
    region: Any = None


def _pot(v: float | None) -> str:
    return "" if v is None else f"{v:.2f} V".replace("-", "−")


def sample_label(store: XpsStore, entry: XpsAcquisition, sputtered: bool, cycle: int | None = None, short: bool = False) -> str:
    """``B21_prist_01 · Pristine · surface-only`` / ``… · 0.50 V · sputtered (cycle 2)``. ``short`` (plot legends): the surface-only
    mark is left out (the line style and a note say it), the sputtered one stays."""
    if sputtered and cycle is None:
        cycle = store.template_cycle(entry.acq_id)
    bits = [entry.name, entry.state_label if entry.state else "", _pot(entry.potential_V)]
    if sputtered:
        bits.append(f"sputtered (cycle {cycle})")
    elif not short:
        bits.append("surface-only")
    return " · ".join(b for b in bits if b)


def ordered_entries(store: XpsStore, ids: list[str]) -> list[XpsAcquisition]:
    """The sample entries in reaction-path order (pristine, discharge by falling potential, charge by rising potential)."""
    entries: list[XpsAcquisition] = []
    for i in ids:  # a file that was merged into another entry (Regroup) stands for that entry
        e = store.get(i)
        e = store.get(e.entry_id) if (e is not None and not e.is_entry) else e
        if e is not None and e.is_entry and e.acq_id not in {x.acq_id for x in entries}:
            entries.append(e)
    order = path_order([e.state or "unknown" for e in entries], [1] * len(entries), [e.potential_V for e in entries])
    return [entries[i] for i in order]


def line_counts(store: XpsStore, ids: list[str]) -> list[tuple[str, int]]:
    """``[(line, number of chosen samples that measured it)]`` for the narrow lines (most common first, then alphabetically). Round
    1122g (B a): a line that only the components of another region carry (V 2p fitted inside the O 1s window) is listed too."""
    per: dict[str, set[str]] = {}
    for e in ordered_entries(store, ids):
        for r in store.sample_regions(e.acq_id, store.main_scope(e.acq_id)):
            if not r.is_survey:
                per.setdefault(r.line.split(" (")[0], set()).add(e.acq_id)
                for ln in _fit_lines(store, e.acq_id, r.key)[1:]:
                    per.setdefault(ln, set()).add(e.acq_id)
    return sorted(((k, len(v)) for k, v in per.items()), key=lambda kv: (-kv[1], kv[0]))


def _fit_lines(store: XpsStore, entry_id: str, key: str) -> list[str]:
    try:
        return store.region_fit_lines(entry_id, key)
    except Exception:  # a broken fit record never hides the other lines; logged
        logger.exception("XPS Compare: the fitted lines of %s / %s could not be read", entry_id, key)
        return []


def _not_measured(store: XpsStore, entry_id: str, key: str, line: str) -> dict[str, str]:
    """``{state: reason}`` of the template's states outside the region's measured BE range, for ``line`` (round 1122g, B f)."""
    try:
        got = store.not_measured(entry_id, key)
    except Exception:  # never worth hiding the chart; logged
        logger.exception("XPS Compare: the not-measured states of %s / %s could not be read", entry_id, key)
        return {}
    own = store.region_line(entry_id, key)
    return {k: str(d.get("reason") or "outside the measured BE range") for k, d in got.items()
            if line_base(d.get("line") or own) == line_base(line)}  # fmt: skip


def line_source(store: XpsStore, entry: XpsAcquisition, line: str, pe: float | None = None) -> tuple[Any, str | None, str, str]:
    """Where a sample's ``line`` comes from (round 1122g, B a): ``(region, line inside it, note, why there is none)``.

    The sample's own region of that line when it has one (``line inside it`` = ``None``: the region's own line); else the region
    whose fitted components sit on that line (V 2p fitted inside the O 1s window). When both exist, the own region is used and the note
    says so; the two are never summed."""
    region, why = region_for(store, entry, line, pe)
    want = line_base(line)
    inside = [
        r for r in store.sample_regions(entry.acq_id, store.main_scope(entry.acq_id))
        if not r.is_survey and line_base(r.line) != want and want in {line_base(x) for x in _fit_lines(store, entry.acq_id, r.key)[1:]}
        and (pe is None or r.pass_energy_eV is None or abs(float(r.pass_energy_eV) - pe) < 1e-6)
    ]  # fmt: skip
    if region is not None:
        note = (f"{entry.name}: {line} is also fitted inside its {inside[0].line} window; its own {line} region is used (never both)"
                if inside else "")  # fmt: skip
        return region, None, note, ""
    if inside:
        r = inside[0]
        return r, want, f"{entry.name}: {line} from the components on {line} inside the {r.line} window (no {line} region of its own)", ""
    return None, None, "", why


def line_options(store: XpsStore, ids: list[str]) -> list[str]:
    """The narrow lines measured by the chosen samples (most common first, then alphabetically)."""
    return [line for line, _n in line_counts(store, ids)]


#: the amber banner when spectra at different pass energies end up in one plot (2026-11-22)
MIXED_PE = "Mixed pass energies in this plot: {}. Shapes and areas are not comparable."


def analysis_pe(analysis: dict[str, Any]) -> float | None:
    """The pass energy a plot shows (``pass_energy``, eV), or None (each sample's copy in use: plots saved before 2026-11-22)."""
    v = analysis.get("pass_energy")
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _copies(store: XpsStore, entry: XpsAcquisition, line: str) -> tuple[list[Any], Any]:
    """``(copies of line, the copy in use)`` of a sample (main scope); ``C 1s (2)`` counts as ``C 1s``."""
    from kabal.core.xps.samples import chosen_regions, line_groups

    regs = store.sample_regions(entry.acq_id, store.main_scope(entry.acq_id))
    groups = line_groups(regs)
    copies = groups.get(line) or [r for k, v in groups.items() if k.split(" (")[0] == line for r in v]
    if not copies:
        return [], None
    chosen = chosen_regions(regs, entry.region_choice)
    in_use = chosen.get(line) or next((v for k, v in chosen.items() if k.split(" (")[0] == line), None)
    return copies, in_use


def region_for(store: XpsStore, entry: XpsAcquisition, line: str, pe: float | None = None) -> tuple[Any, str]:
    """``(the copy of line drawn for this sample, why there is none)``. With a pass energy: the copy at that PE (the one in use when it
    has it), even when the sample view uses another copy; without: the copy in use."""
    from kabal.core.xps.samples import copy_at_pe

    copies, in_use = _copies(store, entry, line)
    if not copies:
        return None, f"no {line} region"
    if pe is None:
        return in_use, ""
    found = copy_at_pe(copies, pe, in_use)
    return (found, "") if found is not None else (None, f"no {line} at PE {pe:g} eV")


def _region_key(store: XpsStore, entry: XpsAcquisition, line: str, pe: float | None = None) -> str | None:
    r, _why = region_for(store, entry, line, pe)
    return r.key if r is not None else None


def pe_options(store: XpsStore, ids: list[str], line: str) -> list[tuple[float, int]]:
    """``[(pass energy, number of chosen samples with line at that PE)]`` in increasing PE."""
    count: dict[float, set[str]] = {}
    for e in ordered_entries(store, ids):
        for c in _copies(store, e, line)[0]:
            if c.pass_energy_eV is not None:
                count.setdefault(round(float(c.pass_energy_eV), 3), set()).add(e.acq_id)
    return sorted((pe, len(s)) for pe, s in count.items())


def default_pe(options: list[tuple[float, int]]) -> float | None:
    """The pass energy offered first: the one most samples have, the lowest (best resolution) on a tie."""
    return min(options, key=lambda o: (-o[1], o[0]))[0] if options else None


def region_hover(entry: XpsAcquisition, region: Any) -> str:
    """``file · PE 27 eV · step 0.1 eV`` of the copy drawn (hover text of every Compare trace)."""
    if region is None:
        return ""
    pe = "?" if region.pass_energy_eV is None else f"{region.pass_energy_eV:g}"
    return f"{region.source_filename or region.acq_id} · PE {pe} eV · step {abs(region.step_eV):g} eV"


def mixed_pe_banner(regions: list[Any]) -> str | None:
    """:data:`MIXED_PE` when the copies drawn have more than one pass energy."""
    pes = sorted({round(float(r.pass_energy_eV), 3) for r in regions if r is not None and r.pass_energy_eV is not None})
    return MIXED_PE.format(", ".join(f"{p:g}" for p in pes[:-1]) + f", {pes[-1]:g} eV") if len(pes) > 1 else None


def _sig(v: float | None) -> float | None:
    """A value rounded to 7 significant figures (the snapshot compares what it stored with what is computed now)."""
    return None if v is None or not np.isfinite(v) else float(f"{float(v):.7g}")


def capture_snapshot(store: XpsStore, kind: str, analysis: dict[str, Any]) -> dict[str, Any]:
    """What each chosen sample contributes to the plot NOW, to keep with a ☆ panel so it renders as saved (user's request of 2026-11-17).

    Per sample entry: ``key`` (the region), and for the spectra kinds the calibration ``shift`` (and, when the plot shows
    ``subtracted``, the background-subtracted ``be`` / ``y``); for the shares the list ``shares`` of ``[state name, fraction, 1σ]``
    and ``why`` (the fit's warning). The raw spectrum never changes, so it is not stored.
    """
    ids = list(analysis.get("samples") or [])
    line = str(analysis.get("line") or "")
    out: dict[str, Any] = {}
    if not ids or not line:
        return out
    for e in ordered_entries(store, ids):
        inner = None
        if kind == "xps_shares":  # round 1122g (B a): a line may come from the components inside another region's window
            region, inner, _note, _why = line_source(store, e, line, analysis_pe(analysis))
            key = region.key if region is not None else None
        else:
            key = _region_key(store, e, line, analysis_pe(analysis))
        if key is None:
            continue
        item: dict[str, Any] = {"key": key}
        if kind == "xps_shares":
            if str(analysis.get("y_mode") or "share") == "relative":  # 2026-11-21: the ratios as plotted
                values, why = state_values(store, e, key, analysis, inner)
                item["values"] = [[n, _sig(v), _sig(sg)] for n, v, sg in values]
            else:
                shares, why = store.region_shares(e.acq_id, key, inner)
                item["shares"] = [[s.state if s.named else f"{s.state} (no name)", _sig(s.fraction), _sig(s.sigma)] for s in shares]
            item["why"] = why or ""
            nd = nd_for(store, e, key, analysis, inner)
            if nd:
                item["nd"] = {k: _sig(v) for k, v in nd.items()}
            nm = _not_measured(store, e.acq_id, key, inner or line)
            if nm:
                item["nm"] = nm
        else:
            cal = store.region_calibration(e.acq_id, key)
            item["shift"] = _sig(cal.shift_eV) if cal.ok else 0.0
            if str(analysis.get("show") or "data") == "subtracted":
                try:
                    be, y, _bg = store.subtracted(e.acq_id, key)
                    item["be"] = [_sig(v) for v in be]
                    item["y"] = [_sig(v) for v in y]
                except XpsStoreError as exc:
                    item["error"] = str(exc)
        out[e.acq_id] = item
    return out


def with_fresh_snapshot(spec: Any, store: XpsStore) -> Any:
    """``spec`` with its snapshot taken again from the samples' current calibration / background / fit (the panel's Refresh)."""
    from dataclasses import replace

    ids = [r.id for r in spec.experiments if store.get(r.id) is not None]
    analysis = {**spec.analysis, "samples": ids}
    return replace(spec, analysis={**spec.analysis, "snapshot": capture_snapshot(store, spec.kind, analysis)})


def snapshot_changes(store: XpsStore, kind: str, analysis: dict[str, Any], snapshot: dict[str, Any]) -> list[str]:
    """The names of the samples whose calibration / background / fit differs from the saved ``snapshot`` (empty = it is current)."""
    if not snapshot:
        return []
    live = capture_snapshot(store, kind, {**analysis, "samples": list(snapshot)})
    names = []
    for sid, saved in snapshot.items():
        if live.get(sid) != saved:
            entry = store.get(sid)
            names.append(entry.name if entry is not None else sid)
    return names


def spectra(
    store: XpsStore, ids: list[str], line: str, show: str = "data", snapshot: dict[str, Any] | None = None, pe: float | None = None
) -> tuple[list[SampleSpectrum], list[str]]:
    """The spectrum of ``line`` of every sample on its calibrated axis (``show`` = ``subtracted``: data − its step ② background).
    ``snapshot`` (a ☆ panel): the saved shift / subtracted data of the samples it holds are used instead of the current ones."""
    out: list[SampleSpectrum] = []
    notes: list[str] = []
    for e in ordered_entries(store, ids):
        region, why = region_for(store, e, line, pe)
        if region is None:
            notes.append(skipped_note(e.name, why))
            continue
        key = region.key
        saved = (snapshot or {}).get(e.acq_id)
        sputtered = store.main_scope(e.acq_id) == "profile"
        cycle = store.key_cycle(e.acq_id, key)
        cal = store.region_calibration(e.acq_id, key)
        used = store.cycle_calibration(e.acq_id, cycle) if sputtered else e.calibration
        shift = cal.shift_eV if cal.ok else 0.0
        sn: list[str] = []
        if not cal.ok:
            sn.append(f"{e.name}: calibration cannot be computed ({cal.message}); shown as measured")
        elif used.reference == "none":
            sn.append(f"{e.name}: not calibrated (as measured)")
        try:
            if saved is not None and "shift" in saved:
                shift = float(saved["shift"] or 0.0)
            if saved is not None and show == "subtracted" and saved.get("be") is not None:
                be, y = np.asarray(saved["be"], dtype=float), np.asarray(saved["y"], dtype=float)
            elif show == "subtracted":
                be, y, _bg = store.subtracted(e.acq_id, key)
            else:
                be, y = store.key_data(key, cycle)
        except XpsStoreError as exc:
            notes.append(f"{e.name}: {exc}")
            continue
        be = np.asarray(be, dtype=float)
        out.append(
            SampleSpectrum(
                e, key, sample_label(store, e, sputtered, cycle if sputtered else None, short=True), be + shift, np.asarray(y, dtype=float),
                sputtered, used, cal.ok, sn, region,
            )
        )  # fmt: skip
        notes.extend(sn)
    return out, notes


def reference_warning(items: list[SampleSpectrum]) -> str | None:
    """The calibration-reference warning when the samples were calibrated against different references (design 5)."""
    return mixed_references_warning({s.entry.name: s.calibration for s in items}) if len(items) > 1 else None


def figure_regions(
    store: XpsStore, analysis: dict[str, Any], display: dict[str, Any], stacked: bool, snapshot: dict[str, Any] | None = None
) -> tuple[go.Figure, list[str]]:
    """Overlay or stack of one region across samples, with the normalisation, the alignment and the reference warning."""
    ids = list(analysis.get("samples") or [])
    line = str(analysis.get("line") or "")
    fig = go.Figure()
    if not ids or not line:
        return _message("Choose the XPS samples and a region."), []
    items, notes = spectra(store, ids, line, str(analysis.get("show") or "data"), snapshot, analysis_pe(analysis))
    if not items:
        return _message(f"None of the chosen samples has {line}."), notes
    align = analysis.get("align") or {}
    aligned_note = None
    shifts = [None] * len(items)
    if align.get("mode") == "peak" and align.get("window"):
        lo, hi = (float(v) for v in align["window"])
        target = align.get("target_eV") if align.get("target") == "typed" else None
        res, used = align_shifts([(s.x, s.y) for s in items], (lo, hi), target)
        shifts = res
        for s, r in zip(items, res, strict=True):
            s.x = s.x + r.shift_eV
            if not r.ok:
                notes.append(f"{s.entry.name}: {r.note} ({lo:g}–{hi:g} eV), not aligned")
        aligned_note = (
            f"Aligned on {line} {min(lo, hi):g}–{max(lo, hi):g} eV"
            + (f" → {used:.2f} eV" if used is not None else "")
            + ": the shift of each spectrum is in the legend; energies read off this plot are relative."
        )
    mode = str(analysis.get("normalise") or "none")
    ys = [normalise(s.x, s.y, mode)[0] for s in items]
    offsets = stack_offsets([float(np.nanmax(y)) if y.size else 0.0 for y in ys], float(display.get("offset", 0.3))) if stacked else [0.0] * len(ys)
    for i, (s, y, off) in enumerate(zip(items, ys, offsets, strict=True)):
        a = shifts[i]
        tag = ""
        if a is not None:
            tag = f" · align {a.shift_eV:+.2f} eV" if a.ok else " · not aligned"
        name = (s.label if len(items) <= LEGEND_ROWS_MAX else s.entry.name) + tag
        fig.add_trace(
            go.Scatter(
                x=s.x, y=y + off, mode="lines", name=name,
                line={"color": get_dataset_color(i), "width": 1.6, "dash": "dash" if s.sputtered else "solid"},
                hovertemplate="%{x:.2f} eV<br>%{customdata:.4g}<br>" + html.escape(region_hover(s.entry, s.region))
                + "<extra>" + html.escape(s.label) + "</extra>",
                customdata=y,
            )
        )  # fmt: skip
    apply_plotly_publication_theme(fig)
    if align.get("mode") == "peak" and align.get("window"):
        _draw_align_window(fig, items, shifts, tuple(float(v) for v in align["window"]))
    lo = min(float(np.min(s.x)) for s in items)
    hi = max(float(np.max(s.x)) for s in items)
    y_title = {"none": "Intensity (counts/s)", "max": "Intensity (max = 1)", "area": "Intensity (area = 1)"}[mode]
    if stacked:
        y_title += ", stacked"
    fig.update_xaxes(title_text=X_TITLE, range=[hi, lo], showgrid=bool(display.get("show_grid")))
    fig.update_yaxes(title_text=y_title, showgrid=bool(display.get("show_grid")), showticklabels=not stacked or mode != "none")
    head = [w for w in (reference_warning(items), aligned_note) if w]
    n_chosen = len(ordered_entries(store, ids))
    notes.insert(0, count_note(len(items), n_chosen))  # never silent: "N of M samples", each skipped one in the notes with why
    mixed = mixed_pe_banner([s.region for s in items])
    if mixed:
        notes.insert(0, mixed)
    what = {"none": "", "max": " normalised to max", "area": " normalised to area"}[mode]
    _layout(fig, f"{line} {'stacked' if stacked else 'overlay'}{what}" + (" aligned" if align.get("mode") == "peak" else ""), head)
    notes.append(
        "Solid: surface-only spectra; dashed: a sputtered depth profile (its template cycle)." if any(s.sputtered for s in items)
        else "All spectra are surface-only (no sputtering)."
    )
    return fig, notes


def _draw_align_window(fig: go.Figure, items: list[SampleSpectrum], shifts: list[Any], window: tuple[float, float]) -> None:
    """The Align window shaded on the plot; the spectra that have no peak in it are named right at the window (not only in the legend)."""
    lo, hi = min(window), max(window)
    fig.add_vrect(x0=lo, x1=hi, fillcolor="#2563eb", opacity=0.08, line_width=0, layer="below")
    missing = [s.entry.name for s, r in zip(items, shifts, strict=True) if r is not None and not r.ok]
    if missing:
        if len(missing) == len(items):
            text = f"No peak in this window<br>(none of the {len(items)} spectra)"
        else:
            shown = missing[:3] + ([f"and {len(missing) - 3} more"] if len(missing) > 3 else [])
            text = "No peak in this window:<br>" + "<br>".join(html.escape(n) for n in shown)
        fig.add_annotation(
            x=0.5 * (lo + hi), xref="x", y=0.98, yref="paper", text=text, showarrow=False, xanchor="center", yanchor="top",
            font={"size": 11, "color": "#7c4a03"}, bgcolor="rgba(254,243,199,0.92)", bordercolor="#d9b45a", borderwidth=1, borderpad=3,
        )  # fmt: skip


#: the x order of the samples in "Chemical states" (2026-11-21; as the XRD scan order)
X_ORDERS = {"Potential": "potential", "Reaction path": "path", "Acquisition order": "acquisition"}
X_ORDER_WORDS = {"potential": "potential", "path": "reaction path", "acquisition": "acquisition order"}
PATH_DIRECTIONS = {"Pristine → Discharge → Charge": "discharge_first", "Pristine → Charge → Discharge": "charge_first"}
Y_MODES = {"% of region": "share", "Relative to a component or line": "relative"}
UNNAMED_WARNING = ("Unnamed components are matched by number and may be different species across samples: name them "
                   "(Chemical states…)")  # fmt: skip
_BRANCH = {"pristine": "P", "discharged": "D", "charged": "C"}


def x_order(analysis: dict[str, Any]) -> str:
    """The x order of a shares plot: ``x_order``, else from the older ``x_mode`` (potential, else the reaction path)."""
    o = str(analysis.get("x_order") or "")
    return o if o in X_ORDER_WORDS else ("potential" if analysis.get("x_mode") == "potential" else "path")


def skipped_note(name: str, why: str) -> str:
    return f"Skipped {name}: {why}"


def count_note(shown: int, chosen: int) -> str:
    """``3 of 4 samples`` (every ticked sample is counted; the skipped ones are listed with why)."""
    return f"{shown} of {chosen} samples" if shown < chosen else f"{shown} sample{'s' if shown != 1 else ''}"


def _acq_key(e: XpsAcquisition) -> float | None:
    """The acquisition order of a sample: its date (the PHI header has no time of day), then the instrument's file number."""
    from datetime import date

    if not e.acquired_date:
        return None
    try:
        day = date.fromisoformat(e.acquired_date).toordinal()
    except ValueError:
        return None
    num = e.file_number
    return day * 1e6 + (float(num) if num and str(num).isdigit() else 0.0)


def ordered_for_x(entries: list[XpsAcquisition], order: str, reverse: bool = False, direction: str = "discharge_first") -> list[XpsAcquisition]:
    """The samples in the chosen x order (``core.xrd.path.scan_order``): Potential (increasing; ``reverse`` = decreasing), Reaction path
    (pristine → discharge by falling potential → charge by rising potential, or charge first), Acquisition order. Samples without the
    value the order needs (state, potential, date) go last, in the order given."""
    states = [e.state or "unknown" for e in entries]
    pots = [e.potential_V for e in entries]
    idx = scan_order(order, states, [1] * len(entries), pots, [_acq_key(e) for e in entries], direction)
    if order == "potential" and reverse:
        have = [i for i in idx if pots[i] is not None]
        idx = have[::-1] + [i for i in idx if pots[i] is None]
    return [entries[i] for i in idx]


def axis_labels(e: XpsAcquisition) -> dict[str, str]:
    """A sample's tick label in every sample-label mode (``core.plot_text.LABEL_MODES``): ``P 1.65 V`` / ``Pristine`` (no potential),
    ``D 0.50 V``, ``C 2.10 V``, ``? 0.50 V`` (no state); ``0.50 V``; the sample's name; the file name it was read from."""
    pot = format_potential(e.potential_V)
    state = e.state or "unknown"
    if state == "pristine" and not pot:
        sp = "Pristine"
    else:
        letter = _BRANCH.get(state, "?")
        sp = f"{letter} {pot} V" if pot else letter
    words = {"pristine": "Pristine", "discharged": "Discharged", "charged": "Charged"}
    full = (e.source_filename or e.name).rsplit(".", 1)[0] if e.source_filename else e.name
    return {"state_potential": sp, "potential": f"{pot} V" if pot else words.get(state, "?"), "display_name": e.name, "full_name": full}


def reference_options(store: XpsStore, ids: list[str], line: str, pe: float | None = None) -> dict[str, str]:
    """The choices of "Relative to a component or line": the chemical states found in the fits of ``line`` (``state:<name>``) and the
    other lines the samples measured (``line:<line>``)."""
    states: list[str] = []
    for e in ordered_entries(store, ids):
        key = _region_key(store, e, line, pe)
        if key is None:
            continue
        shares, _why = store.region_shares(e.acq_id, key)
        for sh in shares:
            if sh.named and sh.state not in states:
                states.append(sh.state)
    out = {f"Component: {s}": f"state:{s}" for s in states}
    out.update({f"Line: {ln} (area)": f"line:{ln}" for ln in line_options(store, ids) if ln != line})
    return out


def state_values(
    store: XpsStore, e: XpsAcquisition, key: str, analysis: dict[str, Any], line: str | None = None,
) -> tuple[list[tuple[str, float, float | None]], str | None]:  # fmt: skip
    """``([(state label, value, 1σ)], why)`` of one sample for the chosen y quantity: the share of the region (fraction 0–1) or the
    area relative to a component (``state:<name>``) or to the area of another line (``line:<line>``). ``line`` (round 1122g): another
    line fitted inside the region's window (its own shares, never mixed with the region's line)."""
    if str(analysis.get("y_mode") or "share") != "relative":
        live, why = store.region_shares(e.acq_id, key, line)
        return [(s.state if s.named else f"{s.state} (no name)", s.fraction, s.sigma) for s in live], why
    ref = str(analysis.get("y_ref") or "")
    if ref.startswith("state:"):
        ratios, why = store.region_ratios(e.acq_id, key, ref[6:], line)
    elif ref.startswith("line:"):  # 2026-11-22: the other line's copy at the SAME pass energy as this region's copy, never mixed
        pe = next((r.pass_energy_eV for r in store.sample_regions(e.acq_id) if r.key == key), None)
        area, why_area = store.line_area(e.acq_id, ref[5:], pe)
        if area is None:
            return [], why_area
        ratios, why = store.region_ratios(e.acq_id, key, area, line)
    else:
        return [], "choose what the areas are relative to"
    return [(r.state if r.named else f"{r.state} (no name)", r.value, r.sigma) for r in ratios], why


def nd_for(store: XpsStore, e: XpsAcquisition, key: str, analysis: dict[str, Any], line: str | None = None) -> dict[str, float]:
    """``{state: upper bound}`` of the states a fit template dropped from this sample's region ("not detected", round 1122c), in the
    plotted y quantity (a fraction of the region, or relative to the chosen component / line); ``{}`` without any. ``line``: as in
    :func:`state_values`."""
    if str(analysis.get("y_mode") or "share") != "relative":
        return store.nd_bounds(e.acq_id, key, None, line)
    ref = str(analysis.get("y_ref") or "")
    if ref.startswith("state:"):
        return store.nd_bounds(e.acq_id, key, ref[6:], line)
    if ref.startswith("line:"):
        pe = next((r.pass_energy_eV for r in store.sample_regions(e.acq_id) if r.key == key), None)
        area, _why = store.line_area(e.acq_id, ref[5:], pe)
        return store.nd_bounds(e.acq_id, key, area, line) if area is not None else {}
    return {}


#: "Missing values" of the Chemical states chart (round 1122c): ``nd`` = a state not in a fitted sample's final fit is drawn as not
#: detected (0, hollow, no error bar; its upper bound on hover); ``gap`` = nothing drawn there; ``connect`` = gaps bridged by a dashed
#: segment (no value invented). A sample whose region is missing or not fitted is never drawn (it stays in the "N of M" note).
MISSING_MODES = {"Gap": "gap", "n.d.": "nd", "Connect over gaps": "connect"}
MODELS_DIFFER = "Sample models differ:"
ND_TEXT = "n.d."


def _fit_word(analysis: dict[str, Any]) -> str:
    name = str(analysis.get("xps_analysis") or "")
    return f"not fitted in its analysis “{name}” (step ③)" if name else "not fitted in its primary analysis (step ③)"


def figure_shares(
    store: XpsStore, analysis: dict[str, Any], display: dict[str, Any], snapshot: dict[str, Any] | None = None
) -> tuple[go.Figure, list[str]]:
    """The chemical states of one region across samples, matched by chemical-state NAME (an unnamed component stays its own group,
    "S 2p #2 (no name)"): grouped bars per sample, the samples in the chosen order (Potential | Reaction path | Acquisition order), the y
    quantity as chosen (% of the region, or relative to a component or line), ±1σ. Every ticked sample is counted ("N of M samples"); a
    skipped one is named in the notes with why (2026-11-21)."""
    ids = list(analysis.get("samples") or [])
    line = str(analysis.get("line") or "")
    if not ids or not line:
        return _message("Choose the XPS samples and a region."), []
    relative = str(analysis.get("y_mode") or "share") == "relative"
    ref = str(analysis.get("y_ref") or "")
    if relative and not ref.startswith(("state:", "line:")):
        return _message("Choose what the areas are relative to (Reference)."), []
    order = x_order(analysis)
    entries = ordered_for_x(ordered_entries(store, ids), order, bool(analysis.get("reverse")), str(analysis.get("path_direction") or "discharge_first"))
    skipped: list[str] = []
    notes: list[str] = []
    rows: list[tuple[XpsAcquisition, dict[str, tuple[float, float | None]]]] = []
    nd_bound: dict[str, dict[str, float]] = {}
    not_measured: dict[str, dict[str, str]] = {}  # round 1122g (B f): outside the measured BE range = a gap, never n.d.
    states: list[str] = []
    drawn: dict[str, Any] = {}
    pe = analysis_pe(analysis)
    for e in entries:
        region, inner, source_note, why_none = line_source(store, e, line, pe)  # round 1122g (B a): a line inside another window
        if region is None:
            skipped.append(skipped_note(e.name, why_none))
            continue
        if source_note:
            notes.append(source_note)
        key = region.key
        saved = (snapshot or {}).get(e.acq_id)
        field = "values" if relative else "shares"
        if saved is not None and field in saved:  # the fit as saved with the panel
            pairs = [(str(n), f, sg) for n, f, sg in saved[field]]
            why = saved.get("why") or None
            nd_bound[e.acq_id] = {str(k): float(v) for k, v in (saved.get("nd") or {}).items() if v is not None}
            not_measured[e.acq_id] = {str(k): str(v) for k, v in (saved.get("nm") or {}).items()}
        else:
            pairs, why = state_values(store, e, key, analysis, inner)
            nd_bound[e.acq_id] = nd_for(store, e, key, analysis, inner) if pairs else {}
            not_measured[e.acq_id] = _not_measured(store, e.acq_id, key, inner or line)
        if not pairs:
            reason = why or "no fit"
            skipped.append(skipped_note(e.name, _fit_word(analysis) if reason.startswith("not fitted") else reason))
            continue
        if why:
            notes.append(f"{e.name}: {why}")
        d = {}
        for name, value, sigma in pairs:
            d[name] = (value, sigma)
            if name not in states:
                states.append(name)
        for name in nd_bound[e.acq_id]:  # a dropped state is one of the series' states even where no sample kept it
            if name not in states:
                states.append(name)
        rows.append((e, d))
        drawn[e.acq_id] = region
    head = [count_note(len(rows), len(entries)), *skipped]
    mixed = mixed_pe_banner(list(drawn.values()))
    if mixed:
        head.insert(0, mixed)
    if not rows:
        return _message(f"No fitted {line} among the chosen samples (fit it in ③ Fit of each sample)."), head + notes
    scale = 1.0 if relative else 100.0
    fig = go.Figure()
    ticks = [e.acq_id for e, _d in rows]
    labels = {e.acq_id: axis_labels(e) for e, _d in rows}
    lines = str(display.get("chart") or "bars") == "lines"  # 2026-11-21 (third round): Bars | Lines
    missing = str(display.get("missing") or "nd")
    show_bound = bool(display.get("show_bound"))
    unit = "" if relative else " %"
    # round 1122g: a named state takes its project colour (the same as in every sample's fit in step ③); an unnamed one the palette
    known = {n for n in store.state_color_map()}
    cmap = store.state_color_map([s for s in states if s in known])
    for i, state in enumerate(states):
        color = cmap.get(state) or get_dataset_color(i)
        shown_state = typeset(html.escape(state))
        ys, err, hover, symbols, nd_flags, bounds, texts, fills = [], [], [], [], [], [], [], []
        for e, d in rows:
            v = d.get(state)
            where = f"{html.escape(labels[e.acq_id]['state_potential'])} · {html.escape(e.name)}"
            region_txt = html.escape(region_hover(e, drawn.get(e.acq_id)))
            if v is not None:
                ys.append(scale * v[0])
                err.append(scale * v[1] if v[1] is not None else 0.0)
                shown = f"{scale * v[0]:.3g}" + (f" ± {scale * v[1]:.2g}" if v[1] is not None else "") + unit
                hover.append(f"{shown_state}<br>{where}: {shown}<br>{region_txt}")
                symbols.append("circle")
                nd_flags.append(False)
                bounds.append(None)
                texts.append("")
                fills.append(color)
                continue
            gap_why = not_measured.get(e.acq_id, {}).get(state)
            if gap_why is not None:  # round 1122g (B f): not measured is a gap in every mode, never "not detected"
                ys.append(np.nan)
                err.append(0.0)
                hover.append(f"{shown_state}<br>{where}: not measured ({html.escape(gap_why)})<br>{region_txt}")
                symbols.append("circle")
                nd_flags.append(False)
                bounds.append(None)
                texts.append("")
                fills.append(color)
                continue
            b = nd_bound.get(e.acq_id, {}).get(state)
            b_scaled = None if b is None else scale * b
            nd_flags.append(True)
            bounds.append(b_scaled)
            why_nd = (f"not detected (upper bound {b_scaled:.3g}{unit})" if b_scaled is not None
                      else "not in this sample's fit model")  # fmt: skip
            hover.append(f"{shown_state}<br>{where}: {why_nd}<br>{region_txt}")
            err.append(0.0)
            if missing == "nd":
                up = show_bound and b_scaled is not None
                ys.append(b_scaled if up else 0.0)
                symbols.append("triangle-down" if up else "circle-open")
                texts.append(f"≤ {b_scaled:.2g}" if up else ND_TEXT)
                fills.append("rgba(0,0,0,0)")
            else:
                ys.append(np.nan)
                symbols.append("circle")
                texts.append("")
                fills.append(color)
        meta = {"kabal_nd": nd_flags, "kabal_nd_bound": bounds}
        bars = {"type": "data", "array": err, "visible": True, "thickness": 1.2, "width": 4}
        if lines:  # lines + markers, ±1σ bars; n.d. = a hollow marker at 0 (or a caret at the bound) joined to its neighbours
            if missing == "connect" and any(np.isnan(y) for y in ys):  # under the solid line: dashed only where a value is missing
                fig.add_trace(go.Scatter(
                    x=ticks, y=ys, name=state, mode="lines", line={"color": color, "width": 1.4, "dash": "dash"}, connectgaps=True,
                    hoverinfo="skip", showlegend=False, legendgroup=state, meta={"kabal_helper": "connect"},
                ))  # fmt: skip
            fig.add_trace(go.Scatter(
                x=ticks, y=ys, name=state, mode="lines+markers", line={"color": color, "width": 1.8}, legendgroup=state,
                marker={"color": color, "size": [11 if s == "triangle-down" else 8 for s in symbols], "symbol": symbols,
                        "line": {"color": color, "width": 1.5}},
                hovertext=hover, hoverinfo="text", error_y={**bars, "color": color}, connectgaps=False, meta=meta,
            ))  # fmt: skip
        else:  # n.d.: an empty slot labelled "n.d." (with "Show upper bound": a hollow bar up to the bound, "≤ bound")
            fig.add_trace(go.Bar(
                x=ticks, y=ys, name=state, marker={"color": fills, "line": {"color": color, "width": [1.2 if t else 0 for t in texts]}},
                text=texts, textposition="outside", textfont={"size": 10, "color": color}, cliponaxis=False, hovertext=hover,
                hoverinfo="text", error_y=bars, meta=meta,
            ))  # fmt: skip
    apply_plotly_publication_theme(fig)
    fig.update_layout(barmode="group", meta=ptx.sample_axis_meta("x", [
        {"key": e.acq_id, "tick": e.acq_id, "labels": labels[e.acq_id], "amber": state_missing(e.state)} for e, _d in rows
    ]))  # fmt: skip
    x_title = {"potential": "Potential", "path": "Reaction path", "acquisition": "Acquisition order"}[order]
    fig.update_xaxes(title_text=x_title, type="category", tickmode="array", tickvals=ticks,
                     ticktext=ptx.sample_ticks(fig.layout.meta, {})[2], showgrid=bool(display.get("show_grid")))  # fmt: skip
    if relative:
        what = ref.split(":", 1)[1]
        y_title = f"Area ÷ area of {what}" if ref.startswith("state:") else f"{line} component area ÷ {what} area"
        fig.update_yaxes(title_text=y_title, rangemode="tozero", showgrid=bool(display.get("show_grid")))
        desc = f"{line} chemical states relative to {what} vs {X_ORDER_WORDS[order]}"
    else:
        fig.update_yaxes(title_text=f"Share of {line} (%)", range=[0, 105], showgrid=bool(display.get("show_grid")))
        desc = f"{line} chemical states vs {X_ORDER_WORDS[order]}"
    _layout(fig, desc, [])  # the description: no title is drawn unless "Show plot title"; it names the exported file
    if any(s.endswith("(no name)") for s in states):
        notes.insert(0, UNNAMED_WARNING)
    absent = [(st, [e.name for e, d in rows if st not in d]) for st in states]
    absent = [(st, names) for st, names in absent if names and len(names) < len(rows)]
    if absent:
        notes.insert(0, MODELS_DIFFER + " " + "; ".join(f"{st} is not in the fit of {', '.join(names)}" for st, names in absent)
                     + (" (drawn as n.d.)" if missing == "nd" else " (left as gaps)") + ". Apply one fit template to all of them for "
                     "one model across the series.")  # fmt: skip
    if any(state_missing(e.state) for e, _d in rows) and order == "path":
        notes.append("Samples without a state (amber labels) are placed last.")
    if relative and ref.startswith("line:"):
        notes.append(f"Relative to the {ref[5:]} area (data − background, as in Quantify; no RSF, no uncertainty on that area): ±1σ of the fit only.")
    return fig, head + notes


def _wrap(text: str, width: int = 70) -> list[str]:
    import textwrap

    return textwrap.wrap(text, width) or [""]


#: up to this many curves the legend is one row per curve above the plot; with more, the legend entries are the short sample names in
#: wrapped rows (the full label is in the hover), so every ticked sample is drawn and the plot area keeps its height
LEGEND_ROWS_MAX = 4


def _layout(fig: go.Figure, title: str, head: list[str], width_px: int = 330) -> None:
    """Title, then the notes (wrapped, one annotation per line), then the legend, all above the plot area so nothing collides with the
    x-axis title whatever the figure size."""
    lines: list[tuple[str, str]] = []
    for text in head:
        color = "#92400e" if "different energy references" in text else "#475569"
        lines += [(ln, color) for ln in _wrap(text)]
    n = max(len(fig.data), 1)
    if n <= LEGEND_ROWS_MAX:
        legend_h = 22 * n
        legend = {"orientation": "v"}
    else:  # wrapped rows: about 6.4 px per character + the line sample, packed into the usual card width
        item_px = [6.4 * len(str(t.name or "")) + 44 for t in fig.data]
        rows, used = 1, 0.0
        for w in item_px:
            if used and used + w > width_px:
                rows, used = rows + 1, 0.0
            used += w
        legend_h = 20 * rows
        legend = {"orientation": "h"}
    top = 40 + 15 * len(lines) + legend_h
    fig.update_layout(
        title={"text": title, "font": {"size": 13}, "x": 0.02, "y": 0.995, "yanchor": "top"},
        margin={"l": 70, "r": 20, "t": top, "b": 56},
        legend={**legend, "x": 0, "y": 1.0, "yanchor": "bottom", "font": {"size": 11}, "bgcolor": "rgba(255,255,255,0)",
                "tracegroupgap": 0, "itemsizing": "constant"},
    )  # fmt: skip
    for k, (ln, color) in enumerate(lines):
        fig.add_annotation(
            text=html.escape(ln), xref="paper", yref="paper", x=0, y=1.0, yshift=legend_h + 6 + 15 * (len(lines) - 1 - k),
            xanchor="left", yanchor="bottom", showarrow=False, font={"size": 10.5, "color": color}, align="left",
        )  # fmt: skip


def _message(text: str) -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=html.escape(text), x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False, font={"size": 14, "color": "#5b5e64"})
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.update_layout(plot_bgcolor="#ffffff", paper_bgcolor="#ffffff", margin={"l": 20, "r": 20, "t": 20, "b": 20})
    return fig


def build(
    store: XpsStore, kind: str, analysis: dict[str, Any], display: dict[str, Any], snapshot: dict[str, Any] | None = None
) -> tuple[go.Figure, list[str]]:
    """The figure of an XPS kind; ``snapshot`` (a ☆ panel) makes it render from what was saved instead of the current fits."""
    if kind == "xps_shares":
        return figure_shares(store, analysis, display, snapshot)
    return figure_regions(store, analysis, display, stacked=kind == "xps_stack", snapshot=snapshot)


def auto_title(spec: Any) -> str:
    line = spec.analysis.get("line") or "XPS"
    names = [r.name or r.id for r in spec.experiments]
    shown = ", ".join(names[:3]) + (f" + {len(names) - 3} more" if len(names) > 3 else "")
    return f"{XPS_KIND_LABELS.get(spec.kind, spec.kind)} · {line} · {shown}"


def auto_subtitle(spec: Any) -> str:
    a = spec.analysis
    if spec.kind == "xps_shares":
        what = "shares by chemical-state name" if a.get("y_mode") != "relative" else f"relative to {str(a.get('y_ref') or '').split(':', 1)[-1]}"
        return f"{what} · vs {X_ORDER_WORDS[x_order(a)]}"
    bits = ["data − background" if a.get("show") == "subtracted" else "data", f"normalised: {a.get('normalise', 'none')}"]
    if (a.get("align") or {}).get("mode") == "peak":
        bits.append("aligned")
    return " · ".join(bits)


def store_for(catalog: Any, analysis: dict[str, Any] | None) -> XpsStore:
    """The store a Compare plot or a panel reads: the analysis it names (``xps_analysis``), else the ★ primary of each sample."""
    from kabal.core.xps.analyses import PRIMARY

    name = str((analysis or {}).get("xps_analysis") or "").strip()
    return XpsStore(catalog, analysis=name or PRIMARY)


def analysis_notes(store: XpsStore, ids: list[str], name: str) -> list[str]:
    """A named analysis missing in some samples: they are drawn with their primary analysis (said in the notes)."""
    from kabal.core.xps import analyses as an

    if not name:
        return []
    missing = []
    for e in ordered_entries(store, ids):
        if an.resolve_exact(store._raw_entry(e.acq_id).sample_settings, name) is None:
            missing.append(e.name)
    return [f"No analysis “{name}” in {', '.join(missing)}: drawn with its ★ primary analysis"] if missing else []


def render_xps_spec(spec: Any, catalog: Any, result: Any) -> None:
    """Fill a dashboard panel's ``result`` from an XPS spec (the samples' current calibrations, backgrounds and fits of the analysis the
    panel names, else of each sample's ★ primary analysis)."""
    store = store_for(catalog, spec.analysis)
    present = [r.id for r in spec.experiments if store.get(r.id) is not None]
    result.title = auto_title(spec)
    result.subtitle = auto_subtitle(spec)
    for r in spec.experiments:
        if r.id not in present:
            result.notes.append(f"XPS sample {r.id}{' (' + r.name + ')' if r.name else ''} no longer exists")
    if not present:
        result.message = "The XPS samples of this plot no longer exist."
        return
    snapshot = {sid: v for sid, v in (spec.analysis.get("snapshot") or {}).items() if sid in present}
    analysis = {**spec.analysis, "samples": present}
    try:
        fig, notes = build(store, spec.kind, analysis, spec.display, snapshot or None)
        changed = snapshot_changes(store, spec.kind, analysis, snapshot)
        if changed:
            from kabal.core.plotspec import Badge

            result.snapshot_stale = True
            result.badges.append(
                Badge("fit_updated", "fit updated since saved", "calibration, background or fit of " + ", ".join(changed)
                      + " changed since this panel was saved; it shows the saved one. Refresh takes the current values.")
            )  # fmt: skip
    except Exception as exc:  # a panel never breaks the dashboard: the message says what failed
        logger.exception("XPS panel failed")
        result.message = f"This XPS panel could not be drawn: {exc}"
        return
    result.figure = fig
    result.notes += notes + analysis_notes(store, present, str(spec.analysis.get("xps_analysis") or ""))




__all__ = [
    "XPS_KIND_LABELS",
    "XPS_PLOT_TYPES",
    "SampleSpectrum",
    "auto_subtitle",
    "auto_title",
    "build",
    "capture_snapshot",
    "figure_regions",
    "figure_shares",
    "line_options",
    "ordered_entries",
    "ordered_for_x",
    "reference_options",
    "reference_warning",
    "render_xps_spec",
    "snapshot_changes",
    "spectra",
    "store_for",
    "with_fresh_snapshot",
]
