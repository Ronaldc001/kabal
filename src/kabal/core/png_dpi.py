"""PNG resolution tag (``pHYs`` chunk), so PowerPoint and Word place a raster export at its real size.

Kaleido writes PNGs without a ``pHYs`` chunk, so PowerPoint assumes 96 dpi and places a 2008 px wide figure at about 53 cm.
:func:`set_png_dpi` adds (or replaces) the chunk; :func:`read_png_dpi` and :func:`png_size_cm` read it back.
Pure bytes in, bytes out: no imports from the UI or the storage layer.
"""

from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_METRE_PER_INCH = 0.0254


class PngError(ValueError):
    """The bytes are not a PNG this module can read."""


def dpi_to_pixels_per_metre(dpi: float) -> int:
    """Dots per inch -> the integer pixels per metre stored in ``pHYs`` (600 dpi -> 23622)."""
    return round(dpi / _METRE_PER_INCH)


def _chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """Split a PNG into ``(type, payload)`` pairs (CRCs are recomputed on writing)."""
    if data[:8] != PNG_SIGNATURE:
        raise PngError("Not a PNG file (bad signature).")
    out: list[tuple[bytes, bytes]] = []
    pos = 8
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        payload = data[pos + 8 : pos + 8 + length]
        if len(payload) != length:
            raise PngError("Truncated PNG chunk.")
        out.append((ctype, payload))
        pos += 12 + length
        if ctype == b"IEND":
            break
    if not out or out[0][0] != b"IHDR" or out[-1][0] != b"IEND":
        raise PngError("PNG is missing IHDR or IEND.")
    return out


def _pack(ctype: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def set_png_dpi(data: bytes, dpi: float) -> bytes:
    """Return ``data`` with a ``pHYs`` chunk of ``dpi`` (the same on both axes), replacing an existing one.

    The chunk goes right after ``IHDR``, which is before any ``IDAT`` as the PNG specification requires.
    """
    ppm = dpi_to_pixels_per_metre(dpi)
    phys = _pack(b"pHYs", struct.pack(">IIB", ppm, ppm, 1))
    chunks = [c for c in _chunks(data) if c[0] != b"pHYs"]
    ihdr = chunks[0]
    return PNG_SIGNATURE + _pack(*ihdr) + phys + b"".join(_pack(t, p) for t, p in chunks[1:])


def png_pixel_size(data: bytes) -> tuple[int, int]:
    """Width and height in pixels, from IHDR."""
    chunks = _chunks(data)
    w, h = struct.unpack(">II", chunks[0][1][:8])
    return int(w), int(h)


def read_png_dpi(data: bytes) -> float | None:
    """The dpi in ``pHYs`` (horizontal), or None if the PNG has no metre-based resolution."""
    for ctype, payload in _chunks(data):
        if ctype == b"pHYs":
            ppx, _ppy, unit = struct.unpack(">IIB", payload[:9])
            return ppx * _METRE_PER_INCH if unit == 1 else None
    return None


def png_size_cm(data: bytes) -> tuple[float, float] | None:
    """The size in cm a viewer that honours ``pHYs`` gives the image, or None if there is no tag."""
    dpi = read_png_dpi(data)
    if not dpi:
        return None
    w, h = png_pixel_size(data)
    return w / dpi * 2.54, h / dpi * 2.54
