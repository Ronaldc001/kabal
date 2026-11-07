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


def test_closing_the_window_asks_and_the_apps_own_reloads_do_not() -> None:
    """beforeunload (the browser's generic dialog) is armed in the preamble; the Reload button goes through ``kabalReload`` which lifts
    it for that one reload. Behaviour in a real browser: ``tests/test_visual_confirm_close.py``."""
    text = TEMPLATE.read_text(encoding="utf-8")
    preamble = text.split("{% block preamble %}")[1].split("{% endblock %}")[0]
    assert "addEventListener('beforeunload'" in preamble and "e.preventDefault()" in preamble and "e.returnValue = ''" in preamble
    assert "window.kabalReload = function" in preamble and "window.kabalAllowUnload = true" in preamble
    assert "addEventListener('click', function () { window.kabalReload(); })" in preamble  # the banner's button
    assert "window.location.reload();" in preamble.split("window.kabalReload = function")[1].split("};")[0]  # the only raw reload
    # the idle-disconnect Reconnect button lives in the template (a script inside an HTML pane of the app never runs)
    assert "getElementById('kabal-reconnect-btn').addEventListener('click', function () { window.kabalReload(); })" in preamble
    app_text = (Path(kabal.ui.__file__).parent / "app.py").read_text(encoding="utf-8")
    assert "kabal-reconnect-btn" not in app_text
