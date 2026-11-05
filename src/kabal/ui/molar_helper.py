"""Molar-ratio helper (Phase 12d): reference theoretical capacities, shown next to the composition dictionary.

REFERENCE ONLY: it reads the dictionary to show the value in use beside the computed one, and it has no way to write it (no catalog
write call exists here; a test checks the dictionary is unchanged after a computation).
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core import composition_capacity as cc
from kabal.core.filename_tokens import composition_key

#: default electrons per formula unit offered for formulas the user's cells use (editable; nothing is assumed silently: shown in the box)
DEFAULT_ELECTRONS = {"V2S3": 6.0, "Li2S": 2.0, "S": 2.0, "TiS2": 1.0, "LiFePO4": 1.0}


def parse_electrons(text: str) -> dict[str, float]:
    """``V2S3 = 6, Li2S = 2`` → ``{"V2S3": 6.0, "Li2S": 2.0}`` (unreadable parts are skipped)."""
    out: dict[str, float] = {}
    for part in re.split(r"[,;\n]+", text or ""):
        if "=" not in part:
            continue
        name, _, val = part.partition("=")
        try:
            out[name.strip()] = float(val.strip().replace(",", "."))
        except ValueError:
            continue
    return out


def compute(composition: str, electrons_text: str, dictionary: dict[str, Any] | None = None) -> str:
    """HTML of the reference computation for one composition (formula + molar ratio), next to the dictionary value in use."""
    parsed = cc.ratio_from_composition(composition)
    if parsed is None:
        return (
            "<div class='kabal-molar-result'>Write the composition as formulas with a molar ratio, e.g. <code>1-1M V2S3-Li2S</code>, "
            "<code>V2S3-LI2S-1-3M</code> or <code>V2S3 only</code>.</div>"
        )
    formulas, ratio = parsed
    electrons = parse_electrons(electrons_text)
    missing = [f for f in formulas if f not in electrons]
    if missing:
        return f"<div class='kabal-molar-result'>Give the electrons per formula unit for: {html.escape(', '.join(missing))}.</div>"
    try:
        mix = cc.mixture_capacity([cc.Component(f, r, electrons[f]) for f, r in zip(formulas, ratio, strict=True)])
    except ValueError as e:
        return f"<div class='kabal-molar-result'>{html.escape(str(e))}</div>"
    rows = "".join(
        f"<tr><td>{html.escape(c.formula)}</td><td>{c.molar_mass:.2f}</td><td>{c.mass_fraction * 100:.1f}</td><td>{c.n_electrons:g}</td>"
        f"<td>{c.capacity_mAh_g:.1f}</td></tr>"
        for c in mix.components
    )
    entry = (dictionary or {}).get(composition_key(composition))
    in_use = ""
    if entry is not None:
        val = entry.get("mAh_g") if isinstance(entry, dict) else entry
        in_use = f"<div>In the dictionary (used): <b>{float(val):.2f} mAh/g</b>; this helper does not change it.</div>"
    return (
        "<div class='kabal-molar-result' style='font-size:12px;'>"
        "<table style='border-collapse:collapse;' cellpadding='3'><tr><th>Formula</th><th>M (g/mol)</th><th>wt% of CAM</th><th>n</th>"
        f"<th>q (mAh/g)</th></tr>{rows}</table>"
        f"<div>Mixture (reference): <b>{mix.capacity_mAh_g:.1f} mAh/g</b> per g of CAM.</div>{in_use}</div>"
    )


class MolarHelper:
    """Composition + electrons → reference table. ``dictionary`` is a read-only getter of the composition capacities."""

    def __init__(self, dictionary: Callable[[], dict[str, Any]], composition: str = "1-1M V2S3-Li2S") -> None:
        self._dictionary = dictionary
        self.composition = pn.widgets.TextInput(
            name="Composition (formulas + molar ratio)", value=composition, width=220, css_classes=["kabal-molar-composition"]
        )
        self.electrons = pn.widgets.TextInput(
            name="Electrons per formula unit",
            value=", ".join(f"{k} = {v:g}" for k, v in DEFAULT_ELECTRONS.items() if k in ("V2S3", "Li2S")),
            width=220,
            css_classes=["kabal-molar-electrons"],
        )
        self.button = pn.widgets.Button(name="Compute reference", width=150, css_classes=["kabal-molar-compute"])
        self.result = pn.pane.HTML("", css_classes=["kabal-molar-output"], margin=(4, 0))
        self.button.on_click(lambda _e: self.run())

    def run(self) -> str:
        self.result.object = compute(self.composition.value, self.electrons.value, self._dictionary())
        return self.result.object

    def panel(self) -> pn.Column:
        return pn.Column(
            pn.pane.HTML(
                "<div style='font-size:12px; color:#5b5e64; max-width:360px;'><b>Molar-ratio helper (reference only)</b>: q = n·F / (3.6·M) "
                "per component, mass fractions from the molar ratio. It never writes a dictionary value.</div>",
                margin=(8, 0, 4, 0),
            ),
            pn.Row(self.composition, self.electrons, margin=0),
            self.button,
            self.result,
            css_classes=["kabal-molar-helper"],
            margin=0,
        )
