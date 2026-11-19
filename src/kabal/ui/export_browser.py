"""Which browser renders the exports on the server (2026-11-19), and the browser-side fallback.

kaleido renders SVG / PDF / PNG / TIFF with a Chromium-based browser on the machine Kabal runs on. On a desktop that is the user's own
Chrome or Edge; in GitHub Codespaces Kabal runs on a Linux server, where a browser must be installed (``.devcontainer``). The search
order is Chrome → Edge → any other Chromium (Chromium, Brave, Vivaldi), plus a Chrome that kaleido downloaded itself
(``kaleido.get_chrome``). A browser set by the user in ``BROWSER_PATH`` wins. The one found is handed to kaleido through
``BROWSER_PATH`` (kaleido's own search would try Chromium before Edge).

When none is found the Export dialog makes PNG and SVG in the user's browser instead (``Plotly.toImage``, at the template's size and
dpi) and says so; TIFF and PDF need the server path.
"""

from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

#: the search order (key, name shown, executable names)
_ORDER: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("chrome", "Google Chrome", ("chrome", "google-chrome", "google-chrome-stable", "Google Chrome", "Google Chrome for Testing")),
    ("edge", "Microsoft Edge", ("msedge", "microsoft-edge", "microsoft-edge-stable", "Microsoft Edge")),
    ("chromium", "Chromium", ("chromium", "chromium-browser", "Chromium")),
    ("brave", "Brave", ("brave", "brave-browser", "Brave Browser")),
    ("vivaldi", "Vivaldi", ("vivaldi", "Vivaldi")),
)


@dataclass(frozen=True)
class ServerBrowser:
    """The browser kaleido renders with: its name and executable."""

    name: str
    path: str


def _typical_paths(key: str) -> tuple[str, ...]:
    try:
        from choreographer.browsers._chrome_constants import (
            chromium_based_browsers,  # where kaleido's library knows to look
        )

        info = chromium_based_browsers.get(key)
        return tuple(info.typical_paths) if info is not None else ()
    except (ImportError, AttributeError, TypeError):  # an internal module of a dependency: never needed for the search to work
        return ()


def _is_exe(path: str | None) -> bool:
    return bool(path) and Path(str(path)).is_file() and os.access(str(path), os.X_OK)


def _kaleido_download() -> str | None:
    """The Chrome that ``kaleido.get_chrome()`` downloaded (Chrome for Testing), if any."""
    try:
        from choreographer.cli._cli_utils import get_chrome_download_path

        p = get_chrome_download_path(mkdir=False)
        return str(p) if p is not None and p.exists() else None
    except (ImportError, AttributeError, OSError, TypeError, ValueError):  # an internal module of a dependency: the other places are still searched
        return None


def find_server_browser() -> ServerBrowser | None:
    """The browser kaleido should use (see the module docstring), or None."""
    env = os.environ.get("BROWSER_PATH")
    if _is_exe(env):
        return ServerBrowser("the browser in BROWSER_PATH", str(env))
    for key, name, exe_names in _ORDER:
        for exe in exe_names:
            found = shutil.which(exe)
            if _is_exe(found):
                return ServerBrowser(name, str(found))
        for candidate in _typical_paths(key):
            if _is_exe(candidate):
                return ServerBrowser(name, candidate)
        if key == "chrome" and (dl := _kaleido_download()):
            return ServerBrowser("Chrome for Testing (downloaded by kaleido)", dl)
    return None


def server_browser() -> ServerBrowser | None:
    """:func:`find_server_browser`, handed to kaleido (``BROWSER_PATH``) so it uses the same one. Logged once per change."""
    found = find_server_browser()
    if found is not None and os.environ.get("BROWSER_PATH") != found.path:
        os.environ["BROWSER_PATH"] = found.path
    key = found.path if found is not None else None
    if key != getattr(server_browser, "_last", "unset"):
        server_browser._last = key  # type: ignore[attr-defined]
        if found is None:
            logger.warning("Export: no Chrome, Edge or other Chromium on this machine; PNG / SVG are made in the user's browser")
        else:
            logger.info("Export: kaleido renders with %s (%s)", found.name, found.path)
    return found


#: the script of a browser-side export (PNG / SVG with Plotly.toImage). Like "Copy as picture": the click asks Python for the export
#: figure (a token in a hidden input), Python answers in a hidden text area (``token|{json}`` or ``token!error``), the page renders the
#: figure off screen at the template's size and scale and downloads the file; the outcome goes back through a third hidden input.
BROWSER_EXPORT_JS = """
const token = String(Date.now());
req.value = fmt + ":" + token;
const t0 = Date.now();
const report = (text) => { result.value = text + "|" + Date.now(); };
const poll = () => {
  const v = src.value || "";
  if (v.startsWith(token + "!")) { report("error:" + v.slice(token.length + 1)); return; }
  if (!v.startsWith(token + "|")) {
    if (Date.now() - t0 > 30000) { report("error:the figure took too long to prepare"); return; }
    setTimeout(poll, 100); return;
  }
  const job = JSON.parse(v.slice(token.length + 1));
  const P = window.Plotly;
  if (!P) { report("error:Plotly is not loaded in this page"); return; }
  const div = document.createElement("div");
  div.style.cssText = "position:fixed; left:-10000px; top:0; width:" + job.width + "px; height:" + job.height + "px;";
  document.body.appendChild(div);
  P.newPlot(div, job.figure.data, Object.assign({}, job.figure.layout, {width: job.width, height: job.height}), {staticPlot: true})
    .then(() => P.toImage(div, {format: job.format, width: job.width, height: job.height, scale: job.scale}))
    .then((url) => {
      const a = document.createElement("a");
      a.href = url; a.download = job.filename; document.body.appendChild(a); a.click(); a.remove();
      report("ok:" + job.format + ":" + job.pixels);
    })
    .catch((e) => report("error:" + String(e && e.message || e)))
    .finally(() => { try { P.purge(div); } catch (e) {} div.remove(); });
};
poll();
"""

__all__ = ["BROWSER_EXPORT_JS", "ServerBrowser", "find_server_browser", "server_browser"]
