"""Global pytest configuration and fixtures for Kabal.

Ensures that tests NEVER write to logs/kabal.log in the workspace root.
All logging during test sessions is routed to a pytest temporary directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.logging import set_active_log_dir, setup_logging


@pytest.fixture(autouse=True, scope="session")
def configure_test_logging(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ensure all tests log to a temporary directory, never to logs/kabal.log."""
    test_log_dir = tmp_path_factory.mktemp("kabal_test_logs")
    set_active_log_dir(test_log_dir)
    setup_logging(test_log_dir)
    return test_log_dir
