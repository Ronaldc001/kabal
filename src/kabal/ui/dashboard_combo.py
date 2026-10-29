"""The dashboard combobox of the ☆ dialog: a field with a ▾ button that lists the dashboards.

Clicking the field or ▾ opens the FULL list (every dashboard with its ``(N panels)``) without typing; typing filters it; the last
entry is always the way to make a new dashboard: ``+ New dashboard…`` while nothing new is typed, ``+ Create "<text>"`` once the
text names no dashboard. ↑ / ↓ move, Enter chooses, Esc closes the list.

Bokeh's ``AutocompleteInput`` could not do this (it filters the list by the text already in the field when it is focused, and it
cannot keep an extra last entry), hence this small component. The pure functions below are the specification of what the list
shows; the script of :class:`DashboardCombo` mirrors ``menu_entries`` in the browser (no server round trip per keystroke), and the
visual tests check the two agree.
"""

from __future__ import annotations

import re
from typing import ClassVar

import panel as pn
import param

NEW_ENTRY = "+ New dashboard…"
PLACEHOLDER = "Search or type a new name…"
_CREATE_PREFIX, _CREATE_SUFFIX = '+ Create "', '"'
_LABEL_SUFFIX = re.compile(r"\s*\(\d+ panels?\)$")


def clean_name(text: str | None) -> str:
    """The typed name with its whitespace collapsed (what a dashboard is called)."""
    return " ".join((text or "").split())


def create_option(text: str) -> str:
    """The list entry that makes a dashboard called ``text``."""
    return f"{_CREATE_PREFIX}{clean_name(text)}{_CREATE_SUFFIX}"


def parse_create_option(value: str | None) -> str | None:
    """The name inside a ``+ Create "<name>"`` entry, or None when ``value`` is not one."""
    if (
        value
        and value.startswith(_CREATE_PREFIX)
        and value.endswith(_CREATE_SUFFIX)
        and len(value) > len(_CREATE_PREFIX)
    ):
        return clean_name(value[len(_CREATE_PREFIX) : -len(_CREATE_SUFFIX)]) or None
    return None


def option_label(name: str, panel_count: int) -> str:
    """The list entry of an existing dashboard: its name and how many panels it holds."""
    return f"{name}  ({panel_count} panel{'s' if panel_count != 1 else ''})"


def find_dashboard(text: str | None, names: dict[str, str]) -> str | None:
    """The id of the dashboard ``text`` names, comparing case-insensitively (``names``: dashboard id -> name).

    ``text`` is a dashboard name or an entry of the list (name + ``(N panels)``).
    """
    typed = clean_name(text)
    for wanted in (typed.casefold(), _LABEL_SUFFIX.sub("", typed).casefold()):
        if wanted:
            found = next((i for i, n in names.items() if clean_name(n).casefold() == wanted), None)
            if found:
                return found
    return None


def menu_entries(typed: str | None, labels: list[str], *, filtering: bool) -> list[tuple[str, str]]:
    """What the open list shows, as ``(kind, label)`` with kind ``existing`` / ``new`` / ``create``.

    ``filtering`` is False right after the list was opened by a click on the field or ▾ (everything is shown, whatever the field
    holds) and True once the user typed. The last entry is ``+ Create "<text>"`` when the text names no dashboard, else
    ``+ New dashboard…`` (empty text, or a name that exists).
    """
    text = clean_name(typed)
    low = text.casefold()
    shown = [label for label in labels if low in clean_name(label).casefold()] if (filtering and text) else list(labels)
    exists = any(
        clean_name(label).casefold() == low or _LABEL_SUFFIX.sub("", clean_name(label)).casefold() == low
        for label in labels
    )
    entries = [("existing", label) for label in shown]
    entries.append(("new", NEW_ENTRY) if (not text or exists) else ("create", create_option(text)))
    return entries


class DashboardCombo(pn.reactive.ReactiveHTML):
    """Text field + ▾ button + list. ``text`` is what the field holds; ``committed`` is ``[n, value]`` of the last choice."""

    options = param.List(default=[], doc="Labels of the existing dashboards, e.g. 'Board 1  (2 panels)'")
    text = param.String(default="", doc="The text in the field (typed or chosen)")
    committed = param.List(
        default=[0, ""], doc="[counter, value] of the last choice (Enter, a click on an entry, or a typed name + Enter)"
    )
    placeholder = param.String(default=PLACEHOLDER)

    _template = """
    <style>
      .wrap { position: relative; width: 100%; font: 13px/1.4 sans-serif; }
      .field { display: flex; align-items: stretch; }
      input { flex: 1; min-width: 0; box-sizing: border-box; height: 32px; padding: 0 8px; border: 1px solid #c8ccd2; border-right: 0;
              border-radius: 4px 0 0 4px; font: inherit; }
      input:focus { outline: none; border-color: #1f3a5f; }
      button { width: 30px; border: 1px solid #c8ccd2; border-radius: 0 4px 4px 0; background: #f4f5f7; cursor: pointer; font-size: 12px; color: #1f3a5f; }
      .menu { display: none; position: absolute; left: 0; right: 0; top: 100%; z-index: 1000; max-height: 240px; overflow-y: auto; background: #fff;
              border: 1px solid #c8ccd2; border-radius: 4px; box-shadow: 0 4px 12px rgba(0,0,0,.15); }
      .menu.open { display: block; }
      .item { padding: 6px 10px; cursor: pointer; white-space: pre; }
      .item.active { background: #e3ecf8; }
      .item.extra { border-top: 1px solid #e5e7eb; color: #1f3a5f; font-weight: 600; }
    </style>
    <div id="wrap" class="wrap">
      <div class="field"><input id="inp" type="text" autocomplete="off" spellcheck="false" aria-label="Dashboard"/><button id="btn" type="button" tabindex="-1" aria-label="Show the dashboards">▾</button></div>
      <div id="menu" class="menu" role="listbox"></div>
    </div>
    """

    _scripts: ClassVar[dict[str, str]] = {
        "render": """
            const NEW = '+ New dashboard…';
            const norm = (t) => t.trim().replace(/\\s+/g, ' ');
            const bare = (t) => norm(t).replace(/ ?\\(\\d+ panels?\\)$/, '').toLowerCase();
            state.open = false; state.filtering = false; state.active = 0; state.items = [];
            inp.value = data.text; inp.placeholder = data.placeholder;
            // mirrors menu_entries() of dashboard_combo.py
            const entries = () => {
                const typed = norm(inp.value), low = typed.toLowerCase();
                const shown = (state.filtering && typed) ? data.options.filter((o) => norm(o).toLowerCase().includes(low)) : data.options.slice();
                const exists = data.options.some((o) => norm(o).toLowerCase() === low || bare(o) === low);
                const items = shown.map((o) => ({ kind: 'existing', label: o }));
                items.push((!typed || exists) ? { kind: 'new', label: NEW } : { kind: 'create', label: '+ Create "' + typed + '"' });
                return items;
            };
            const mark = () => {
                Array.from(menu.children).forEach((el, i) => el.classList.toggle('active', i === state.active));
                const cur = menu.children[state.active];
                if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: 'nearest' });
            };
            const draw = () => {
                state.items = entries();
                if (state.active >= state.items.length) state.active = state.items.length - 1;
                menu.innerHTML = '';
                state.items.forEach((e, i) => {
                    const d = document.createElement('div');
                    d.className = 'item' + (e.kind !== 'existing' ? ' extra' : '');
                    d.setAttribute('role', 'option');
                    d.textContent = e.label;
                    d.addEventListener('mousedown', (ev) => { ev.preventDefault(); choose(i); });
                    d.addEventListener('mouseenter', () => { state.active = i; mark(); });
                    menu.appendChild(d);
                });
                mark();
            };
            const openMenu = (filtering) => {
                state.filtering = filtering;
                state.open = true;
                state.active = 0;
                if (!filtering) {  // the full list, with the dashboard shown in the field highlighted
                    const at = data.options.indexOf(inp.value);
                    if (at >= 0) state.active = at;
                }
                menu.classList.add('open');
                draw();
            };
            const closeMenu = () => { state.open = false; menu.classList.remove('open'); };
            const commit = (value) => { data.text = inp.value; data.committed = [Date.now() + Math.random(), value]; };
            const choose = (i) => {
                const e = state.items[i];
                if (!e) return;
                closeMenu();
                if (e.kind === 'existing') inp.value = e.label;
                else if (e.kind === 'new') inp.value = '';
                commit(e.label);
                inp.focus();
            };
            state.draw = draw; state.closeMenu = closeMenu;
            inp.addEventListener('input', () => { data.text = inp.value; openMenu(true); });
            inp.addEventListener('click', () => { if (!state.open) openMenu(false); });
            btn.addEventListener('mousedown', (ev) => { ev.preventDefault(); inp.focus(); state.open ? closeMenu() : openMenu(false); });
            inp.addEventListener('keydown', (ev) => {
                if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
                    ev.preventDefault();
                    if (!state.open) { openMenu(false); return; }
                    state.active = Math.max(0, Math.min(state.items.length - 1, state.active + (ev.key === 'ArrowDown' ? 1 : -1)));
                    mark();
                } else if (ev.key === 'Enter') {
                    ev.preventDefault();
                    if (state.open) choose(state.active); else commit(inp.value);
                } else if (ev.key === 'Escape' && state.open) {
                    ev.preventDefault(); ev.stopPropagation(); closeMenu();
                }
            });
            inp.addEventListener('blur', () => closeMenu());
        """,
        "text": "if (typeof inp !== 'undefined' && inp.value !== data.text) inp.value = data.text;",
        "options": "if (state.open && state.draw) state.draw();",
        "placeholder": "if (typeof inp !== 'undefined') inp.placeholder = data.placeholder;",
        "remove": "if (state.closeMenu) state.closeMenu();",
    }
