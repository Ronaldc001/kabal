"""Colours of chemical states (round 1122g): one colour per state name for the whole project.

The same state is drawn in the same colour in every sample's fit (step ③) and in Compare's Chemical states chart. A colour the user
picked is stored per name in the project; any other state takes the default palette by its place in the project's chemical-state
library (so the default is the same in every sample), and a name that is not in the library takes the palette entry after the
library's names, in the order asked. The default palette (``docs/ui_style.md`` "Chemical-state colours") has ten entries that stay
apart for colour-vision deficiency up to eight and on white: Okabe–Ito without yellow and black, plus four darker hues.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

#: the default palette: 10 distinct colours (Okabe–Ito blue, vermillion, bluish green, orange, sky blue, reddish purple; then dark
#: grey-blue, brown, olive and dark red, which stay apart from the first six)
STATE_PALETTE: tuple[str, ...] = (
    "#0072B2", "#D55E00", "#009E73", "#E69F00", "#56B4E9", "#CC79A7", "#3B4A6B", "#8C564B", "#7A7A00", "#A50F15",
)  # fmt: skip

_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def clean_color(value: object) -> str | None:
    """``"#a1b2c3"`` → ``"#A1B2C3"``; anything that is not a 6-digit hex colour → ``None``."""
    s = str(value or "").strip()
    if len(s) == 7 and _HEX.match(s):
        return s.upper()
    return None


def clean_colors(raw: object) -> dict[str, str]:
    """A stored mapping → ``{state name: '#RRGGBB'}`` with only valid entries."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        c = clean_color(v)
        name = " ".join(str(k or "").split())
        if name and c:
            out[name] = c
    return out


def state_colors(names: Iterable[str], stored: Mapping[str, str], library_order: Iterable[str]) -> dict[str, str]:
    """The colour of each of ``names``: the stored one, else the palette by the name's place in ``library_order`` (the project's
    state names, each once), else the next palette entries after the library, in the order of ``names``."""
    order = list(dict.fromkeys(n for n in library_order if n))
    index = {n: i for i, n in enumerate(order)}
    out: dict[str, str] = {}
    extra = len(order)
    for n in names:
        if not n or n in out:
            continue
        if n in stored:
            out[n] = stored[n]
        elif n in index:
            out[n] = STATE_PALETTE[index[n] % len(STATE_PALETTE)]
        else:
            out[n] = STATE_PALETTE[extra % len(STATE_PALETTE)]
            extra += 1
    return out


__all__ = ["STATE_PALETTE", "clean_color", "clean_colors", "state_colors"]
