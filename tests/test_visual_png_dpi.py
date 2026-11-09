"""A real kaleido PNG export of the 8.5 cm template at 600 dpi carries the dpi tag and reads back as 8.5 cm (GEMINI.md rule 16: kaleido drives a browser)."""

from __future__ import annotations

from pathlib import Path

import kaleido
import pytest

from kabal.core import figure_template as ft
from kabal.core.png_dpi import png_pixel_size, png_size_cm, read_png_dpi
from kabal.ui import figure_samples as samples
from kabal.ui.figure_export import export_png

pytestmark = [pytest.mark.visual]


def test_600_dpi_8_5_cm_export_reads_back_as_8_5_cm(tmp_path: Path) -> None:
    tpl = ft.BUILTIN_TEMPLATES[1]  # Single column (8.5 cm)
    assert tpl.figure.width_cm == 8.5 and tpl.export.dpi == 600
    kaleido.start_sync_server(silence_warnings=True)
    try:
        path = export_png(samples.voltage_profile(), tpl, tmp_path / "profile.png")
    finally:
        kaleido.stop_sync_server(silence_warnings=True)
    data = path.read_bytes()
    assert png_pixel_size(data)[0] == ft.export_pixels(8.5, 600) == 2008
    assert read_png_dpi(data) == pytest.approx(600, abs=0.01)
    size = png_size_cm(data)
    assert size is not None and size[0] == pytest.approx(8.5, abs=0.01)
