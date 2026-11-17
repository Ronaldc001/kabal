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

from kabal.core.xps.calibration import mixed_references_warning
from kabal.core.xps.compare import align_shifts, normalise, stack_offsets
from kabal.core.xrd.path import path_order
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
    entries = [e for e in (store.get(i) for i in ids) if e is not None and e.is_entry]
    order = path_order([e.state or "unknown" for e in entries], [1] * len(entries), [e.potential_V for e in entries])
    return [entries[i] for i in order]


def line_options(store: XpsStore, ids: list[str]) -> list[str]:
    """The narrow lines measured by the chosen samples (most common first, then alphabetically)."""
    counts: dict[str, int] = {}
    for e in ordered_entries(store, ids):
        for r in store.sample_regions(e.acq_id, store.main_scope(e.acq_id)):
            if not r.is_survey:
                counts[r.line] = counts.get(r.line, 0) + 1
    seen = {}
    for line, n in counts.items():
        base = line.split(" (")[0]
        seen[base] = max(seen.get(base, 0), n)
    return sorted(seen, key=lambda k: (-seen[k], k))


def _region_key(store: XpsStore, entry: XpsAcquisition, line: str) -> str | None:
    from kabal.core.xps.samples import chosen_regions

    regs = store.sample_regions(entry.acq_id, store.main_scope(entry.acq_id))
    chosen = chosen_regions(regs, entry.region_choice)
    r = chosen.get(line) or next((v for k, v in chosen.items() if k.split(" (")[0] == line), None)
    return r.key if r is not None else None


def spectra(store: XpsStore, ids: list[str], line: str, show: str = "data") -> tuple[list[SampleSpectrum], list[str]]:
    """The spectrum of ``line`` of every sample on its calibrated axis (``show`` = ``subtracted``: data − its step ② background)."""
    out: list[SampleSpectrum] = []
    notes: list[str] = []
    for e in ordered_entries(store, ids):
        key = _region_key(store, e, line)
        if key is None:
            notes.append(f"{e.name} has no {line} region.")
            continue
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
            if show == "subtracted":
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
                sputtered, used, cal.ok, sn,
            )
        )  # fmt: skip
        notes.extend(sn)
    return out, notes


def reference_warning(items: list[SampleSpectrum]) -> str | None:
    """The calibration-reference warning when the samples were calibrated against different references (design 5)."""
    return mixed_references_warning({s.entry.name: s.calibration for s in items}) if len(items) > 1 else None


def figure_regions(store: XpsStore, analysis: dict[str, Any], display: dict[str, Any], stacked: bool) -> tuple[go.Figure, list[str]]:
    """Overlay or stack of one region across samples, with the normalisation, the alignment and the reference warning."""
    ids = list(analysis.get("samples") or [])
    line = str(analysis.get("line") or "")
    fig = go.Figure()
    if not ids or not line:
        return _message("Choose the XPS samples and a region."), []
    items, notes = spectra(store, ids, line, str(analysis.get("show") or "data"))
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
            tag = f" · align {a.shift_eV:+.2f} eV" if a.ok else " · not aligned (no peak in window)"
        name = s.label + tag
        fig.add_trace(
            go.Scatter(
                x=s.x, y=y + off, mode="lines", name=name,
                line={"color": get_dataset_color(i), "width": 1.6, "dash": "dash" if s.sputtered else "solid"},
                hovertemplate="%{x:.2f} eV<br>%{customdata:.4g}<extra>" + html.escape(s.entry.name) + "</extra>",
                customdata=y,
            )
        )  # fmt: skip
    apply_plotly_publication_theme(fig)
    lo = min(float(np.min(s.x)) for s in items)
    hi = max(float(np.max(s.x)) for s in items)
    y_title = {"none": "Intensity (counts/s)", "max": "Intensity (max = 1)", "area": "Intensity (area = 1)"}[mode]
    if stacked:
        y_title += ", stacked"
    fig.update_xaxes(title_text=X_TITLE, range=[hi, lo], showgrid=bool(display.get("show_grid")))
    fig.update_yaxes(title_text=y_title, showgrid=bool(display.get("show_grid")), showticklabels=not stacked or mode != "none")
    head = [w for w in (reference_warning(items), aligned_note) if w]
    _layout(fig, f"{line} · {len(items)} sample{'s' if len(items) != 1 else ''}", head)
    notes.append(
        "Solid: surface-only spectra; dashed: a sputtered depth profile (its template cycle)." if any(s.sputtered for s in items)
        else "All spectra are surface-only (no sputtering)."
    )
    return fig, notes


def figure_shares(store: XpsStore, analysis: dict[str, Any], display: dict[str, Any]) -> tuple[go.Figure, list[str]]:
    """The chemical-state shares of one region across samples, matched by chemical-state NAME (an unnamed component stays its own
    group, "S 2p #2 (no name)"): grouped bars per sample, or shares vs potential."""
    ids = list(analysis.get("samples") or [])
    line = str(analysis.get("line") or "")
    if not ids or not line:
        return _message("Choose the XPS samples and a region."), []
    notes: list[str] = []
    rows: list[tuple[XpsAcquisition, str, dict[str, tuple[float, float | None]]]] = []
    states: list[str] = []
    for e in ordered_entries(store, ids):
        key = _region_key(store, e, line)
        if key is None:
            notes.append(f"{e.name} has no {line} region.")
            continue
        shares, why = store.region_shares(e.acq_id, key)
        if not shares:
            notes.append(f"{e.name}: {why or 'no fit'}")
            continue
        if why:
            notes.append(f"{e.name}: {why}")
        d = {}
        for s in shares:
            name = s.state if s.named else f"{s.state} (no name)"
            d[name] = (s.fraction, s.sigma)
            if name not in states:
                states.append(name)
        sputtered = store.main_scope(e.acq_id) == "profile"
        rows.append((e, sample_label(store, e, sputtered, short=True), d))
    if not rows:
        return _message(f"No fitted {line} among the chosen samples (fit it in ③ Fit of each sample)."), notes
    fig = go.Figure()
    by_potential = analysis.get("x_mode") == "potential"
    for i, state in enumerate(states):
        color = get_dataset_color(i)
        xs, ys, err = [], [], []
        for e, label, d in rows:
            if by_potential and e.potential_V is None:
                continue
            v = d.get(state)
            xs.append(e.potential_V if by_potential else label)
            ys.append(100.0 * v[0] if v else (np.nan if by_potential else 0.0))
            err.append(100.0 * v[1] if (v and v[1] is not None) else 0.0)
        kw = {"error_y": {"type": "data", "array": err, "visible": True, "thickness": 1.2, "width": 4}}
        if by_potential:
            fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines+markers", name=state, marker={"size": 8, "color": color},
                                     line={"color": color}, **kw))  # fmt: skip
        else:
            fig.add_trace(go.Bar(x=xs, y=ys, name=state, marker={"color": color}, **kw))
    if by_potential:
        missing = [e.name for e, _l, _d in rows if e.potential_V is None]
        if missing:
            notes.append("No potential (left out): " + ", ".join(missing))
    apply_plotly_publication_theme(fig)
    fig.update_layout(barmode="group")
    fig.update_xaxes(title_text="Potential (V)" if by_potential else "", showgrid=bool(display.get("show_grid")))
    fig.update_yaxes(title_text=f"Share of {line} (%)", range=[0, 105], showgrid=bool(display.get("show_grid")))
    _layout(fig, f"{line}: chemical states by name", [])
    unnamed = [s for s in states if s.endswith("(no name)")]
    if unnamed:
        notes.append("Unnamed components cannot be matched across samples: name them in ③ Fit (State).")
    return fig, notes


def _wrap(text: str, width: int = 70) -> list[str]:
    import textwrap

    return textwrap.wrap(text, width) or [""]


def _layout(fig: go.Figure, title: str, head: list[str]) -> None:
    """Title, then the notes (wrapped, one annotation per line), then the legend (one row per curve), all above the plot area so
    nothing collides with the x-axis title whatever the figure size."""
    lines: list[tuple[str, str]] = []
    for text in head:
        color = "#92400e" if "different energy references" in text else "#475569"
        lines += [(ln, color) for ln in _wrap(text)]
    n = max(len(fig.data), 1)
    legend_h = 22 * n
    top = 40 + 15 * len(lines) + legend_h
    fig.update_layout(
        title={"text": title, "font": {"size": 13}, "x": 0.02, "y": 0.995, "yanchor": "top"},
        margin={"l": 70, "r": 20, "t": top, "b": 56},
        legend={"orientation": "v", "x": 0, "y": 1.0, "yanchor": "bottom", "font": {"size": 11}, "bgcolor": "rgba(255,255,255,0)",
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


def build(store: XpsStore, kind: str, analysis: dict[str, Any], display: dict[str, Any]) -> tuple[go.Figure, list[str]]:
    if kind == "xps_shares":
        return figure_shares(store, analysis, display)
    return figure_regions(store, analysis, display, stacked=kind == "xps_stack")


def auto_title(spec: Any) -> str:
    line = spec.analysis.get("line") or "XPS"
    names = [r.name or r.id for r in spec.experiments]
    shown = ", ".join(names[:3]) + (f" + {len(names) - 3} more" if len(names) > 3 else "")
    return f"{XPS_KIND_LABELS.get(spec.kind, spec.kind)} · {line} · {shown}"


def auto_subtitle(spec: Any) -> str:
    a = spec.analysis
    if spec.kind == "xps_shares":
        return "shares by chemical-state name" + (" vs potential" if a.get("x_mode") == "potential" else "")
    bits = ["data − background" if a.get("show") == "subtracted" else "data", f"normalised: {a.get('normalise', 'none')}"]
    if (a.get("align") or {}).get("mode") == "peak":
        bits.append("aligned")
    return " · ".join(bits)


def render_xps_spec(spec: Any, catalog: Any, result: Any) -> None:
    """Fill a dashboard panel's ``result`` from an XPS spec (the samples' current calibrations, backgrounds and fits)."""
    store = XpsStore(catalog)
    present = [r.id for r in spec.experiments if store.get(r.id) is not None]
    result.title = auto_title(spec)
    result.subtitle = auto_subtitle(spec)
    for r in spec.experiments:
        if r.id not in present:
            result.notes.append(f"XPS sample {r.id}{' (' + r.name + ')' if r.name else ''} no longer exists")
    if not present:
        result.message = "The XPS samples of this plot no longer exist."
        return
    analysis = {**spec.analysis, "samples": present}
    try:
        fig, notes = build(store, spec.kind, analysis, spec.display)
    except Exception as exc:  # a panel never breaks the dashboard: the message says what failed
        logger.exception("XPS panel failed")
        result.message = f"This XPS panel could not be drawn: {exc}"
        return
    result.figure = fig
    result.notes += notes




__all__ = [
    "XPS_KIND_LABELS",
    "XPS_PLOT_TYPES",
    "SampleSpectrum",
    "auto_subtitle",
    "auto_title",
    "build",
    "figure_regions",
    "figure_shares",
    "line_options",
    "ordered_entries",
    "reference_warning",
    "render_xps_spec",
    "spectra",
]
