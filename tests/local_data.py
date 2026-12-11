"""Helpers for the tests that use the local real data (never in git; see tools/link_local_data.py).

The tests name the real files by anonymised names. Text stored INSIDE a real file (a header's sample name, for example)
still carries the real name; ``real_name`` reads it from the git-ignored alias table at run time, so it never enters git.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

ALIASES = Path(__file__).resolve().parent / "data" / "local_aliases.toml"


def real_name(fake: str) -> str:
    """The real file name (no folder) behind an anonymised one; skips the test when this PC has no alias table."""
    if not ALIASES.is_file():
        pytest.skip("needs the local real data in tests/data/ (not in git)")
    table = tomllib.loads(ALIASES.read_text(encoding="utf-8")).get("aliases", {})
    for key, real in table.items():
        if key == fake or key.rsplit("/", 1)[-1] == fake:
            return real.rsplit("/", 1)[-1]
    return fake
