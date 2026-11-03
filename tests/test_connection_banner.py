"""The "not connected" banner lives in the page template (a pane's script would only run after a connection)."""

from __future__ import annotations

from pathlib import Path

import kabal.ui

TEMPLATE = Path(kabal.ui.__file__).parent / "kabal.html"


def test_the_template_watches_the_websocket_before_panel_connects() -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    preamble = text.split("{% block preamble %}")[1].split("{% endblock %}")[0]
    assert "class KabalWS extends Orig" in preamble  # a subclass: WebSocket.OPEN etc. stay intact for Bokeh
    assert "Not connected to Kabal: reload the page" in preamble
    assert "kabalNoConnectDelayMs || 5000" in preamble and "window.location.reload()" in preamble
