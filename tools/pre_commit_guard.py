"""Pre-commit guard: refuse real-data files and large files (installed by ``tools/install_hooks.py``).

Refuses a commit when a staged file
* has an instrument, CIF or database extension (``BLOCKED_EXTENSIONS``) and is not under ``tests/data/synthetic/``, or
* is larger than ``MAX_BYTES`` (5 MB), wherever it is.
"""

from __future__ import annotations

import subprocess
import sys

BLOCKED_EXTENSIONS = frozenset({
    ".mpr", ".mpt", ".mps", ".mpl", ".mgr", ".sta", ".rve",  # EC-Lab
    ".spe", ".pro", ".vms",  # XPS
    ".raw", ".xy", ".xye", ".dat", ".brml", ".cif",  # XRD
    ".duckdb", ".batdb", ".wal",  # project databases
})
SYNTHETIC_DIR = "tests/data/synthetic/"
MAX_BYTES = 5 * 1024 * 1024


def check(files: list[tuple[str, int]]) -> list[str]:
    """Problems for (path, size in bytes) pairs; an empty list means the commit may go ahead."""
    problems: list[str] = []
    for path, size in files:
        p = path.replace("\\", "/")
        lower = p.lower()
        ext = lower[lower.rfind("."):] if "." in lower.rsplit("/", 1)[-1] else ""
        if ext in BLOCKED_EXTENSIONS and not p.startswith(SYNTHETIC_DIR):
            problems.append(f"{p}: '{ext}' files are real data; only {SYNTHETIC_DIR} may hold them")
        if size > MAX_BYTES:
            problems.append(f"{p}: {size / 1024 / 1024:.1f} MB is over the {MAX_BYTES // 1024 // 1024} MB limit")
    return problems


def staged_files() -> list[tuple[str, int]]:
    """(path, size) of every file added, copied, modified or renamed in the index."""
    out = subprocess.run(["git", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"],
                         capture_output=True, check=True).stdout.decode("utf-8")
    files = []
    for path in filter(None, out.split("\0")):
        size = subprocess.run(["git", "cat-file", "-s", f":{path}"], capture_output=True, check=True, text=True).stdout
        files.append((path, int(size.strip())))
    return files


def main() -> int:
    """Hook entry point: exit 1 (and say why) when the commit must be refused."""
    problems = check(staged_files())
    if problems:
        print("pre-commit guard: commit refused (see tools/pre_commit_guard.py)", file=sys.stderr)
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
