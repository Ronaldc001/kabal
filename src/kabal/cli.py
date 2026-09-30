"""Command-line interface entry points for Kabal."""

import logging
import sys

from kabal.ui.app import serve_app


def main() -> None:
    """Launch the Kabal application."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        serve_app()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
