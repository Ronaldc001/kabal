"""Command-line interface entry points for Kabal.

Per PRD Section 11 and Phase 4 specifications:
- CLI flags: --no-browser and --port.
- If CODESPACES env var is "true":
  - Automatically enables --no-browser.
  - Defaults port to 5006.
  - Allows websocket origin for *.app.github.dev.
"""

from __future__ import annotations

import argparse
import os
import sys

from kabal.logging import setup_logging
from kabal.platform import disable_windows_quick_edit
from kabal.ui.app import serve_app


def main() -> None:
    """Launch the Kabal application."""
    parser = argparse.ArgumentParser(description="Kabal — Battery Cycling Analytics")
    parser.add_argument(
        "--port",
        type=int,
        default=5006,
        help="Port to serve application on (default: 5006)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open default browser automatically",
    )
    parser.add_argument(
        "--no-app-window",
        action="store_true",
        help="Open in a normal browser tab rather than an app window",
    )
    args = parser.parse_args()

    setup_logging()
    disable_windows_quick_edit()

    in_codespaces = os.environ.get("CODESPACES", "").lower() == "true"
    show_browser = not args.no_browser and not in_codespaces
    use_app_window = not args.no_app_window

    try:
        serve_app(port=args.port, show=show_browser, use_app_window=use_app_window)
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
