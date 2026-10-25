"""Frequency-marker preferences of the EIS plots, saved per project in ``app_meta`` (Save defaults button)."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: ``app_meta`` key -> (attribute name of the views, default value)
MARKER_PREFS: dict[str, tuple[str, str]] = {
    "eis_freq_marker_mode": ("eis_freq_marker_mode", "None"),
    "eis_freq_custom_list": ("eis_freq_custom_list", "1 MHz, 100 kHz, 1 kHz, 1 Hz, 0.1 Hz"),
    "eis_freq_label_on": ("eis_freq_label_on", "First spectrum only"),
    "eis_frequency_markers": ("eis_freq_markers", "every decade"),
}


def load_marker_prefs(catalog: Any | None) -> dict[str, str]:
    """``{view attribute: value}``: the project's saved preferences, defaults where nothing is saved (or no project)."""
    out = {attr: default for attr, default in MARKER_PREFS.values()}
    if catalog is None:
        return out
    for key, (attr, _default) in MARKER_PREFS.items():
        try:
            saved = catalog.get_meta(key)
        except Exception as e:  # noqa: BLE001
            logger.debug("Could not load eis preference %s: %s", key, e)
            continue
        if saved:
            out[attr] = str(saved)
    return out


def save_marker_prefs(catalog: Any | None, view: Any) -> None:
    """Save the view's frequency-marker settings as the project's defaults (the Save defaults button of every EIS panel)."""
    if catalog is None:
        return
    try:
        for key, (attr, _default) in MARKER_PREFS.items():
            catalog.set_meta(key, getattr(view, attr))
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not save eis frequency defaults: %s", e)
