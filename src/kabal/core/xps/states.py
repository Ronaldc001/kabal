"""Chemical-state names of XPS components (user's answer of 2026-11-16).

The project keeps a list of names the USER types (``PS4^3-``, ``Li2S``, ``polysulfide``, ``Ti–S``, ``Ti–O`` ...), each with an optional
note. A fit component (a single peak or a doublet) can carry one of them; quantification (14d) and Compare / Dashboard (14f) track a
species across samples by this name. No binding energy is attached to a name: the app never assigns a state from a position.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

STATE_NAME_MAX_LEN = 60


@dataclass(frozen=True)
class StateName:
    """One chemical-state name of the project, with an optional note (where it comes from, which line ...)."""

    name: str
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: object) -> StateName | None:
        if isinstance(d, str):
            return cls(d)
        if not isinstance(d, dict) or not isinstance(d.get("name"), str):
            return None
        return cls(d["name"], str(d.get("note") or ""))


def clean_state_name(text: object) -> str:
    """The name as stored: surrounding spaces removed and inner runs of spaces made one (the characters are kept as typed)."""
    return " ".join(str(text or "").split())


def validate_state_names(rows: list[StateName]) -> str | None:
    """Why the list cannot be saved, or ``None``: every name non-empty, at most ``STATE_NAME_MAX_LEN`` characters, unique (case
    ignored)."""
    seen: set[str] = set()
    for r in rows:
        name = clean_state_name(r.name)
        if not name:
            return "A chemical-state name cannot be empty."
        if len(name) > STATE_NAME_MAX_LEN:
            return f"'{name[:20]}…' is too long (at most {STATE_NAME_MAX_LEN} characters)."
        if name.casefold() in seen:
            return f"'{name}' is in the list twice."
        seen.add(name.casefold())
    return None


__all__ = ["STATE_NAME_MAX_LEN", "StateName", "clean_state_name", "validate_state_names"]
