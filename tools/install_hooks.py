"""Install the git pre-commit hook that runs ``tools/pre_commit_guard.py``.

Usage (once per clone): ``uv run python tools/install_hooks.py``. An existing pre-commit hook that this script did not write
is kept as ``pre-commit.bak``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

MARKER = "# kabal pre-commit guard"
HOOK = f"""#!/bin/sh
{MARKER} (written by tools/install_hooks.py)
exec uv run --quiet python tools/pre_commit_guard.py
"""


def install(repo: Path) -> Path:
    """Write the hook into the repository's hooks folder and return its path."""
    hooks = Path(subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-path", "hooks"],
                                capture_output=True, check=True, text=True).stdout.strip())
    if not hooks.is_absolute():
        hooks = repo / hooks
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "pre-commit"
    if hook.exists() and MARKER not in hook.read_text(encoding="utf-8", errors="replace"):
        hook.replace(hooks / "pre-commit.bak")
    hook.write_text(HOOK, encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    return hook


def main() -> int:
    """Command-line entry point."""
    hook = install(Path(__file__).resolve().parent.parent)
    print(f"Installed {hook}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
