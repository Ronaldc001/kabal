"""The look of a profile / dQ/dV figure in "Separate" branch mode (round 1123b, ``core.analysis.branch_cycles``).

One pass after the builder (and after Compare's series look), used by every view (Experiment card, Analyze, Compare, Dashboard):
every half-cycle curve becomes a curve of its own with a legend entry "Cycle 1 · discharge", so its colour, line style and legend name
can be set in the Style panel and with "✎ Edit legend" (its key is ``meta.kabal_key``, ``app_style.trace_key``):

* one experiment (coloured by cycle): key = the label ("Cycle 1 · discharge"); the cycle colour bar is dropped, the legend names them;
* a comparison: key = ``<series key>@Cycle 1 · discharge``, grouped under the experiment (legend group title = its display name).

The colour stays the builder's (per cycle as before); charge is solid and discharge dashed by default (a post-rate dash is kept).
"""

from __future__ import annotations

from typing import Any

import plotly.graph_objects as go

from kabal.core.analysis.branch_cycles import BRANCHES, BranchSelection, branch_label


def _branch_of(trace: Any) -> tuple[str, int, str] | None:
    """(display name, cycle, direction) of a half-cycle curve (profile / dQ/dV hover data), None for anything else."""
    if not isinstance(trace, (go.Scatter, go.Scattergl)) or "lines" not in str(trace.mode or ""):
        return None
    data = getattr(trace, "customdata", None)
    try:
        if data is None or not len(data) or len(data[0]) < 4:
            return None
        direction = str(data[0][2]).strip().lower()
        if direction not in BRANCHES:
            return None
        return str(data[0][0]), int(float(str(data[0][1]))), direction
    except (TypeError, ValueError, IndexError):
        return None


def _is_placeholder(trace: Any) -> bool:
    x = getattr(trace, "x", None)
    return x is None or len(x) == 0 or all(v is None for v in x)


def _is_colorbar(trace: Any) -> bool:
    marker = getattr(trace, "marker", None)
    return _is_placeholder(trace) and marker is not None and bool(getattr(marker, "showscale", False))


def apply_branch_look(fig: go.Figure, *, single: bool, is_dashboard: bool = False) -> go.Figure:
    """``fig`` with one legend entry per drawn branch (module docstring); a new figure. ``single``: one experiment coloured by cycle."""
    if fig is None:
        return fig
    curves = [(tr, info) for tr in fig.data if (info := _branch_of(tr)) is not None and not _is_placeholder(tr)]
    if not curves:
        return fig
    data: list[Any] = []
    for tr in fig.data:
        if single and _is_colorbar(tr):
            continue  # the cycles are named in the legend now
        if _is_placeholder(tr) and tr.showlegend:
            tr.showlegend = (
                False  # the builder's experiment and Charge / Discharge keys: each entry names its branch now
            )
        data.append(tr)
    seen: set[str] = set()
    titled: set[str] = set()
    groups = list(dict.fromkeys(str(tr.legendgroup or "") for tr, _info in curves))  # experiments in drawing order
    ordered = sorted(
        curves,
        key=lambda c: (0 if single else groups.index(str(c[0].legendgroup or "")), c[1][1], BRANCHES.index(c[1][2])),
    )
    for rank, (tr, (name, cycle, direction)) in enumerate(ordered):
        meta = dict(tr.meta) if isinstance(tr.meta, dict) else {}
        label = branch_label(cycle, direction)
        if single:
            key, group, group_label = label, "", ""
        else:
            group = str(meta.get("kabal_group") or tr.legendgroup or name)
            key = f"{meta.get('kabal_key') or group}@{label}"
            group_label = str(meta.get("kabal_group_label") or name)
        meta.update(kabal_key=key, kabal_label=label, kabal_group=group, kabal_group_label=group_label)
        tr.meta = meta
        tr.name = label
        tr.legendrank = 1000 + rank
        tr.showlegend = key not in seen  # a cycle with two half-cycles of one direction keeps one entry
        seen.add(key)
        if not single and tr.showlegend and group not in titled:
            tr.legendgrouptitle = {"text": group_label}
            titled.add(group)
        dash = tr.line.dash if tr.line is not None else None
        if direction == "discharge" and dash in (None, "solid"):
            tr.line.dash = "dash"
        elif direction == "charge" and dash is None:
            tr.line.dash = "solid"
    out = go.Figure(data=data, layout=fig.layout)
    _place_legend(out, [tr for tr, _ in curves], is_dashboard)
    return out


def _place_legend(fig: go.Figure, curves: list[Any], is_dashboard: bool) -> None:
    """Show the legend where it covers no data (``plot_style.choose_legend_placement``, as the builders place theirs)."""
    from kabal.ui.plot_style import choose_legend_placement

    entries = [tr for tr in fig.data if tr.showlegend]
    x_rng = list(fig.layout.xaxis.range) if fig.layout.xaxis.range is not None else None
    y_rng = list(fig.layout.yaxis.range) if fig.layout.yaxis.range is not None else None
    pts = [(list(tr.x), list(tr.y)) for tr in curves if tr.x is not None and tr.y is not None]
    if x_rng is None or y_rng is None:
        xs = [float(v) for x, _ in pts for v in x if v is not None]
        ys = [float(v) for _, y in pts for v in y if v is not None]
        x_rng = x_rng or ([min(xs), max(xs)] if xs else [0.0, 1.0])
        y_rng = y_rng or ([min(ys), max(ys)] if ys else [0.0, 1.0])
    font = (
        fig.layout.legend.font.size
        if fig.layout.legend and fig.layout.legend.font and fig.layout.legend.font.size
        else 11.0
    )
    titles = [str(getattr(tr.legendgrouptitle, "text", "") or "") for tr in entries if tr.legendgrouptitle is not None]
    placement = choose_legend_placement(
        traces_pts=pts, x_range=x_rng, y_range=y_rng, n_entries=len(entries) + len([t for t in titles if t]),
        longest_label_len=max([len(str(tr.name or "")) for tr in entries] + [len(t) for t in titles], default=0),
        font_size_px=float(font), plot_width_px=450.0 if is_dashboard else 650.0, plot_height_px=340.0 if is_dashboard else 450.0,
    )  # fmt: skip
    layout: dict[str, Any] = {"showlegend": placement["showlegend"]}
    if placement["showlegend"] and placement.get("legend"):
        layout["legend"] = {
            **placement["legend"],
            "groupclick": "toggleitem",
        }  # a click hides one branch, not the experiment
    margin = fig.layout.margin
    if placement.get("right_margin") and margin is not None:
        layout["margin_r"] = max(int(margin.r or 0), int(placement["right_margin"]))
    if placement.get("top_margin") and margin is not None:
        layout["margin_t"] = max(int(margin.t or 0), int(placement["top_margin"]))
    fig.update_layout(**layout)


def host_branches(host: Any) -> BranchSelection:
    """The branch selection a view holds (``branch_mode`` / ``branch_charge`` / ``branch_discharge``; "Same for both" when absent)."""
    from kabal.core.analysis.branch_cycles import selection_of

    return selection_of(
        {
            "mode": getattr(host, "branch_mode", "same"),
            "charge": getattr(host, "branch_charge", ""),
            "discharge": getattr(host, "branch_discharge", ""),
        }
    )


def init_host_branches(host: Any) -> None:
    """The branch state of a new view: "Same for both", both picks empty."""
    host.branch_mode = "same"
    host.branch_charge = ""
    host.branch_discharge = ""
