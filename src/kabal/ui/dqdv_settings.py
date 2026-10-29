"""The project's dQ/dV settings, shared by every view (Phase 10 step 10.5b).

ΔV (the voltage-grid step), the smoothing window and the polynomial order are **one value per project**: the Experiment
view (dQ/dV card and its expanded view), the Compare view and the Properties panel all show and edit the same three
numbers. :class:`DqdvSettings` holds them, saves every edit to the project (``app_meta``) and tells the views so they update
their fields. During an *Edit panel* round trip the values of the panel are loaded as a **session**: they show in every view
but are never saved, and ending the session puts the project values back.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.analysis.dqdv import (
    DEFAULT_DELTA_V_MV,
    DEFAULT_SAVGOL_ORDER,
    DEFAULT_SMOOTHING_WINDOW_MV,
    DELTA_V_RANGE_MV,
    SAVGOL_ORDER_RANGE,
)
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

Values = tuple[float, float, int]  # (delta_v_mV, smoothing_window_mV, savgol_order)
DEFAULTS: Values = (DEFAULT_DELTA_V_MV, DEFAULT_SMOOTHING_WINDOW_MV, DEFAULT_SAVGOL_ORDER)


def check(delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> str | None:
    """Why the values cannot be used (None when they can); the text is for the user."""
    lo, hi = DELTA_V_RANGE_MV
    if not lo <= delta_v_mV <= hi:
        return f"ΔV must be between {lo:g} and {hi:g} mV."
    if not smoothing_window_mV > 0:
        return "The smoothing window must be positive."
    if not SAVGOL_ORDER_RANGE[0] <= savgol_order <= SAVGOL_ORDER_RANGE[1]:
        return f"The polynomial order must be between {SAVGOL_ORDER_RANGE[0]} and {SAVGOL_ORDER_RANGE[1]}."
    return None


class DqdvSettings:
    """The three dQ/dV numbers of the project, with persistence, listeners and the edit session."""

    def __init__(self, on_error: Callable[[str], None] | None = None) -> None:
        self.on_error = on_error
        self._catalog: CatalogManager | None = None
        self._values: Values = DEFAULTS  # what the views show now (the project values, or the session's)
        self._project: Values = DEFAULTS  # what the project holds
        self._session = False
        self._listeners: list[Callable[[float, float, int], None]] = []

    # ---------------------------------------------------------------------------------------------------------------- state

    @property
    def values(self) -> Values:
        return self._values

    @property
    def project_values(self) -> Values:
        return self._project

    @property
    def in_session(self) -> bool:
        return self._session

    def subscribe(self, listener: Callable[[float, float, int], None]) -> None:
        """``listener(delta_v_mV, smoothing_window_mV, savgol_order)`` runs after every change (and once now)."""
        if listener not in self._listeners:
            self._listeners.append(listener)
        listener(*self._values)

    def unsubscribe(self, listener: Callable[[float, float, int], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            try:
                listener(*self._values)
            except Exception:
                logger.exception("A dQ/dV settings listener failed")

    # ----------------------------------------------------------------------------------------------------------- project

    def attach(self, catalog: CatalogManager | None) -> None:
        """Load the settings of the project (defaults without one) and show them in every view."""
        self._catalog = catalog
        self._session = False
        values = DEFAULTS
        if catalog is not None:
            try:
                values = catalog.get_dqdv_settings()
            except Exception:
                logger.exception("Could not read the dQ/dV settings of the project")
        self._project = self._values = values
        self._notify()

    def set(
        self, delta_v_mV: float | None = None, smoothing_window_mV: float | None = None, savgol_order: int | None = None
    ) -> bool:
        """Change some of the values. Valid values are saved to the project (not in an edit session) and shown in every view.

        Returns False and reports the problem when a value is out of range; the views then show the unchanged values.
        """
        d, w, o = self._values
        new = (
            float(delta_v_mV) if delta_v_mV is not None else d,
            float(smoothing_window_mV) if smoothing_window_mV is not None else w,
            int(savgol_order) if savgol_order is not None else o,
        )
        problem = check(*new)
        if problem is not None:
            logger.warning("dQ/dV settings refused: %s", problem)
            if self.on_error:
                self.on_error(problem)
            self._notify()  # the field that was edited goes back to the value in force
            return False
        if new == self._values:
            return True
        self._values = new
        if not self._session:
            self._project = new
            if self._catalog is not None:
                try:
                    self._catalog.set_dqdv_settings(*new)
                except Exception as exc:
                    logger.exception("Could not save the dQ/dV settings")
                    if self.on_error:
                        self.on_error(f"The dQ/dV settings could not be saved: {exc}")
        self._notify()
        return True

    # ------------------------------------------------------------------------------------------------------------ session

    def begin_session(self) -> None:
        """Edit round trip: from now on changes (and the values of the edited panel) show in the views but are not saved."""
        self._session = True

    def apply_in_session(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> None:
        """Show the values of an edited panel in every view without saving them (starts a session when none is active)."""
        self._session = True
        self.set(delta_v_mV, smoothing_window_mV, savgol_order)

    def end_session(self) -> None:
        """Put the project values back in every view."""
        if not self._session:
            return
        self._session = False
        self._values = self._project
        self._notify()

    def differs_from_project(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> bool:
        return (float(delta_v_mV), float(smoothing_window_mV), int(savgol_order)) != self._project


class DqdvFields:
    """The three inputs (ΔV, window, order) of a card; ``on_edit(delta, window, order)`` runs when the user changes one."""

    def __init__(
        self, on_edit: Callable[[float, float, int], None], *, input_width: int = 96, css: str = "kabal-dqdv-fields"
    ) -> None:
        self._on_edit = on_edit
        self._suppress = False  # set while the fields show values (their watchers must not report them as edits)
        common = {"margin": 0, "width": input_width}
        self.delta = pn.widgets.FloatInput(
            name="ΔV (mV)", value=DEFAULTS[0], start=DELTA_V_RANGE_MV[0], end=DELTA_V_RANGE_MV[1], step=0.5, css_classes=["kabal-dqdv-delta"], **common
        )  # fmt: skip
        self.window = pn.widgets.FloatInput(
            name="Window (mV)", value=DEFAULTS[1], start=1.0, step=1.0, css_classes=["kabal-dqdv-window"], **common
        )
        self.order = pn.widgets.IntInput(
            name="Order", value=DEFAULTS[2], start=SAVGOL_ORDER_RANGE[0], end=SAVGOL_ORDER_RANGE[1], css_classes=["kabal-dqdv-order"], **common
        )  # fmt: skip
        for widget in (self.delta, self.window, self.order):
            widget.param.watch(self._changed, "value")
        self.row = pn.Row(
            self.delta, self.window, self.order, css_classes=[css], margin=0,
            styles={"align-items": "flex-end", "gap": "10px", "flex-wrap": "wrap"},
        )  # fmt: skip

    def _changed(self, _event: Any) -> None:
        if self._suppress:
            return
        self._on_edit(
            float(self.delta.value if self.delta.value is not None else DEFAULTS[0]),
            float(self.window.value if self.window.value is not None else DEFAULTS[1]),
            int(self.order.value if self.order.value is not None else DEFAULTS[2]),
        )

    def set_values(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> None:
        """Show values in the fields. A plain assignment (the browser must see it too: ``discard_events`` would leave it stale)."""
        self._suppress = True
        try:
            for widget, value in (
                (self.delta, delta_v_mV),
                (self.window, smoothing_window_mV),
                (self.order, savgol_order),
            ):
                if widget.value != value:
                    widget.value = value
        finally:
            self._suppress = False
