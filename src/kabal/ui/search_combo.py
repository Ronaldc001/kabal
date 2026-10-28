"""A searchable dropdown: the same behaviour as the dashboard combobox of the ☆ dialog (``dashboard_combo.py``) for any list of labels.

Clicking the field or ▾ opens the FULL list without typing; typing filters it; ↑ / ↓ move, Enter chooses, Esc closes. Choosing an
entry reports it in ``committed`` (``[counter, label]``) and clears the field, so the owner can add the choice to its own list
(chips) and the next choice starts from the full list again. The pure function :func:`filter_options` is the specification of what
the list shows; the script mirrors it in the browser (no server round trip per keystroke).
"""

from __future__ import annotations

from typing import ClassVar

import panel as pn
import param


def clean(text: str | None) -> str:
    """The typed text with its whitespace collapsed."""
    return " ".join((text or "").split())


def filter_options(typed: str | None, labels: list[str], *, filtering: bool) -> list[str]:
    """What the open list shows: every label right after a click on the field or ▾ (``filtering`` False), the labels that contain the
    typed text (case-insensitive) once the user typed."""
    text = clean(typed).casefold()
    if not filtering or not text:
        return list(labels)
    return [label for label in labels if text in clean(label).casefold()]


class SearchCombo(pn.reactive.ReactiveHTML):
    """Text field + ▾ button + list. ``committed`` is ``[n, label]`` of the last choice (``label`` is one of ``options``)."""

    options = param.List(default=[], doc="The labels offered")
    text = param.String(default="", doc="The text in the field")
    committed = param.List(default=[0, ""], doc="[counter, label] of the last choice")
    placeholder = param.String(default="Search…")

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
      .empty { padding: 6px 10px; color: #64748b; }
    </style>
    <div id="wrap" class="wrap">
      <div class="field"><input id="inp" type="text" autocomplete="off" spellcheck="false" aria-label="Search"/><button id="btn" type="button" tabindex="-1" aria-label="Show the list">▾</button></div>
      <div id="menu" class="menu" role="listbox"></div>
    </div>
    """

    _scripts: ClassVar[dict[str, str]] = {
        "render": """
            const norm = (t) => t.trim().replace(/\\s+/g, ' ');
            state.open = false; state.filtering = false; state.active = 0; state.items = [];
            inp.value = data.text; inp.placeholder = data.placeholder;
            // mirrors filter_options() of search_combo.py
            const entries = () => {
                const low = norm(inp.value).toLowerCase();
                return (state.filtering && low) ? data.options.filter((o) => norm(o).toLowerCase().includes(low)) : data.options.slice();
            };
            const mark = () => {
                Array.from(menu.children).forEach((el, i) => el.classList.toggle('active', i === state.active));
                const cur = menu.children[state.active];
                if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: 'nearest' });
            };
            const draw = () => {
                state.items = entries();
                if (state.active >= state.items.length) state.active = Math.max(0, state.items.length - 1);
                menu.innerHTML = '';
                if (!state.items.length) {
                    const e = document.createElement('div'); e.className = 'empty'; e.textContent = 'No match'; menu.appendChild(e); return;
                }
                state.items.forEach((label, i) => {
                    const d = document.createElement('div');
                    d.className = 'item'; d.setAttribute('role', 'option'); d.textContent = label;
                    d.addEventListener('mousedown', (ev) => { ev.preventDefault(); choose(i); });
                    d.addEventListener('mouseenter', () => { state.active = i; mark(); });
                    menu.appendChild(d);
                });
                mark();
            };
            const openMenu = (filtering) => { state.filtering = filtering; state.open = true; state.active = 0; menu.classList.add('open'); draw(); };
            const closeMenu = () => { state.open = false; menu.classList.remove('open'); };
            const choose = (i) => {
                const label = state.items[i];
                if (label === undefined) return;
                closeMenu();
                inp.value = ''; data.text = '';
                data.committed = [Date.now() + Math.random(), label];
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
                    if (state.open) choose(state.active);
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
