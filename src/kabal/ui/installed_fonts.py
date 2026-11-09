"""Font families installed on this machine (Phase 8d, step F1), for the template editor's font list.

On Windows the list is read from the registry keys of installed fonts (machine-wide and per-user); no dependency is added. Names such
as ``Arial Bold (TrueType)`` or ``Cambria & Cambria Math (TrueType collection)`` are reduced to family names. On other systems, or
when the registry cannot be read, a short list of common families is returned and ``source`` says so (shown to the user).
"""

from __future__ import annotations

import logging
import re
import sys
from functools import lru_cache

logger = logging.getLogger(__name__)

COMMON_FAMILIES = ("Arial", "Calibri", "Cambria", "Helvetica", "Segoe UI", "Times New Roman", "Verdana")

_REG_KEYS = (
    ("HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
    ("HKEY_CURRENT_USER", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
)
#: only the plain style words are stripped: weights such as "Segoe UI Semibold" or widths such as "Arial Narrow" are families of their own
_STYLE_WORDS = re.compile(r"\s+(?:Bold|Italic|Oblique|Regular)\b.*$", re.IGNORECASE)


def family_from_registry_name(value_name: str) -> list[str]:
    """``"Arial Bold Italic (TrueType)"`` -> ``["Arial"]``; ``"Cambria & Cambria Math (TrueType)"`` -> both; a script/symbol font is kept."""
    base = re.sub(r"\s*\([^)]*\)\s*$", "", value_name).strip()
    out: list[str] = []
    for part in base.split(" & "):
        fam = _STYLE_WORDS.sub("", part.strip()).strip()
        if fam:
            out.append(fam)
    return out


@lru_cache(maxsize=1)
def installed_families() -> tuple[tuple[str, ...], str]:
    """(sorted family names, source text). The source tells the user whether the list is the machine's or a fallback."""
    if sys.platform != "win32":
        return COMMON_FAMILIES, "Common fonts (the installed-font list is only read on Windows)."
    try:
        import winreg
    except ImportError:  # pragma: no cover - win32 always has winreg
        return COMMON_FAMILIES, "Common fonts (the Windows font list could not be read)."
    names: set[str] = set()
    errors = 0
    for hive_name, sub in _REG_KEYS:
        try:
            with winreg.OpenKey(getattr(winreg, hive_name), sub) as key:
                i = 0
                while True:
                    try:
                        value_name, _data, _t = winreg.EnumValue(key, i)
                    except OSError:
                        break
                    names.update(family_from_registry_name(value_name))
                    i += 1
        except OSError as exc:
            errors += 1
            logger.warning("Could not read the font list from %s: %s", hive_name, exc)
    if not names:
        return COMMON_FAMILIES, "Common fonts (the Windows font list could not be read)."
    return tuple(sorted(names, key=str.casefold)), f"{len(names)} font families installed on this PC."
