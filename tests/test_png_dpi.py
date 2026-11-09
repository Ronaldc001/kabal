"""PNG dpi tag (pHYs) and the megapixel helper: pure bytes, no browser."""

from __future__ import annotations

import struct
import zlib

import pytest

from kabal.core import figure_template as ft
from kabal.core.png_dpi import PngError, png_pixel_size, png_size_cm, read_png_dpi, set_png_dpi


def _chunk(ctype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)


def _png(width: int, height: int, *, phys: tuple[int, int, int] | None = None) -> bytes:
    """A valid 8-bit greyscale PNG of the given size (all-zero pixels)."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    rows = b"".join(b"\x00" + b"\x00" * width for _ in range(height))
    out = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
    if phys is not None:
        out += _chunk(b"pHYs", struct.pack(">IIB", *phys))
    return out + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b"")


def test_a_png_without_the_tag_has_no_dpi() -> None:
    data = _png(2008, 4)
    assert read_png_dpi(data) is None and png_size_cm(data) is None


def test_600_dpi_and_2008_px_read_back_as_8_5_cm() -> None:
    data = set_png_dpi(_png(ft.export_pixels(8.5, 600), 3), 600)
    assert png_pixel_size(data) == (2008, 3)
    assert read_png_dpi(data) == pytest.approx(600, abs=0.01)
    size = png_size_cm(data)
    assert size is not None and size[0] == pytest.approx(8.5, abs=0.01)


def test_the_chunk_sits_between_ihdr_and_idat_and_the_image_is_unchanged() -> None:
    data = set_png_dpi(_png(10, 10), 300)
    order = []
    pos = 8
    while pos < len(data):
        (n,) = struct.unpack(">I", data[pos : pos + 4])
        order.append(data[pos + 4 : pos + 8])
        pos += 12 + n
    assert order == [b"IHDR", b"pHYs", b"IDAT", b"IEND"]
    idat = data[data.index(b"IDAT") + 4 : data.index(b"IEND") - 8]
    assert zlib.decompress(idat) == zlib.decompress(_png(10, 10)[_png(10, 10).index(b"IDAT") + 4 : _png(10, 10).index(b"IEND") - 8])


def test_an_existing_tag_is_replaced_not_duplicated() -> None:
    data = set_png_dpi(_png(10, 10, phys=(2835, 2835, 1)), 600)
    assert data.count(b"pHYs") == 1 and read_png_dpi(data) == pytest.approx(600, abs=0.01)


def test_not_a_png_is_an_error() -> None:
    with pytest.raises(PngError):
        set_png_dpi(b"not a png", 300)


def test_megapixels_and_the_warning_threshold() -> None:
    assert ft.export_pixels(6.375, 600) == 1506
    assert ft.export_megapixels(8.5, 6.375, 600) == pytest.approx(2008 * 1506 / 1e6)
    assert ft.export_megapixels(33.87, 19.05, 300) < ft.PNG_WARN_MEGAPIXELS < ft.export_megapixels(33.87, 19.05, 600)
