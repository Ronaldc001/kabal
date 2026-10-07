"""Requirements and Warnings Banner component for Kabal plot tabs.

Per PRD Section 10 and Phase 4 specifications:
- Subscribed to selected datasets and active analysis/tab.
- Displays:
  - READY: subtle confirmation indicator.
  - INFO: blue banner (e.g. "Control cell — no active material").
  - WARNING: yellow banner with action button (e.g. unconfirmed mass).
  - BLOCKED: red callout explaining what is missing with a direct action button.
- Clicking action button navigates or opens the Metadata Editor.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import panel as pn
import param

from kabal.core.model import DatasetMetadata
from kabal.core.requirements import RequirementCheck, evaluate_plot_requirements

logger = logging.getLogger(__name__)


class RequirementsBanner(param.Parameterized):
    """Renders requirement and warning banners above the plot area."""

    active_plot_type = param.String(default="nominal_profile")
    on_action_requested = param.Parameter(default=None)

    def __init__(self, **params: Any) -> None:
        super().__init__(**params)
        self._panel = pn.Column(sizing_mode="stretch_width")
        self._current_check: RequirementCheck | None = None

    @property
    def current_check(self) -> RequirementCheck | None:
        """Return the current RequirementCheck state."""
        return self._current_check

    @property
    def check(self) -> RequirementCheck | None:
        """Alias for current_check."""
        return self._current_check

    def update_evaluation(
        self,
        plot_type: str,
        datasets: list[tuple[pd.DataFrame, DatasetMetadata]],
        reference_mass_g: float | None = None,
    ) -> RequirementCheck:
        """Evaluate requirements for selected datasets and re-render banner."""
        self.active_plot_type = plot_type
        self._current_check = evaluate_plot_requirements(
            plot_type=plot_type,
            datasets=datasets,
            reference_mass_g=reference_mass_g,
        )
        self._render()
        return self._current_check

    def _render(self) -> None:
        """Render the banner card based on evaluation state."""
        self._panel.clear()
        if not self._current_check:
            return

        check = self._current_check

        if check.status == "READY":
            # Subtle ready indicator
            self._panel.append(
                pn.pane.HTML(
                    "<div style='color: #15803d; font-size: 0.8rem; padding: 2px 4px;'>✓ Ready to display</div>",
                    margin=(0, 0, 5, 0),
                )
            )
            return

        if check.status == "INFO":
            info_alert = pn.pane.Alert(
                f"ℹ️ **Info**: {check.message}",
                alert_type="info",
                sizing_mode="stretch_width",
                margin=(0, 0, 8, 0),
            )
            self._panel.append(info_alert)
            return

        if check.status == "WARNING":
            alert_text = f"⚠️ **Warning**: {check.message}"
            if check.action_label and self.on_action_requested:
                action_btn = pn.widgets.Button(
                    name=check.action_label,
                    button_type="warning",
                    width=150,
                    margin=(0, 0, 0, 10),
                )

                def on_click_warn(_event: Any) -> None:
                    if self.on_action_requested:
                        self.on_action_requested(check.action_type)

                action_btn.on_click(on_click_warn)
                warn_alert = pn.pane.Alert(alert_text, alert_type="warning", sizing_mode="stretch_width")
                row = pn.Row(warn_alert, action_btn, sizing_mode="stretch_width", margin=(0, 0, 8, 0))
                self._panel.append(row)
            else:
                warn_alert = pn.pane.Alert(alert_text, alert_type="warning", sizing_mode="stretch_width", margin=(0, 0, 8, 0))
                self._panel.append(warn_alert)
            return

        if check.status == "BLOCKED":
            alert_text = f"🚫 **Action Required**: {check.message}"
            if check.action_label and self.on_action_requested:
                action_btn = pn.widgets.Button(
                    name=check.action_label,
                    button_type="danger",
                    width=150,
                    margin=(0, 0, 0, 10),
                )

                def on_click_block(_event: Any) -> None:
                    if self.on_action_requested:
                        self.on_action_requested(check.action_type)

                action_btn.on_click(on_click_block)
                block_alert = pn.pane.Alert(alert_text, alert_type="danger", sizing_mode="stretch_width")
                row = pn.Row(block_alert, action_btn, sizing_mode="stretch_width", margin=(0, 0, 8, 0))
                self._panel.append(row)
            else:
                block_alert = pn.pane.Alert(alert_text, alert_type="danger", sizing_mode="stretch_width", margin=(0, 0, 8, 0))
                self._panel.append(block_alert)

    def panel(self) -> pn.Column:
        """Return the Panel view."""
        return self._panel
