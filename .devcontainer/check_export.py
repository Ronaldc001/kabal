"""Check that the ⤓ Export can render on this machine (run by ``post-create.sh``; also useful by hand: ``uv run python
.devcontainer/check_export.py``). It names the browser kaleido will use (Chrome → Edge → another Chromium, ``kabal.ui.export_browser``)
and renders a small PNG and SVG with it. Exit code 1 when no browser is found or the render fails (Kabal then makes PNG / SVG in the
user's browser and says so; TIFF / PDF need this to work)."""

from __future__ import annotations

import sys

import plotly.graph_objects as go

from kabal.ui.export_browser import server_browser


def main() -> int:
    found = server_browser()
    if found is None:
        print("No Chrome, Edge or Chromium found: the Export dialog will make PNG / SVG in your browser; TIFF / PDF are unavailable.")
        return 1
    print(f"kaleido renders with {found.name}: {found.path}")
    fig = go.Figure(go.Scatter(x=[0, 1, 2], y=[0, 1, 4]))
    try:
        png = fig.to_image(format="png", width=320, height=240, scale=2)
        svg = fig.to_image(format="svg", width=320, height=240)
    except Exception as exc:  # noqa: BLE001  (report any failure of the render: this script is the diagnosis)
        print(f"The render failed: {exc}")
        return 1
    print(f"OK: PNG {len(png)} bytes, SVG {len(svg)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
