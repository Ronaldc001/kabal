"""The texts of one plot apart from its data (2026-11-21, second round): the plot title, the axis titles and the labels of a sample axis.

Pure logic (no Plotly, Panel or DuckDB). What the user sets is part of the plot's **look** (``ui.app_style.PlotLook.text``) and is stored
in the PlotSpec as ``plot_text``; only what differs from the plot as built is kept:

* ``show_title`` (``True`` only): plots carry **no title** by default, on screen and in every export (a title overlapped the plot in
  exports); the description goes into the downloaded file name instead (:func:`file_stem`).
* ``axis_titles``: ``{"x" | "y": text}`` (every axis of that letter that has a title as built) and ``{"xaxis2": text, ...}`` (one axis, as
  edited by a click on its title in "✎ Edit legend" mode; it wins over the letter).
* ``label_mode``: what the ticks of a **sample axis** (bars or points per sample) say: :data:`LABEL_MODES`; the default (state + potential)
  is not stored.
* ``sample_labels``: ``{sample key: text}``, one label typed per sample (wins over the mode).

A figure marks its sample axis with :func:`sample_axis_meta` (in ``layout.meta``): the tick value of each sample and its label in every
mode, so the look can relabel it after the build (screen and exports) without building the figure again.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

#: what a sample-axis tick says (as the XRD "Label text": ``core.xrd.path.LABEL_TEXTS``)
LABEL_MODES = ("state_potential", "potential", "display_name", "full_name")
LABEL_MODE_LABELS = {"State + potential": "state_potential", "Potential only": "potential", "Display name": "display_name", "Full name": "full_name"}
DEFAULT_LABEL_MODE = "state_potential"
#: the key of the sample-axis description in ``layout.meta``
SAMPLE_AXIS_META = "kabal_sample_axis"
MAX_TEXT = 160
MAX_SAMPLES = 400
_AXIS_KEY = re.compile(r"^(x|y)(axis\d*)?$")
AMBER = "#b45309"


def clean_text(value: Any) -> str:
    """One line of text (an axis title or a sample label): whitespace collapsed, at most :data:`MAX_TEXT` characters; ``<br>`` and line
    breaks are kept as ``<br>`` (a two-line axis title)."""
    if not isinstance(value, str):
        return ""
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    for br in ("<br/>", "<br />", "<BR>"):
        text = text.replace(br, "<br>")
    parts = [" ".join(p.split()) for p in text.replace("\n", "<br>").split("<br>")]
    return "<br>".join(p for p in parts if p)[:MAX_TEXT].strip()


def clean_plot_text(raw: Any) -> dict[str, Any]:
    """A plot's texts read from JSON (see the module doc). Only valid parts that differ from the plot as built are kept; ``{}`` = as built
    (no title, the builder's axis titles and labels)."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    if raw.get("show_title") is True:
        out["show_title"] = True
    titles = raw.get("axis_titles")
    if isinstance(titles, Mapping):
        clean = {str(k): clean_text(v) for k, v in titles.items() if isinstance(k, str) and _AXIS_KEY.match(k)}
        clean = {k: v for k, v in clean.items() if v}
        if clean:
            out["axis_titles"] = dict(sorted(clean.items()))
    mode = raw.get("label_mode")
    if mode in LABEL_MODES and mode != DEFAULT_LABEL_MODE:
        out["label_mode"] = mode
    labels = raw.get("sample_labels")
    if isinstance(labels, Mapping):
        clean = {str(k): clean_text(v) for k, v in labels.items() if isinstance(k, str) and k}
        clean = {k: v for k, v in list(clean.items())[:MAX_SAMPLES] if v}
        if clean:
            out["sample_labels"] = dict(sorted(clean.items()))
    return out


def axis_title_for(text: Mapping[str, Any], axis_name: str, built: str) -> str | None:
    """The title the axis ``axis_name`` (``xaxis``, ``yaxis2``) is drawn with, or None to keep ``built``. The axis's own entry wins;
    the letter's entry (``x`` / ``y``) applies to the axes that have a title as built (and always to the main axis)."""
    titles = text.get("axis_titles") or {}
    if axis_name in titles:
        return titles[axis_name]
    letter = axis_name[:1]
    if letter in titles and (built or axis_name in ("xaxis", "yaxis")):
        return titles[letter]
    return None


# ---------------------------------------------------------------------------------------------------------- sample axes


def sample_axis_meta(
    axis: str, items: Sequence[Mapping[str, Any]], mode: str | None = None, max_chars: int | None = None
) -> dict[str, Any]:
    """The ``layout.meta`` entry of a sample axis: ``axis`` (``x`` / ``y``) and per sample ``key`` (stable id), ``tick`` (the value it is
    drawn at: a category or a number), ``labels`` (``{mode: text}`` for :data:`LABEL_MODES`) and ``amber`` (its state is missing).

    ``mode`` (2026-11-21, second round): the label mode chosen by the plot's own control (the XRD cascade and heatmap have one); it then
    wins over the look's ``label_mode`` and the Style panel offers only the per-sample labels. ``max_chars``: labels in a mode are cut to
    that length with "…" (typed labels never are)."""
    rows = []
    for it in items:
        labels = {m: str((it.get("labels") or {}).get(m) or "") for m in LABEL_MODES}
        rows.append({"key": str(it["key"]), "tick": it["tick"], "labels": labels, "amber": bool(it.get("amber"))})
    desc: dict[str, Any] = {"axis": axis, "items": rows}
    if mode in LABEL_MODES:
        desc["mode"] = mode
    if max_chars:
        desc["max_chars"] = int(max_chars)
    return {SAMPLE_AXIS_META: desc}


def fixed_mode(meta: Mapping[str, Any] | None) -> str | None:
    """The label mode a figure's own control fixed for its sample axis (:func:`sample_axis_meta` ``mode``), else None."""
    desc = meta.get(SAMPLE_AXIS_META) if isinstance(meta, Mapping) else None
    mode = desc.get("mode") if isinstance(desc, Mapping) else None
    return mode if mode in LABEL_MODES else None


def _cut(text: str, n: int | None) -> str:
    return text if not n or len(text) <= n else text[: n - 1].rstrip() + "…"


def sample_ticks(meta: Mapping[str, Any], text: Mapping[str, Any], *, html: bool = True) -> tuple[str, list[Any], list[str]] | None:
    """``(axis letter, tick values, tick texts)`` of a sample axis described by ``meta`` (a figure's ``layout.meta``) with the plot's
    texts ``text``: each sample's typed label, else its label in the chosen mode (the display name when that mode has none). Amber
    labels are wrapped in a coloured span when ``html``. None when the figure has no sample axis."""
    desc = meta.get(SAMPLE_AXIS_META) if isinstance(meta, Mapping) else None
    if not isinstance(desc, Mapping) or not desc.get("items"):
        return None
    mode = fixed_mode(meta) or text.get("label_mode") or DEFAULT_LABEL_MODE
    typed = text.get("sample_labels") or {}
    cut = desc.get("max_chars")
    vals, texts = [], []
    for it in desc["items"]:
        labels = it.get("labels") or {}
        label = typed.get(it["key"]) or _cut(labels.get(mode) or labels.get("display_name") or it["key"], cut)
        if html and it.get("amber") and it["key"] not in typed and mode in ("state_potential", "potential"):
            label = f"<span style='color:{AMBER}'>{label}</span>"
        vals.append(it["tick"])
        texts.append(label)
    return str(desc.get("axis") or "x"), vals, texts


def sample_rows(meta: Mapping[str, Any], mode: str = DEFAULT_LABEL_MODE) -> list[tuple[str, str]]:
    """``[(sample key, its label in ``mode``)]`` of a figure's sample axis (the "Sample labels" fields: key and placeholder), in the order
    the plot reads: left to right on an x axis, top down on a y axis (2026-11-21, third round)."""
    desc = meta.get(SAMPLE_AXIS_META) if isinstance(meta, Mapping) else None
    if not isinstance(desc, Mapping):
        return []
    items = list(desc.get("items") or [])
    if desc.get("axis") == "y" and all(isinstance(it.get("tick"), (int, float)) for it in items):
        items.sort(key=lambda it: -float(it["tick"]))
    out = []
    for it in items:
        labels = it.get("labels") or {}
        out.append((str(it["key"]), str(labels.get(mode) or labels.get("display_name") or it["key"])))
    return out


# ---------------------------------------------------------------------------------------------------------- file names

_TAGS = re.compile(r"<[^>]+>")
_LINE = re.compile(r"\b([A-Z][a-z]?) (\d[spdf](?:\d/\d)?)\b")
_BREAKS = re.compile(r"\s*(?:[·•—–:;,|()\[\]{}]|\s-\s)\s*")


def plain(text: Any) -> str:
    """``text`` without HTML tags (``<br>`` = a space), sub / superscript markup and entities, whitespace collapsed."""
    if not isinstance(text, str):
        return ""
    t = re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE)
    t = _TAGS.sub("", t)
    t = t.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&nbsp;", " ")
    return " ".join(t.split())


def file_stem(description: Any, fallback: str = "kabal_plot", max_len: int = 90) -> str:
    """A file name (without extension) from a plot's description: ``S 2p chemical states vs reaction path`` ->
    ``S2p_chemical-states_vs-reaction-path``.

    Rules: an XPS line (``S 2p``, ``Cl 2p3/2``) is written without its space; separators (``·``, ``:``, ``,``, ``—``, brackets) and
    every word holding a digit start a new part, as does ``vs``; parts are joined by ``_`` and the words of a part by ``-``; a
    capitalised ordinary word is written in lower case (acronyms and formulas such as ``LPSCl`` or ``Li2S`` are kept); characters that
    are not allowed in file names are dropped. ``fallback`` when nothing is left."""
    text = _LINE.sub(lambda m: m.group(1) + m.group(2).replace("/", "-"), plain(description))
    parts: list[list[str]] = []
    for chunk in _BREAKS.split(text):
        run: list[str] = []
        for word in chunk.split():
            w = re.sub(r"[^\w\-.+]+", "", word, flags=re.UNICODE).strip(".-")
            if not w:
                continue
            if re.fullmatch(r"[A-Z][a-z]+", w):
                w = w.lower()
            if any(ch.isdigit() for ch in w):
                if run:
                    parts.append(run)
                parts.append([w])
                run = []
            elif w.lower() == "vs":
                if run:
                    parts.append(run)
                run = ["vs"]
            else:
                run.append(w)
        if run:
            parts.append(run)
    stem = "_".join("-".join(p) for p in parts if p)
    stem = re.sub(r"_+", "_", stem).strip("._-")[:max_len].rstrip("._-")
    return stem or fallback


__all__ = [
    "DEFAULT_LABEL_MODE",
    "LABEL_MODES",
    "LABEL_MODE_LABELS",
    "SAMPLE_AXIS_META",
    "axis_title_for",
    "clean_plot_text",
    "clean_text",
    "file_stem",
    "plain",
    "sample_axis_meta",
    "sample_rows",
    "sample_ticks",
]
