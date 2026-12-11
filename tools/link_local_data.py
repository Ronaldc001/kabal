"""Give the local real data files the names the tests use (run once per PC that has the real data).

The real measurement files are never in git (history rewritten 2026-12-11). The tests refer to them by anonymised names; the
git-ignored ``tests/data/local_aliases.toml`` maps each anonymised name to the real file on this PC::

    [aliases]
    "<name used by the tests>" = "<real file, relative to tests/data>"

For every entry the real file is moved, under its real name, to the git-ignored ``.real_data/`` folder at the repository root
(so a test that lists a folder sees each file once), and the anonymised name in ``tests/data`` becomes a hard link to it (a
copy when a hard link is not possible, e.g. across drives). Running it again changes nothing.
Usage: ``uv run python tools/link_local_data.py``.
"""

from __future__ import annotations

import os
import shutil
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "tests" / "data"
ALIASES = DATA / "local_aliases.toml"
ORIGINALS = ROOT / ".real_data"


def link_all(data: Path = DATA, aliases: Path = ALIASES, originals: Path = ORIGINALS) -> tuple[int, int, list[str]]:
    """Move the real files to ``originals`` and link the aliased names; returns (linked, already done, missing real files)."""
    table = tomllib.loads(aliases.read_text(encoding="utf-8")).get("aliases", {})
    linked = done = 0
    missing: list[str] = []
    for fake, real in table.items():
        in_data, kept, dst = data / real, originals / real, data / fake
        if in_data.is_file() and not kept.exists():
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(in_data, kept)
        elif in_data.is_file() and kept.is_file():
            print(f"  both {in_data} and {kept} exist: left as they are (remove one by hand)")
        if dst.exists():
            done += 1
            continue
        if not kept.is_file():
            missing.append(real)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(kept, dst)
        except OSError:
            shutil.copy2(kept, dst)
        linked += 1
    return linked, done, missing


def main() -> int:
    """Command-line entry point."""
    if not ALIASES.is_file():
        print(f"No {ALIASES} on this PC: nothing to link (the tests that need the real data will skip).")
        return 0
    linked, done, missing = link_all()
    print(f"{linked} linked, {done} already done, {len(missing)} real files missing (originals in {ORIGINALS})")
    for m in missing:
        print(f"  missing: {m}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
