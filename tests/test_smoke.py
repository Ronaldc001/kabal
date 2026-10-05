"""Smoke tests for Kabal skeleton and architectural boundary enforcement."""

import subprocess
import sys


def test_core_isolation() -> None:
    """Enforce PRD Section 4.1: importing kabal.core must never import panel or duckdb."""
    if "duckdb" in sys.modules or "panel" in sys.modules:
        test_core_isolation_clean_process()
        return

    import kabal.core  # noqa: F401

    assert "panel" not in sys.modules, "kabal.core imported panel!"
    assert "duckdb" not in sys.modules, "kabal.core imported duckdb!"



def test_core_isolation_clean_process() -> None:
    """Enforce PRD Section 4.1 in an isolated Python subprocess."""
    code = (
        "import sys\n"
        "import kabal.core\n"
        "assert 'panel' not in sys.modules, 'panel is present in sys.modules'\n"
        "assert 'duckdb' not in sys.modules, 'duckdb is present in sys.modules'\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Subprocess isolation failed: {result.stderr}"


def test_version() -> None:
    """Verify package version is set."""
    import kabal

    assert kabal.__version__ == "0.1.0"


def test_app_layout() -> None:
    """Verify that the Panel app shell instantiates correctly."""
    from kabal.ui.app import create_app

    app = create_app()
    assert app is not None
    assert app.title == "Kabal — Straight to the insight"
