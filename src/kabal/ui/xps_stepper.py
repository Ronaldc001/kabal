"""The step indicator of the guided XPS workflow (variant C of ``docs/mockups/xps_stepper/``, chosen 2026-11-17).

Four compact circles, each with its title and a one-line summary beside it, joined by a line::

    (✓) Calibrate ───── (2) Background ───── (3) Fit ───── (4) Quantify
        shift +0.75 eV      Shirley              opens after ②   opens after ③

* done = filled accent circle with ✓, accent title, green summary; the line after a done step is accent;
* the step shown = white circle with an accent ring and a pale halo, accent title;
* open but not done = grey ring, dark title; locked = pale ring and pale text (``cursor: not-allowed``);
* a summary that reports a problem is amber.

``value`` is the step shown (one of the values in ``items``); a click sets it, and the server may set it back (a locked step keeps the
current one, ``XpsSection._show_step``). Each item is a real ``<button>`` (keyboard focus, Enter / Space). Below 600 px of width the
summaries are hidden; below 420 px only the shown step keeps its title.
"""

from __future__ import annotations

from typing import ClassVar

import panel as pn
import param

#: one item: {"value": "① Calibrate", "num": "1", "title": "Calibrate", "sub": "shift +0.75 eV", "state": "done" | "todo" | "locked",
#: "warn": bool, "tip": "full status line"}
STATES = ("done", "todo", "locked")


class Stepper(pn.reactive.ReactiveHTML):
    """Circles + titles + summaries joined by a line; ``value`` = the step shown."""

    value = param.String(default="")
    items = param.List(default=[])

    _template = """
    <style>
      :host { display: block; width: 100%; }
      .wrap { container-type: inline-size; width: 100%; font-family: inherit; }
      .bar { display: flex; align-items: center; width: 100%; margin: 0; padding: 0; }
      .st { display: flex; align-items: center; gap: 8px; flex: 0 0 auto; min-width: 0; margin: 0; padding: 4px 8px 4px 4px;
            border: 0; border-radius: 22px; background: transparent; font: inherit; text-align: left; cursor: pointer; }
      .st:hover:not(.locked):not(.now) { background: #f4f6f9; }
      .st:focus-visible { outline: 2px solid #1f3a5f; outline-offset: 2px; }
      .st.locked { cursor: not-allowed; }
      .dot { flex: 0 0 28px; width: 28px; height: 28px; box-sizing: border-box; border-radius: 50%; display: flex; align-items: center;
             justify-content: center; font-size: 13px; font-weight: 700; line-height: 1; border: 2px solid #c9ccd1; color: #5b5e64;
             background: #ffffff; transition: box-shadow 120ms ease; }
      .txt { display: flex; flex-direction: column; min-width: 0; }
      .t { font-size: 14px; font-weight: 700; line-height: 18px; color: #3f4247; white-space: nowrap; }
      .s { font-size: 12px; line-height: 16px; color: #5b5e64; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 170px; }
      .st.done .dot { background: #1f3a5f; border-color: #1f3a5f; color: #ffffff; }
      .st.done .t { color: #1f3a5f; }
      .st.done .s { color: #15803d; }
      .st.now .dot { border-color: #1f3a5f; color: #1f3a5f; box-shadow: 0 0 0 4px #e3e9f1; }
      .st.now.done .dot { color: #ffffff; }
      .st.now .t { color: #1f3a5f; }
      .st.locked .dot { border-color: #e3e1dc; color: #b3b8bf; }
      .st.locked .t, .st.locked .s { color: #9aa0a6; }
      .st .s.warn, .st.done .s.warn { color: #b45309; }
      .ln { flex: 1 1 24px; min-width: 16px; height: 2px; margin: 0 8px; border-radius: 1px; background: #e3e1dc; }
      .ln.done { background: #1f3a5f; }
      @container (max-width: 600px) { .s { display: none; } .ln { margin: 0 4px; } }
      @container (max-width: 420px) { .st:not(.now) .txt { display: none; } }
    </style>
    <div id="wrap" class="wrap"><div id="bar" class="bar" role="tablist" aria-label="Steps of the XPS workflow"></div></div>
    """

    _scripts: ClassVar[dict[str, str]] = {
        "render": """
            state.draw = () => {
                bar.innerHTML = '';
                const items = data.items || [];
                items.forEach((it, i) => {
                    if (i > 0) {
                        const ln = document.createElement('span');
                        ln.className = 'ln' + (items[i - 1].state === 'done' ? ' done' : '');
                        bar.appendChild(ln);
                    }
                    const b = document.createElement('button');
                    const now = it.value === data.value;
                    b.type = 'button';
                    b.className = 'st kx-step ' + it.state + (now ? ' now' : '');
                    b.setAttribute('role', 'tab');
                    b.setAttribute('aria-selected', now ? 'true' : 'false');
                    b.setAttribute('data-step', it.value);
                    if (it.state === 'locked') b.setAttribute('aria-disabled', 'true');
                    b.title = it.tip || '';
                    const dot = document.createElement('span');
                    dot.className = 'dot';
                    dot.textContent = it.state === 'done' ? '✓' : it.num;
                    const txt = document.createElement('span');
                    txt.className = 'txt';
                    const t = document.createElement('span');
                    t.className = 't';
                    t.textContent = it.title;
                    const s = document.createElement('span');
                    s.className = 's' + (it.warn ? ' warn' : '');
                    s.textContent = it.sub || '';
                    txt.appendChild(t);
                    if (it.sub) txt.appendChild(s);
                    b.appendChild(dot);
                    b.appendChild(txt);
                    b.addEventListener('click', () => { data.value = it.value; });
                    bar.appendChild(b);
                });
            };
            state.draw();
        """,
        "items": "if (state.draw) state.draw();",
        "value": "if (state.draw) state.draw();",
    }

    def item(self, value: str) -> dict | None:
        """The item of one step (tests and the section read the state from here)."""
        return next((it for it in self.items if it.get("value") == value), None)


__all__ = ["STATES", "Stepper"]
