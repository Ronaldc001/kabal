"""Session state persistence for Kabal.

Persists UI session state across page reloads in the user's app data directory:
- last_project_path: Path to current .batdb
- active_experiment_id: Currently inspected experiment ID
- compared_experiment_ids: List of experiment IDs added to comparison
- mode: Current mode ("experiment" or "compare")
- view_settings:
    - cycle_mode: "All", "One", or "Pick..."
    - current_single_cycle: int
    - pick_cycle_spec: str
    - direction_mode: "Both", "Charge", or "Discharge"
    - capacity_mode: "nominal", "specific", or "areal"
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from kabal.logging import get_user_app_data_dir

logger = logging.getLogger("kabal.session")

SESSION_FILE_NAME = "session_state.json"


def get_session_file_path() -> Path:
    """Return the absolute path to the session_state.json file."""
    env_override = os.environ.get("KABAL_SESSION_FILE")
    if env_override:
        return Path(env_override)
    return get_user_app_data_dir() / SESSION_FILE_NAME


def load_session_state(file_path: Path | None = None) -> dict[str, Any]:
    """Load persisted session state from disk. Returns empty dict on missing or corrupt file."""
    path = file_path or get_session_file_path()
    if not path.is_file():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not read session state from %s: %s", path, e)
    return {}


def save_session_state(state: dict[str, Any], file_path: Path | None = None) -> bool:
    """Save session state to disk in user app data directory."""
    path = file_path or get_session_file_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(".tmp")
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        temp_path.replace(path)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not save session state to %s: %s", path, e)
        return False


def clear_session_state(file_path: Path | None = None) -> bool:
    """Clear session state file if it exists."""
    path = file_path or get_session_file_path()
    try:
        if path.is_file():
            path.unlink()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not clear session state file %s: %s", path, e)
        return False
