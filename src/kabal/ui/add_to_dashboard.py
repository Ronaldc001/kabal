"""The ☆ button of the plot cards and the "Add to dashboard" dialog (Phase 10 step 10.5).

``StarButton`` sits in a plot card; clicking it asks the app (through :class:`DashboardHooks`) to open the dialog for the spec
the card's view can capture right now. It shows ★ when a panel with the same recipe is already in a dashboard (the tooltip
lists them). ``AddToDashboardDialog`` has ONE combobox for the dashboard (a dropdown of the existing ones that also accepts
typing; a name that matches none offers ``+ Create "<name>"``), an optional title and a size, and reports what it did (with an
*Open dashboard* shortcut).
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import panel as pn

from kabal.core.plotspec import PlotSpec
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardError, DashboardStore
from kabal.ui import panel_render
from kabal.ui.dashboard_sizes import SIZE_LABELS, size_options
from kabal.ui.spec_capture import SpecCaptureError

logger = logging.getLogger(__name__)

#: ``factory(with_provenance)`` captures the spec of the card's plot (raises ``SpecCaptureError`` with a user message).
SpecFactory = Callable[[bool], PlotSpec]

_SIZE_OF_LABEL = {v: k for k, v in SIZE_LABELS.items()}
_CREATE_PREFIX, _CREATE_SUFFIX = '+ Create "', '"'
#: Runs in the browser on every keystroke of the combobox: the list is the dashboards plus ``+ Create "<typed>"`` when the text
#: (whitespace collapsed, case-insensitive) names none of them. Done client-side so the entry is there when the menu opens; a
#: round trip to the server would show it one keystroke late. ``_CREATE_PREFIX`` is the marker of the entry.
_OFFER_CREATE_JS = r"""
const prefix = '+ Create "';
const norm = (t) => t.trim().replace(/\s+/g, ' ');
const base = cb_obj.completions.filter((c) => !c.startsWith(prefix));
const typed = norm(cb_obj.value_input || '');
const exists = base.some((c) => norm(c).toLowerCase() === typed.toLowerCase());
cb_obj.completions = (typed && !exists) ? base.concat([prefix + typed + '"']) : base;
"""


def clean_name(text: str | None) -> str:
    """The typed name with its whitespace collapsed (what a dashboard is called)."""
    return " ".join((text or "").split())


def create_option(text: str) -> str:
    """The dropdown entry that creates a dashboard called ``text``."""
    return f"{_CREATE_PREFIX}{clean_name(text)}{_CREATE_SUFFIX}"


def parse_create_option(value: str | None) -> str | None:
    """The name inside a ``+ Create "<name>"`` entry, or None when ``value`` is not one."""
    if value and value.startswith(_CREATE_PREFIX) and value.endswith(_CREATE_SUFFIX) and len(value) > len(_CREATE_PREFIX):
        return clean_name(value[len(_CREATE_PREFIX) : -len(_CREATE_SUFFIX)]) or None
    return None


def find_dashboard(text: str | None, names: dict[str, str]) -> str | None:
    """The id of the dashboard ``text`` names, comparing case-insensitively (``names``: dashboard id -> name)."""
    wanted = clean_name(text).casefold()
    if not wanted:
        return None
    return next((i for i, n in names.items() if clean_name(n).casefold() == wanted), None)


@dataclass
class DashboardHooks:
    """What the views need from the app to offer ☆: open the dialog, and find the dashboards that already hold a recipe."""

    add: Callable[[SpecFactory], None]
    names_with: Callable[[PlotSpec], list[str]]


@dataclass
class EditHooks:
    """What an expanded view needs to end a panel edit: write the plot back (*Update panel*) or leave it (*Cancel*)."""

    update: Callable[[], None]
    cancel: Callable[[], None]


class StarButton:
    """``☆`` / ``★`` button of a plot card. ``factory`` captures the spec; ``hooks`` is read at click time (set by the app)."""

    def __init__(self, factory: SpecFactory, hooks: Callable[[], DashboardHooks | None]) -> None:
        self._factory = factory
        self._hooks = hooks
        self.widget = pn.widgets.Button(
            name="☆",
            button_type="default",
            width=34,
            css_classes=["kabal-star-btn"],
            description="Add to dashboard",
            styles={"font-size": "16px", "color": "#1f3a5f", "background": "transparent", "border": "none", "cursor": "pointer", "padding": "0 6px"},
            align="center",
            margin=0,
        )
        self.widget.on_click(self._clicked)

    def _clicked(self, _event: Any) -> None:
        hooks = self._hooks()
        if hooks is not None:
            hooks.add(self._factory)

    def set_visible(self, visible: bool) -> None:
        self.widget.visible = visible

    def refresh(self) -> None:
        """★ with the dashboard names when this plot is already in a dashboard, ☆ otherwise; disabled when it cannot be captured."""
        hooks = self._hooks()
        if hooks is None:
            self.widget.disabled = True
            return
        try:
            spec = self._factory(False)
        except SpecCaptureError as exc:
            self.widget.disabled = True
            self.widget.name = "☆"
            self.widget.description = str(exc)
            return
        except Exception:
            logger.exception("Could not capture the plot for the dashboard star")
            self.widget.disabled = True
            return
        self.widget.disabled = False
        names = hooks.names_with(spec)
        self.widget.name = "★" if names else "☆"
        self.widget.description = ("In dashboard: " + ", ".join(names) + " — click to add it again") if names else "Add to dashboard"


class AddToDashboardDialog:
    """The dialog body: choose / create a dashboard, title, size; then a confirmation with an *Open dashboard* shortcut."""

    def __init__(
        self,
        catalog_getter: Callable[[], CatalogManager | None],
        on_close: Callable[[], None],
        on_open_dashboard: Callable[[str], None],
        on_added: Callable[[], None],
    ) -> None:
        self._catalog_getter = catalog_getter
        self._on_close = on_close
        self._on_open = on_open_dashboard
        self._on_added = on_added
        self._factory: SpecFactory | None = None
        self._added_to: str | None = None
        self._selected_id: str | None = None
        self._syncing = False
        self._build()

    # ------------------------------------------------------------------------------------------------------------ build

    def _build(self) -> None:
        self.title = pn.pane.HTML("<h3 style='margin:0;'>Add to dashboard</h3>", margin=0)
        self.what = pn.pane.HTML("", margin=(0, 0, 8, 0), css_classes=["kabal-add-dash-what"])
        # ONE combobox: a dropdown of the existing dashboards that also accepts typing (typing filters the list; a name that matches
        # none offers ``+ Create "<name>"``; Enter or a click on it creates the dashboard and selects it)
        self.combo = pn.widgets.AutocompleteInput(
            name="Dashboard", options=[], value="", value_input="", restrict=False, case_sensitive=False, min_characters=0,
            search_strategy="includes", placeholder="Choose, or type a name to create one", width=300, css_classes=["kabal-add-dash-combo"], margin=(0, 0, 4, 0),
        )  # fmt: skip
        self.combo.param.watch(self._committed, "value")
        self.combo.jscallback(value_input=_OFFER_CREATE_JS)
        self.panel_title = pn.widgets.TextInput(name="Panel title (optional)", value="", width=300, css_classes=["kabal-add-dash-title"], margin=(0, 0, 4, 0))
        self.size = pn.widgets.Select(name="Size", options=size_options(2), value="1×1", width=100, css_classes=["kabal-add-dash-size"], margin=(0, 0, 4, 0))
        self.error = pn.pane.HTML("", margin=0, css_classes=["kabal-add-dash-error"])
        self.add_btn = pn.widgets.Button(name="Add panel", button_type="primary", width=110, css_classes=["kabal-add-dash-ok"])
        self.cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=90, css_classes=["kabal-add-dash-cancel"])
        self.open_btn = pn.widgets.Button(name="Open dashboard", button_type="primary", width=140, visible=False, css_classes=["kabal-add-dash-open"])
        self.close_btn = pn.widgets.Button(name="Close", button_type="default", width=90, visible=False, css_classes=["kabal-add-dash-close"])
        self.add_btn.on_click(lambda _e: self._add())
        self.cancel_btn.on_click(lambda _e: self._on_close())
        self.close_btn.on_click(lambda _e: self._on_close())
        self.open_btn.on_click(lambda _e: self._open())
        self.form = pn.Column(self.what, self.combo, self.panel_title, self.size, self.error, margin=0)
        self.buttons = pn.Row(self.cancel_btn, self.add_btn, self.open_btn, self.close_btn, margin=(10, 0, 0, 0), styles={"gap": "8px", "justify-content": "flex-end"})
        self.content = pn.Column(self.title, self.form, self.buttons, css_classes=["kabal-add-dash-dialog"], styles={"min-width": "360px", "padding": "18px 24px 22px 24px", "gap": "6px"}, margin=0)

    # ------------------------------------------------------------------------------------------------------------ open

    def open_for(self, factory: SpecFactory) -> pn.Column:
        """Prepare the dialog for the plot captured by ``factory`` and return its content."""
        self._factory = factory
        self._added_to = None
        self.reset_visibility()
        self.error.object = ""
        self.form.visible = True
        self.add_btn.visible = self.cancel_btn.visible = True
        self.open_btn.visible = self.close_btn.visible = False
        self.panel_title.value = ""
        store = self._store()
        names = self._names()
        last = store.get_last_dashboard_id() if store else None
        # default: the last dashboard used in this project (the first one when none was used yet; empty without dashboards)
        default = last if last in names else next(iter(names), None)
        self._select(default)
        try:
            spec = factory(False)
            catalog = self._catalog_getter()
            title = panel_render.auto_title(spec, catalog) if catalog else spec.kind
            self.what.object = (
                f"<div style='font-size:13px; color:#475569;'>Adding <b>{html.escape(title)}</b><br>"
                f"<span style='font-size:12px;'>{html.escape(panel_render.auto_subtitle(spec))}</span></div>"
            )
        except SpecCaptureError as exc:
            self.what.object = ""
            self.error.object = _error_html(str(exc))
            self.add_btn.disabled = True
        else:
            self.add_btn.disabled = False
        return self.content

    def _store(self) -> DashboardStore | None:
        catalog = self._catalog_getter()
        return DashboardStore(catalog) if catalog else None

    def _names(self) -> dict[str, str]:
        """Dashboard id -> name of the project's dashboards, in the picker order."""
        store = self._store()
        return {d.dashboard_id: d.name for d in store.list_dashboards()} if store else {}

    def _select(self, dashboard_id: str | None) -> None:
        """Show ``dashboard_id`` (None: nothing) in the combobox and fit the size options to its columns."""
        names = self._names()
        self._selected_id = dashboard_id if dashboard_id in names else None
        name = names.get(self._selected_id, "") if self._selected_id else ""
        self._syncing = True
        try:
            self.combo.options = list(names.values())
            self.combo.value = name
            self.combo.value_input = name
        finally:
            self._syncing = False
        store = self._store()
        columns = 2
        if self._selected_id and store:
            info = store.get_dashboard(self._selected_id)
            columns = info.columns if info else 2
        current = self.size.value
        self.size.options = size_options(columns)
        self.size.value = current if current in size_options(columns) else "1×1"

    def _committed(self, event: Any) -> None:
        """Enter or a click on an entry: select the dashboard, creating it when the text (or ``+ Create``) names none."""
        if self._syncing:
            return
        self.resolve(event.new)

    def resolve(self, text: str | None) -> str | None:
        """Select the dashboard ``text`` names, comparing case-insensitively, or create it when it names none.

        Returns its id, or None with the reason in the error line (an empty name is rejected).
        """
        self.error.object = ""
        name = parse_create_option(text) or clean_name(text)
        if not name:
            self._selected_id = None
            self.error.object = _error_html("Enter or choose a dashboard name.")
            return None
        store = self._store()
        if store is None:
            return None
        existing = find_dashboard(name, self._names())
        try:
            dashboard_id = existing or store.create_dashboard(name).dashboard_id
        except DashboardError as exc:
            self._selected_id = None
            self.error.object = _error_html(str(exc))
            return None
        self._select(dashboard_id)
        return dashboard_id

    # ------------------------------------------------------------------------------------------------------------ actions

    def _add(self) -> None:
        store = self._store()
        if store is None or self._factory is None:
            return
        self.error.object = ""
        try:
            spec = self._factory(True)
            # what the combobox shows now (typed text counts, also when Enter was not pressed)
            dashboard_id = self.resolve(self.combo.value_input)
            if dashboard_id is None:
                return
            info = store.get_dashboard(dashboard_id)
            if info is None:
                raise DashboardError("This dashboard no longer exists.")
            w, h = _SIZE_OF_LABEL[self.size.value]
            title = " ".join((self.panel_title.value or "").split()) or None
            store.add_panel(info.dashboard_id, spec, w=w, h=h, title=title)
            store.set_last_dashboard_id(info.dashboard_id)
        except (DashboardError, SpecCaptureError) as exc:
            self.error.object = _error_html(str(exc))
            return
        except Exception as exc:
            logger.exception("Could not add the panel to the dashboard")
            self.error.object = _error_html(f"Could not add the panel: {exc}")
            return
        self._added_to = info.dashboard_id
        count = store.get_dashboard(info.dashboard_id).panel_count  # type: ignore[union-attr]
        self.title.object = "<h3 style='margin:0;'>Added to dashboard</h3>"
        self.what.object = (
            f"<div class='kabal-add-dash-done' style='font-size:14px; color:#14532d;'>✓ Added to <b>{html.escape(info.name)}</b> "
            f"({count} panel{'s' if count != 1 else ''}).</div>"
        )
        self.combo.visible = self.panel_title.visible = self.size.visible = False
        self.add_btn.visible = self.cancel_btn.visible = False
        self.open_btn.visible = self.close_btn.visible = True
        self._on_added()

    def _open(self) -> None:
        if self._added_to:
            self._on_open(self._added_to)

    def reset_visibility(self) -> None:
        """Show the form widgets again (a dialog object is reused between openings)."""
        self.title.object = "<h3 style='margin:0;'>Add to dashboard</h3>"
        self.combo.visible = self.panel_title.visible = self.size.visible = True


def _error_html(message: str) -> str:
    return f"<span class='kabal-add-dash-error-text' style='color:#b91c1c; font-size:13px;'>{html.escape(message)}</span>"
