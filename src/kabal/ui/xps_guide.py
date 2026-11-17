"""The guided workflow of the XPS card (review of 2026-11-16, D): which step is done, which is open, the progress bar and the friendly
status line of each step. UI-independent helpers; ``XpsSection`` owns the widgets.

* ① Calibrate is done when the sample has a calibration that computes, or when the user chose "Continue as measured".
* ② Background is done when the region's background computes (Shirley on the automatic range by default).
* ③ Fit is done when the region has a fit that is not outdated.
* ④ Quantify is done when every component of that fit carries a chemical-state name (so 14f can follow it across samples).

A step opens only when every step before it is done (for the region shown); a step that is done shows a ✓ in its circle
(``ui/xps_stepper.Stepper``, variant C), with a short summary beside its title.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kabal.storage.xps import XpsStore

ACCENT = "#1f3a5f"
OK = "#15803d"
AMBER = "#b45309"
MUTED = "#5b5e64"


@dataclass(frozen=True)
class StepState:
    done: tuple[bool, bool, bool, bool]
    status: tuple[str, str, str, str]  # one friendly line per step (plain text; ✓ / ⚠ prefixed)
    ok: tuple[bool, bool, bool, bool]  # colour of the status line: green when True, amber otherwise
    #: the summary beside each step title ("shift +0.75 eV", "3 doublets · χ²/dof 1.33")
    short: tuple[str, str, str, str] = ("", "", "", "")

    def unlocked(self, i: int) -> bool:
        return all(self.done[:i])

    @property
    def completed(self) -> tuple[bool, bool, bool, bool]:
        """Done AND open: the steps done in order from ① (a background that computes before ① is done does not count yet)."""
        return tuple(self.done[i] and self.unlocked(i) for i in range(4))  # type: ignore[return-value]

    def first_open(self) -> int:
        """The first step that is not done (the last one when all are)."""
        return next((i for i, d in enumerate(self.done) if not d), 3)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


def step_state(store: XpsStore, entry_id: str, key: str) -> StepState:
    """Done flags and status lines of the four steps for one region of a sample."""
    entry = store.require_entry(entry_id)
    in_profile = store.scope_of(entry_id, key) == "profile"
    cycle = store.template_cycle(entry_id) if in_profile else 0
    cal = store.cycle_calibration(entry_id, cycle) if in_profile else entry.calibration
    regions = store.sample_regions(entry_id, store.scope_of(entry_id, key))
    files = len({r.acq_id for r in regions})
    scope = (
        f"every region of cycle {cycle} of the profile ({_plural(len(regions), 'region')})" if in_profile
        else f"every region of this sample ({_plural(len(regions), 'region')} in {_plural(files, 'file')})"
    )  # fmt: skip
    skipped = bool(entry.sample_settings.get("calibration_skipped"))
    if cal.reference != "none":
        res = store.region_calibration(entry_id, key)
        if res.ok:
            s1 = (True, True, f"✓ Calibrated with {cal.label}: a shift of {res.shift_eV:+.2f} eV moves {scope}.")
            k1 = f"shift {res.shift_eV:+.2f} eV".replace("-", "−")
        else:
            s1 = (False, False, f"⚠ The calibration cannot be computed: {res.message}")
            k1 = "cannot be computed"
    elif skipped:
        s1 = (True, True, f"✓ Kept as measured (no calibration): {scope} stays on the axis as measured.")
        k1 = "kept as measured"
    else:
        s1 = (False, False, "Not calibrated yet: press Calibrate… to choose a reference peak, or Continue as measured.")
        k1 = "choose a reference"
    line = store.region_line(entry_id, key) or "this region"
    bg = store.background_result(entry_id, key)
    spec = store.background_spec(entry_id, key)
    if bg.ok:
        how = "No background (data used as they are)" if spec.method == "none" else f"{spec.label} background ready"
        s2 = (True, True, f"✓ {how} for {line}: its range is in From / To. Next: fit the peaks.")
        k2 = "no background" if spec.method == "none" else spec.label
    else:
        s2 = (False, False, f"⚠ {bg.message}: change the range or the method.")
        k2 = "no background fits"
    model, result, why = store.fit_status(entry_id, key)
    if result is None or not result.get("ok"):
        s3 = (False, False, f"No fit of {line} yet: press Detect peaks.")
        k3 = "detect peaks"
    elif why:
        s3 = (False, False, f"⚠ The fit is outdated ({why}): press Fit.")
        k3 = "outdated: press Fit"
    else:
        m = result.get("metrics") or {}
        n = len(model.components)
        noun = "doublet" if any(c.doublet for c in model.components) else "component"
        chi = m.get("chi2_red")
        quality = f" · χ²/dof {chi:.2f}" if isinstance(chi, int | float) else ""
        k3 = f"{_plural(n, noun)}{quality}"
        r2 = m.get("r2")
        if isinstance(r2, int | float) and r2 < 0.9:
            s3 = (True, False, f"✓ Fitted {_plural(n, noun)}{quality}. Weak region (R² {r2:.2f}): try Weak signal or Place peak.")
        else:
            s3 = (True, True, f"✓ Fitted {_plural(n, noun)}{quality}.")
    if s3[0]:
        unnamed = [c.name for c in model.components if not c.state]
        if unnamed:
            s4 = (False, False, f"Give each component a chemical-state name (③ Fit, State) to follow it across samples: {', '.join(unnamed)}.")
            k4 = f"{len(unnamed)} without a name"
        else:
            s4 = (True, True, f"✓ Every component of {line} has a chemical-state name.")
            k4 = "every state named"
    else:
        s4 = (False, False, "Shares appear once the region is fitted.")
        k4 = "after the fit"
    rows = (s1, s2, s3, s4)
    return StepState(
        tuple(r[0] for r in rows), tuple(r[2] for r in rows), tuple(r[1] for r in rows), (k1, k2, k3, k4)  # type: ignore[arg-type]
    )


def status_html(state: StepState, step: int) -> str:
    color = OK if state.ok[step] else (AMBER if state.status[step].startswith("⚠") or not state.done[step] else MUTED)
    return f"<div style='font-size:13px; line-height:1.4; color:{color};'>{html.escape(state.status[step])}</div>"


CIRCLED = ("①", "②", "③", "④")


def _title(step: str) -> str:
    """``"② Background"`` → ``"Background"`` (the stepper's circle carries the number; a circled digit at 12 px reads like ⓘ)."""
    return step.split(" ", 1)[1] if " " in step else step


def stepper_items(steps: tuple[str, ...], state: StepState | None) -> list[dict]:
    """The items of ``ui/xps_stepper.Stepper``: number, title (the step name without its circled number), summary and state.

    ``done`` = done in order from ① (``StepState.completed``); a locked step names the step that opens it ("opens after Background"); the summary
    of a step whose status reports a problem (⚠) is amber. The tooltip of each item is its full status line."""
    items = []
    for i, step in enumerate(steps):
        title = _title(step)
        if state is None:
            items.append({"value": step, "num": str(i + 1), "title": title, "sub": "", "state": "todo", "warn": False, "tip": ""})
            continue
        if not state.unlocked(i):
            missing = next(k for k in range(i) if not state.done[k])
            kind, sub, warn = "locked", f"opens after {_title(steps[missing])}", False
        else:
            kind = "done" if state.completed[i] else "todo"
            sub, warn = state.short[i], state.status[i].startswith("⚠")
        items.append({"value": step, "num": str(i + 1), "title": title, "sub": sub, "state": kind, "warn": warn, "tip": state.status[i]})
    return items


def done_count(state: StepState | None) -> int:
    """Steps done in order from ① (the stepper's accessible summary, "2 of 4 steps done")."""
    return 0 if state is None else sum(state.completed)


__all__ = ["CIRCLED", "StepState", "done_count", "status_html", "step_state", "stepper_items"]
