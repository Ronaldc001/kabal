"""XPS (Phase 14): PHI MultiPak files, region data, energy calibration. Pure code: no Panel, no DuckDB (GEMINI.md rule 3).

See ``docs/phase_14_xps_design.md``. Step 14a: the ``.spe`` / ``.pro`` reader (``formats_phi``), content detection (``detect``),
file-name tokens of XPS files (``filename``), region labels (``lines``) and the calibration shift (``calibration``).
"""

from __future__ import annotations

#: Recorded with every stored acquisition; bump when the reader's output changes.
XPS_PARSER_VERSION = "14a.1"

__all__ = ["XPS_PARSER_VERSION"]
