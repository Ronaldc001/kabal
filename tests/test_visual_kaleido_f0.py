"""Phase 8d step F0: kaleido 1.5.0 on this PC. Exports a voltage profile, a Nyquist plot and an XRD pattern (the synthetic samples styled
with the ``Single column (8.5 cm)`` template) to SVG, PNG (600 dpi) and PDF, and writes what was measured to
``test-artifacts/f0_kaleido/f0_report.md`` (browser found, start time, first / repeated export time, file sizes, SVG text checks).

Marked ``visual`` because kaleido drives a headless Chrome (GEMINI.md rule 16): run it with ``uv run pytest -m visual tests/test_visual_kaleido_f0.py``.
The server is always stopped in a ``finally``. Nothing here asserts a time or a size: they are measured and reported, never guessed.
"""

from __future__ import annotations

import re
import statistics
import struct
import time
import xml.etree.ElementTree as ET
from collections.abc import Generator
from pathlib import Path
from typing import Any

import kaleido
import plotly.graph_objects as go
import pytest
from choreographer.browsers.chromium import Chromium

from kabal.core import figure_template as ft
from kabal.ui import figure_samples as samples
from kabal.ui.figure_style import apply_template, figure_size_px

pytestmark = [pytest.mark.visual]

OUT = Path("test-artifacts") / "f0_kaleido"
PANELS = {"profile": samples.voltage_profile, "nyquist": samples.nyquist, "xrd": samples.xrd_pattern}
TEMPLATE = ft.BUILTIN_TEMPLATES[1]  # Single column (8.5 cm)
REPEATS = 2

#: filled by the tests, written to the report by the last one
STATE: dict[str, Any] = {"browser": None, "start_s": None, "rows": [], "svg": {}, "png": {}, "pdf": {}, "edge": "not run"}


def _panel(name: str) -> go.Figure:
    return apply_template(PANELS[name](), TEMPLATE, 1.0)


@pytest.fixture(scope="module")
def server() -> Generator[None, None, None]:
    OUT.mkdir(parents=True, exist_ok=True)
    STATE["browser"] = Chromium.find_browser(skip_local=False)  # the same search kaleido runs when it starts
    t0 = time.perf_counter()
    kaleido.start_sync_server(silence_warnings=True)
    STATE["start_s"] = time.perf_counter() - t0
    try:
        yield
    finally:
        kaleido.stop_sync_server(silence_warnings=True)


def _export(fig: go.Figure, fmt: str, path: Path, scale: float = 1.0) -> tuple[float, int]:
    w, h = figure_size_px(TEMPLATE, 1.0)
    t0 = time.perf_counter()
    fig.write_image(str(path), format=fmt, width=w, height=h, scale=scale)
    return time.perf_counter() - t0, path.stat().st_size


def _run_format(fmt: str, scale: float = 1.0) -> None:
    for name in PANELS:
        fig = _panel(name)
        path = OUT / f"{name}.{fmt}"
        times: list[float] = []
        size = 0
        for _ in range(1 + REPEATS):
            dt, size = _export(fig, fmt, path, scale)
            times.append(dt)
        STATE["rows"].append({"panel": name, "format": fmt, "first_s": times[0], "repeat_s": times[1:], "bytes": size})
        assert size > 0


def test_browser_is_found(server: None) -> None:
    assert STATE["browser"], "kaleido found no Chrome / Edge on this PC"
    assert Path(STATE["browser"]).exists()


def test_svg_export_keeps_text_as_text(server: None) -> None:
    _run_format("svg")
    for name in PANELS:
        text = (OUT / f"{name}.svg").read_text(encoding="utf-8")
        root = ET.fromstring(text)
        ns = "{http://www.w3.org/2000/svg}"
        texts = [("".join(e.itertext())).strip() for e in root.iter(f"{ns}text")]
        fams = sorted(set(re.findall(r"font-family:\s*([^;\"]+)", text)))
        STATE["svg"][name] = {
            "text_elements": len(texts), "images": len(list(root.iter(f"{ns}image"))), "paths": len(list(root.iter(f"{ns}path"))),
            "tspans": len(list(root.iter(f"{ns}tspan"))), "font_families": fams, "has_baseline_shift": "baseline-shift" in text,
            "has_clip_path": "clip-path" in text, "nested_svg": len(list(root.iter(f"{ns}svg"))) - 1,
            "sample_texts": texts[:6],
        }  # fmt: skip
        assert len(texts) > 0, "no <text> elements: the text was drawn as paths"
        assert STATE["svg"][name]["images"] == 0, "a raster <image> is inside the SVG (WebGL trace?)"
        assert any("Arial" in f for f in fams), fams


def test_png_export_at_600_dpi(server: None) -> None:
    w, _h = figure_size_px(TEMPLATE, 1.0)
    target = ft.export_pixels(TEMPLATE.figure.width_cm, 600)
    scale = target / w
    _run_format("png", scale)
    for name in PANELS:
        data = (OUT / f"{name}.png").read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        pw, ph = struct.unpack(">II", data[16:24])
        STATE["png"][name] = {"width": pw, "height": ph, "target_width": target, "has_pHYs": b"pHYs" in data}
        assert pw == target, (pw, target)


def test_pdf_export(server: None) -> None:
    _run_format("pdf")
    for name in PANELS:
        data = (OUT / f"{name}.pdf").read_bytes()
        assert data.startswith(b"%PDF")
        m = re.search(rb"/MediaBox\s*\[\s*([\d.\s-]+)\]", data)
        STATE["pdf"][name] = {"media_box": m.group(1).decode().split() if m else None, "contains_axis_text": b"Intensity" in data}


EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


def test_edge_can_be_driven_too(server: None) -> None:
    """The same SVG export through Microsoft Edge (kaleido's ``path`` option); skipped on a PC without Edge."""
    if not EDGE.exists():
        pytest.skip("Edge not installed at the usual path")
    kaleido.stop_sync_server(silence_warnings=True)
    try:
        kaleido.start_sync_server(silence_warnings=True, path=str(EDGE))
        times = []
        for _ in range(3):
            dt, size = _export(_panel("profile"), "svg", OUT / "profile_edge.svg")
            times.append(dt)
        text = (OUT / "profile_edge.svg").read_text(encoding="utf-8")
        STATE["edge"] = {"times_s": times, "bytes": size, "has_text": "<text" in text}
        assert "<text" in text
    finally:
        kaleido.stop_sync_server(silence_warnings=True)


def test_write_report(server: None) -> None:
    rows = STATE["rows"]
    lines = [
        "# F0 report — kaleido 1.5.0 on this PC (measured by tests/test_visual_kaleido_f0.py)",
        "",
        f"* Browser kaleido used: `{STATE['browser']}`",
        f"* `kaleido.start_sync_server()` returned after {STATE['start_s']:.2f} s (the browser starts in the background; the first export in the table includes the rest of the start-up)",
        f"* Template: {TEMPLATE.name}; figure {ft.cm_to_px(TEMPLATE.figure.width_cm):.1f} px wide at 96 dpi; each export repeated {REPEATS}x after the first",
        "",
        "| panel | format | first export (s) | repeats (s) | median repeat (s) | file size (KiB) |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        rep = r["repeat_s"]
        lines.append(
            f"| {r['panel']} | {r['format']} | {r['first_s']:.2f} | {', '.join(f'{x:.2f}' for x in rep)} | "
            f"{statistics.median(rep):.2f} | {r['bytes'] / 1024:.1f} |"
        )
    lines += ["", "## SVG checks (read from the files)", ""]
    for name, d in STATE["svg"].items():
        lines.append(f"* {name}: {d}")
    lines += ["", "## PNG checks", ""]
    lines += [f"* {name}: {d}" for name, d in STATE["png"].items()]
    lines += ["", "## PDF checks", ""]
    lines += [f"* {name}: {d}" for name, d in STATE["pdf"].items()]
    lines += ["", "## Microsoft Edge (kaleido `path=` option)", "", f"* {STATE.get('edge', 'not run')}"]
    (OUT / "f0_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert (OUT / "f0_report.md").exists()
