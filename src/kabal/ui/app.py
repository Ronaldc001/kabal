"""Main application layout for Kabal."""

from typing import Any

import panel as pn


def create_app() -> pn.template.FastListTemplate:
    """Build and return the main Kabal Panel application shell."""
    pn.extension("plotly")

    # Main tabs placeholder per PRD Section 11.1
    tabs = pn.Tabs(
        (
            "Profiles",
            pn.pane.Markdown(
                "### Charge / Discharge Profiles\n"
                "*Import cycling datasets to visualize voltage profiles.*"
            ),
        ),
        (
            "dQ/dV",
            pn.pane.Markdown(
                "### Differential Capacity (dQ/dV)\n"
                "*Select datasets with complete CC half-cycles.*"
            ),
        ),
        (
            "Efficiency",
            pn.pane.Markdown(
                "### Efficiency & Cycle Summary\n"
                "*Summary table and CE / EE / retention plots.*"
            ),
        ),
        (
            "Data",
            pn.pane.Markdown(
                "### Raw Data & Summary\n"
                "*Inspect canonical time series and cycle metrics.*"
            ),
        ),
        dynamic=True,
    )

    sidebar_content = [
        pn.pane.Markdown("### Catalog"),
        pn.widgets.TextInput(placeholder="Search datasets...", disabled=True),
        pn.widgets.Button(label="Import Files", color="primary", disabled=True),
        pn.pane.Markdown(
            "*No project loaded. Use File → New/Open Project.*",
            styles={"color": "gray", "font-size": "0.9em"},
        ),
    ]

    template = pn.template.FastListTemplate(
        title="Kabal — Straight to the insight",
        sidebar=sidebar_content,
        main=[tabs],
        header_background="#1e293b",
        theme_toggle=False,
    )

    return template


def serve_app(**kwargs: Any) -> None:
    """Launch the Kabal application in the default browser on an open port."""
    template = create_app()
    pn.serve(
        template,
        title="Kabal",
        port=0,
        show=True,
        **kwargs,
    )
