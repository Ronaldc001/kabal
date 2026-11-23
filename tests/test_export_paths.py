"""Export quality, also where Kabal runs on a remote server (GitHub Codespaces), 2026-11-19:

* the plots' camera button saves at the active template's size and dpi (PNG, or SVG when the template says so);
* the server browser for kaleido is searched Chrome → Edge → another Chromium and handed to kaleido;
* without one, the Export dialog makes PNG / SVG in the user's browser at the template's size and dpi and says so; TIFF / PDF are
  unavailable then (they need the server path).
No browser is started here (the browser-side path is checked in ``test_visual_export_paths.py``)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from kabal.core import figure_template as ft
from kabal.ui import app_style
from kabal.ui import export_browser as eb
from kabal.ui.app_style import AppStyle, StyledPlotly
from kabal.ui.export_dialog import NO_SERVER_BROWSER, ExportDialog, ExportRequest
from kabal.ui.plot_style import build_profile_figure
from tests.test_export_f3 import _trace


def test_the_camera_button_saves_at_the_template_size_and_dpi_png_or_svg() -> None:
    tpl = ft.SCREEN_BASELINE
    tpl = replace(tpl, figure=replace(tpl.figure, width_cm=8.5, aspect="4:3"), export=replace(tpl.export, dpi=300))
    opts = ft.camera_options(tpl, "cell")
    assert (opts["format"], opts["width"], opts["height"], opts["filename"]) == ("png", 321, 241, "cell")
    assert opts["scale"] == pytest.approx(ft.export_pixels(8.5, 300) / 321, abs=1e-3)  # 1004 px wide = 300 dpi at 8.5 cm
    opts = ft.camera_options(replace(tpl, export=replace(tpl.export, dpi=600)))
    assert opts["scale"] == pytest.approx(2008 / 321, abs=1e-3)
    svg = ft.camera_options(replace(tpl, export=replace(tpl.export, camera_format="svg")))
    assert svg["format"] == "svg" and svg["scale"] == 1.0
    # every pane carries the camera options of 1123k: the plot as on screen, PNG, 4x, named after the plot (whatever the template)
    app_style.set_active_style(AppStyle(template=tpl), refresh=False)
    try:
        pane = StyledPlotly(None, style_label="Voltage profile")
        assert pane.config["toImageButtonOptions"] == {"format": "png", "scale": 4, "width": None, "height": None, "filename": "Voltage_profile"}
        app_style.set_active_style(AppStyle(template=replace(tpl, export=replace(tpl.export, camera_format="svg"))), refresh=False)
        pane.apply_camera_options()
        assert pane.config["toImageButtonOptions"]["format"] == "png" and pane.config["toImageButtonOptions"]["width"] is None
    finally:
        app_style.set_active_style(AppStyle(), refresh=False)
    # stored with the template; a template saved before (no camera_format) reads as PNG
    svg_tpl = replace(tpl, export=replace(tpl.export, camera_format="svg"))
    assert ft.from_dict(svg_tpl.to_dict())[0].export.camera_format == "svg"
    old = svg_tpl.to_dict()
    old["export"].pop("camera_format")
    assert ft.from_dict(old)[0].export.camera_format == "png"


def _exe(tmp_path: Path, name: str) -> str:
    p = tmp_path / name
    p.write_text("#!/bin/sh\n", encoding="utf-8")
    p.chmod(0o755)
    return str(p)


def test_the_server_browser_is_chrome_then_edge_then_another_chromium(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BROWSER_PATH", raising=False)
    monkeypatch.setattr(eb, "_typical_paths", lambda key: ())
    monkeypatch.setattr(eb, "_kaleido_download", lambda: None)
    have: dict[str, str] = {}
    monkeypatch.setattr(eb.shutil, "which", lambda name: have.get(name))
    assert eb.find_server_browser() is None
    have["chromium"] = _exe(tmp_path, "chromium")
    assert eb.find_server_browser().name == "Chromium"
    have["msedge"] = _exe(tmp_path, "msedge")
    assert eb.find_server_browser().name == "Microsoft Edge"  # Edge before another Chromium
    have["google-chrome"] = _exe(tmp_path, "google-chrome")
    found = eb.server_browser()
    assert found is not None and found.name == "Google Chrome"
    import os

    assert os.environ["BROWSER_PATH"] == found.path  # kaleido uses the same browser
    monkeypatch.setenv("BROWSER_PATH", have["msedge"])  # the user's own choice wins
    assert eb.find_server_browser().path == have["msedge"]


def _dialog_for_profile() -> ExportDialog:
    app_style.set_active_style(AppStyle(), refresh=False)
    pane = StyledPlotly(build_profile_figure(traces=[_trace("A", 1, "charge")], is_single_exp=True), style_label="Voltage profile")
    d = ExportDialog(lambda: {"Current look": ft.SCREEN_BASELINE}, lambda: ft.SCREEN_BASELINE, lambda: None)
    d.open_for(ExportRequest(lambda: pane, None, "Cell A profile"))
    return d


def test_without_a_server_browser_png_and_svg_are_made_in_the_users_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eb, "server_browser", lambda: None)
    d = _dialog_for_profile()
    assert d.browser_buttons["png"].visible and d.browser_buttons["svg"].visible
    assert not d.downloads["png"].visible and not d.downloads["svg"].visible
    assert d.downloads["pdf"].disabled and d.downloads["tiff"].disabled and d.copy_btn.disabled
    assert NO_SERVER_BROWSER.split(":")[0] in d.path_note.object and "no recipe" in d.files_label.object
    job = d.browser_job("png")
    assert (job["width"], job["height"]) == (321, 241) and job["scale"] == pytest.approx(2008 / 321, abs=1e-3)  # 600 dpi
    assert job["filename"] == "Cell_A_profile.png" and job["pixels"].startswith("2008 ×") and job["figure"]["data"]
    d.answer_browser_export("svg:123")
    token, _, body = d._bx_src.value.partition("|")
    assert token == "123" and json.loads(body)["format"] == "svg" and json.loads(body)["scale"] == 1.0
    d._bx_result.value = "ok:png:2008 × 1506 px|1"
    assert "made in your browser" in d.status.object and "no Chrome, Edge or Chromium on the server" in d.status.object


def test_with_a_server_browser_the_files_say_which_browser_rendered_them(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eb, "server_browser", lambda: eb.ServerBrowser("Microsoft Edge", "C:/edge/msedge.exe"))
    d = _dialog_for_profile()
    assert not any(b.visible for b in d.browser_buttons.values()) and d.downloads["png"].visible and not d.downloads["pdf"].disabled
    assert "kaleido with Microsoft Edge" in d.path_note.object
