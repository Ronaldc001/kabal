"""The recipe of an exported plot, embedded in the file itself (Phase 8d, step F3; design section 7.3).

A **recipe** is JSON: the plot's PlotSpec (what it plots and its look), the style template it was drawn with (a full snapshot, so it can be
drawn again identically even if the template changes), the export settings and the Kabal version. It never contains measured data, only
ids, parameters and the template (rule 7 stays true for shared files).

Where it goes (pure bytes / text in, bytes / text out; no UI or storage imports):

* **SVG**: a ``<metadata>`` element holding ``<kabal:recipe>`` (the JSON as text), plus a ``data-kabal-recipe`` attribute on the root.
* **PNG**: an ``iTXt`` chunk with the keyword ``kabal-recipe`` (UTF-8, uncompressed), after ``IHDR``.
* **PDF**: an incremental update that adds a document-information dictionary with ``/KabalRecipe`` (the JSON as a hex string); the
  original bytes are kept unchanged in front of it.
* **TIFF**: the ``ImageDescription`` tag (written by the UI layer with Pillow; :func:`recipe_from_text` reads it back).

Also the **source data** of a plot as CSV (:func:`series_csv`): wide (an x and a y column per curve, for Origin) or long (one row per point).
"""

from __future__ import annotations

import html
import json
import re
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from kabal.core import tabular as tb
from kabal.core.png_dpi import PNG_SIGNATURE, _chunks, _pack

RECIPE_KEY = "kabal-recipe"
RECIPE_FORMAT = "kabal.plot-recipe/1"
_NS = "https://kabal.local/ns/recipe"


class RecipeError(ValueError):
    """The file holds no readable recipe."""


def make_recipe(
    spec: Mapping[str, Any] | None,
    template: Mapping[str, Any],
    *,
    app_version: str,
    export: Mapping[str, Any] | None = None,
    title: str = "",
) -> dict[str, Any]:
    """The recipe dict: the PlotSpec (as stored), the template snapshot, the export settings, the title and the app version."""
    return {
        "format": RECIPE_FORMAT,
        "kabal_version": app_version,
        "title": title,
        "plot_spec": dict(spec) if spec is not None else None,
        "template": dict(template),
        "export": dict(export or {}),
    }


def recipe_text(recipe: Mapping[str, Any]) -> str:
    """Canonical JSON of a recipe (sorted keys, UTF-8 characters kept)."""
    return json.dumps(recipe, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def recipe_from_text(text: str | bytes | None) -> dict[str, Any]:
    """Parse recipe JSON (as embedded); ``RecipeError`` when it is not one."""
    if text is None:
        raise RecipeError("No recipe in this file.")
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise RecipeError(f"The recipe is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != RECIPE_FORMAT:
        raise RecipeError("This is not a Kabal plot recipe.")
    return data


# ---------------------------------------------------------------------------------------------------------- SVG

_SVG_OPEN = re.compile(r"<svg\b[^>]*>", re.DOTALL)


def embed_svg(svg: str, recipe: Mapping[str, Any]) -> str:
    """``svg`` with the recipe in a ``<metadata>`` element (first child of the root) and a ``data-kabal-recipe`` root attribute."""
    m = _SVG_OPEN.search(svg)
    if m is None:
        raise RecipeError("Not an SVG document.")
    text = recipe_text(recipe)
    opening = m.group(0)
    attr = f' data-kabal-recipe="{html.escape(text, quote=True)}"'
    new_open = opening[:-2] + attr + "/>" if opening.endswith("/>") else opening[:-1] + attr + ">"
    meta = f'<metadata><kabal:recipe xmlns:kabal="{_NS}">{html.escape(text, quote=False)}</kabal:recipe></metadata>'
    return svg[: m.start()] + new_open + meta + svg[m.end() :]


def read_svg_recipe(svg: str | bytes) -> dict[str, Any]:
    if isinstance(svg, bytes):
        svg = svg.decode("utf-8")
    m = re.search(r"<kabal:recipe\b[^>]*>(.*?)</kabal:recipe>", svg, re.DOTALL)
    if m is None:
        raise RecipeError("No recipe in this SVG.")
    return recipe_from_text(html.unescape(m.group(1)))


# ---------------------------------------------------------------------------------------------------------- PNG


def embed_png(data: bytes, recipe: Mapping[str, Any]) -> bytes:
    """``data`` with an ``iTXt`` ``kabal-recipe`` chunk right after ``IHDR`` (an existing one is replaced)."""
    payload = RECIPE_KEY.encode("latin-1") + b"\x00" + b"\x00\x00" + b"\x00" + b"\x00" + recipe_text(recipe).encode("utf-8")
    chunks = [c for c in _chunks(data) if not (c[0] == b"iTXt" and c[1].split(b"\x00", 1)[0] == RECIPE_KEY.encode("latin-1"))]
    return PNG_SIGNATURE + _pack(*chunks[0]) + _pack(b"iTXt", payload) + b"".join(_pack(t, p) for t, p in chunks[1:])


def read_png_recipe(data: bytes) -> dict[str, Any]:
    for ctype, payload in _chunks(data):
        if ctype != b"iTXt":
            continue
        keyword, rest = payload.split(b"\x00", 1)
        if keyword != RECIPE_KEY.encode("latin-1"):
            continue
        compressed, _method = rest[0], rest[1]
        rest = rest[2:]
        _lang, rest = rest.split(b"\x00", 1)
        _translated, text = rest.split(b"\x00", 1)
        return recipe_from_text(zlib.decompress(text) if compressed else text)
    raise RecipeError("No recipe in this PNG.")


# ---------------------------------------------------------------------------------------------------------- PDF

_STARTXREF = re.compile(rb"startxref\s+(\d+)\s+%%EOF\s*$")
_ROOT = re.compile(rb"/Root\s+(\d+)\s+(\d+)\s+R")
_SIZE = re.compile(rb"/Size\s+(\d+)")
_INFO = re.compile(rb"/Info\s+(\d+)\s+(\d+)\s+R")


def _pdf_trailer_values(data: bytes) -> tuple[int, bytes, int, bytes | None]:
    """(offset of the last xref section, its ``/Root`` reference, ``/Size``, ``/Info`` reference) from the end of a PDF."""
    m = _STARTXREF.search(data[-2048:])
    if m is None:
        raise RecipeError("Not a PDF this module can update (no startxref at the end).")
    xref = int(m.group(1))
    tail = data[xref:]
    root = _ROOT.findall(tail[:65536]) or _ROOT.findall(data)
    size = _SIZE.findall(tail[:65536]) or _SIZE.findall(data)
    info = _INFO.findall(tail[:65536])
    if not root or not size:
        raise RecipeError("The PDF trailer has no /Root or /Size.")
    root_ref = root[-1][0] + b" " + root[-1][1] + b" R"
    info_ref = (info[-1][0] + b" " + info[-1][1] + b" R") if info else None
    return xref, root_ref, int(size[-1]), info_ref


def embed_pdf(data: bytes, recipe: Mapping[str, Any]) -> bytes:
    """``data`` followed by an incremental update: a new document-information dictionary (``/Producer``, ``/KabalRecipe``)."""
    prev, root_ref, size, _info = _pdf_trailer_values(data)
    obj_num = size
    body = data if data.endswith(b"\n") else data + b"\n"
    hex_text = recipe_text(recipe).encode("utf-8").hex().upper()
    offset = len(body)
    obj = f"{obj_num} 0 obj\n<< /Producer (Kabal) /KabalRecipe <{hex_text}> >>\nendobj\n".encode("ascii")
    xref_offset = offset + len(obj)
    xref = f"xref\n0 1\n0000000000 65535 f \n{obj_num} 1\n{offset:010d} 00000 n \n".encode("ascii")
    trailer = (
        f"trailer\n<< /Size {obj_num + 1} /Root {root_ref.decode('ascii')} /Info {obj_num} 0 R /Prev {prev} >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    return body + obj + xref + trailer


def read_pdf_recipe(data: bytes) -> dict[str, Any]:
    _prev, _root, _size, info = _pdf_trailer_values(data)
    if info is None:
        raise RecipeError("No document information in this PDF.")
    num = info.split(b" ")[0]
    m = re.search(rb"(?<![0-9])" + num + rb"\s+0\s+obj\s*<<(.*?)>>\s*endobj", data, re.DOTALL)
    if m is None:
        raise RecipeError("The PDF information dictionary was not found.")
    hm = re.search(rb"/KabalRecipe\s*<([0-9A-Fa-f\s]*)>", m.group(1))
    if hm is None:
        raise RecipeError("No recipe in this PDF.")
    return recipe_from_text(bytes.fromhex(re.sub(rb"\s", b"", hm.group(1)).decode("ascii")).decode("utf-8"))


def pdf_page_size_pt(data: bytes) -> tuple[float, float]:
    """Width and height (points) of the first ``/MediaBox`` of a PDF."""
    m = re.search(rb"/MediaBox\s*\[\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s*\]", data)
    if m is None:
        raise RecipeError("No page size in this PDF.")
    x0, y0, x1, y1 = (float(v) for v in m.groups())
    return x1 - x0, y1 - y0


# ---------------------------------------------------------------------------------------------------------- source data


@dataclass
class Series:
    """One plotted curve: its name and points (as drawn), with the axis titles."""

    name: str
    x: Sequence[Any]
    y: Sequence[Any]
    x_title: str = "x"
    y_title: str = "y"
    extra: dict[str, Sequence[Any]] = field(default_factory=dict)


_TAG = re.compile(r"<[^>]+>")
#: a value "not detected" (round 1122c): written as this text in a source table, never as 0
ND = "n.d."


def plain(text: str) -> str:
    """A Plotly title as plain text (``mAh g<sup>−1</sup>`` -> ``mAh g^−1``)."""
    t = re.sub(r"<sup>(.*?)</sup>", r"^\1", str(text or ""))
    t = re.sub(r"<sub>(.*?)</sub>", r"_\1", t)
    return html.unescape(_TAG.sub("", t)).strip()


def series_csv(
    series: Sequence[Series], layout: str = "wide", header: Sequence[str] = (), *, origin: bool = False
) -> str:
    """The CSV text of ``series``: ``wide`` (an x and a y column per curve; rows padded with empty cells) or ``long`` (curve, x, y).

    Numbers are plain Python floats at full precision (empty cells for NaN) and headers plain text (``Li2P``, never ``Li_2P``),
    both from :mod:`kabal.core.tabular`. ``header`` lines are written first, each prefixed with ``#`` (empty by default: Origin and
    pandas read the table without them). With ``origin`` the column names are three header rows: Long Name, Units, Comments.
    A series' ``extra`` columns (e.g. the upper bound of a not-detected value) follow its y column."""
    if layout == "long":
        keys: list[str] = []
        for s in series:
            keys += [k for k in s.extra if k not in keys]
        xl, xu = tb.split_unit(series[0].x_title) if series else ("x", "")
        yl, yu = tb.split_unit(series[0].y_title) if series else ("y", "")
        rows = [
            [tb.plain_header(s.name), x, y, *[s.extra[k][i] if k in s.extra and i < len(s.extra[k]) else "" for k in keys]]
            for s in series
            for i, (x, y) in enumerate(zip(s.x, s.y, strict=False))
        ]
        names = ["curve", xl, yl, *keys]
        units = ["", xu, yu, *[""] * len(keys)]
        three = [names, units, [""] * len(names)] if origin else None
        if not origin and (xu or yu):
            names = ["curve", f"{xl} ({xu})" if xu else xl, f"{yl} ({yu})" if yu else yl, *keys]
        return tb.csv_table(names, rows, metadata=header, origin=three)
    names: list[str] = []
    units: list[str] = []
    notes: list[str] = []
    for s in series:
        sn = tb.plain_header(s.name)
        for title in (s.x_title, s.y_title):
            q, u = tb.split_unit(title)
            names.append(f"{sn} · {q}" if not origin else q)
            units.append(u)
            notes.append(sn)
        for k in s.extra:
            names.append(f"{sn} · {k}" if not origin else k)
            units.append("")
            notes.append(sn)
    if not origin:
        names = [f"{n} ({u})" if u else n for n, u in zip(names, units, strict=True)]
    n = max((len(s.x) for s in series), default=0)
    rows = []
    for i in range(n):
        row: list[Any] = []
        for s in series:
            row += [s.x[i] if i < len(s.x) else "", s.y[i] if i < len(s.y) else ""]
            row += [v[i] if i < len(v) else "" for v in s.extra.values()]
        rows.append(row)
    return tb.csv_table(names, rows, metadata=header, origin=[names, units, notes] if origin else None)
