"""X-ray diffraction (Phase 11): file formats, geometry, processing, peaks and phase matching.

Pure computation: this package never imports Panel, DuckDB or any UI / storage module.
"""

from __future__ import annotations

#: Bump whenever a change makes the SAME file produce different stored data (parsers) -- recorded with every scan.
XRD_PARSER_VERSION = "1"
