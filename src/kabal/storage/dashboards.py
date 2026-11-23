"""Dashboards and their panels (Phase 10, schema v10): CRUD over ``dashboards`` / ``dashboard_panels``.

A dashboard is an ordered flow grid of panels; a panel stores a PlotSpec (``core/plotspec.py``) as canonical JSON text.
UI-independent. Every write runs in one transaction and renumbers ``position`` / ``sort_order`` contiguously from 0, so the
order is always well defined. Names are unique per project ignoring case; invalid requests raise :class:`DashboardError`
with a message fit for the user (no silent failures). ``last_dashboard_id`` lives in ``app_meta`` like
``last_viewed_experiment_id``.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from kabal.core import plotspec
from kabal.core.plotspec import ParseResult, PlotSpec
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

COLUMN_CHOICES = (2, 3)
PANEL_HEIGHTS = (1, 2)
NAME_MAX_LEN = 120
#: Above this many panels the UI warns (the figure cache and the render time grow with the panel count); not enforced here.
SOFT_PANEL_LIMIT = 12
LAST_DASHBOARD_KEY = "last_dashboard_id"

_UNSET: Any = object()


class DashboardError(ValueError):
    """A dashboard request that cannot be honoured (message for the user)."""


@dataclass(frozen=True)
class DashboardInfo:
    """One dashboard row plus its panel count."""

    dashboard_id: str
    name: str
    description: str
    columns: int
    sort_order: int
    created_at: str
    updated_at: str
    panel_count: int = 0


@dataclass(frozen=True)
class PanelRecord:
    """One panel row (``spec_json`` as stored)."""

    panel_id: str
    dashboard_id: str
    position: int
    w: int
    h: int
    title: str | None
    kind: str
    spec_version: int
    spec_json: str
    created_at: str
    updated_at: str

    def load_spec(self) -> ParseResult:
        """Parse the stored spec (never raises); the title column is put into the parsed spec."""
        result = plotspec.parse(self.spec_json)
        if result.spec is not None and self.title:
            result = replace(result, spec=replace(result.spec, title=self.title))
        return result


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _new_id(prefix: str, exists: Any) -> str:
    for _ in range(100):
        candidate = f"{prefix}-{secrets.token_hex(4)}"
        if not exists(candidate):
            return candidate
    raise DashboardError("Could not create a unique id")  # 100 collisions of 32 bits: not a realistic case


class DashboardStore:
    """CRUD of dashboards and panels on top of a :class:`CatalogManager` connection."""

    def __init__(self, catalog: CatalogManager) -> None:
        self.catalog = catalog

    @property
    def _con(self) -> Any:
        return self.catalog.con

    # ---------------------------------------------------------------------------------------------------- transactions

    def _tx(self, fn: Any) -> Any:
        """Run ``fn`` in a transaction (committed on success, rolled back on any error)."""
        con = self._con
        con.execute("BEGIN TRANSACTION")
        try:
            result = fn()
            con.execute("COMMIT")
            return result
        except Exception:
            try:
                con.execute("ROLLBACK")
            except Exception:
                logger.exception("Rollback of a dashboard change failed")
            raise

    # -------------------------------------------------------------------------------------------------------- dashboards

    def _info_rows(self, where: str = "", params: list[Any] | None = None) -> list[DashboardInfo]:
        rows = self._con.execute(
            f"""
            SELECT d.dashboard_id, d.name, d.description, d.columns, d.sort_order, d.created_at, d.updated_at,
                   (SELECT count(*) FROM dashboard_panels p WHERE p.dashboard_id = d.dashboard_id)
            FROM dashboards d {where} ORDER BY d.sort_order, d.created_at, d.dashboard_id
            """,
            params or [],
        ).fetchall()
        return [DashboardInfo(r[0], r[1], r[2] or "", int(r[3]), int(r[4]), r[5], r[6], int(r[7])) for r in rows]

    def list_dashboards(self) -> list[DashboardInfo]:
        """Every dashboard of the project in picker order."""
        return self._info_rows()

    def get_dashboard(self, dashboard_id: str) -> DashboardInfo | None:
        rows = self._info_rows("WHERE d.dashboard_id = ?", [dashboard_id])
        return rows[0] if rows else None

    def _require(self, dashboard_id: str) -> DashboardInfo:
        info = self.get_dashboard(dashboard_id)
        if info is None:
            raise DashboardError("This dashboard no longer exists.")
        return info

    def _check_name(self, name: str, *, ignore_id: str | None = None) -> str:
        clean = " ".join((name or "").split())
        if not clean:
            raise DashboardError("Enter a name for the dashboard.")
        if len(clean) > NAME_MAX_LEN:
            raise DashboardError(f"The name is too long (at most {NAME_MAX_LEN} characters).")
        for d in self.list_dashboards():
            if d.dashboard_id != ignore_id and d.name.casefold() == clean.casefold():
                raise DashboardError(f"A dashboard called '{d.name}' already exists.")
        return clean

    def create_dashboard(self, name: str, columns: int = 2, description: str = "") -> DashboardInfo:
        """Create an empty dashboard at the end of the picker order."""
        clean = self._check_name(name)
        if columns not in COLUMN_CHOICES:
            raise DashboardError(f"A dashboard has {' or '.join(map(str, COLUMN_CHOICES))} columns.")

        def _do() -> str:
            dashboard_id = _new_id("DASH", lambda i: self.get_dashboard(i) is not None)
            order = int(self._con.execute("SELECT coalesce(max(sort_order) + 1, 0) FROM dashboards").fetchone()[0])
            now = _now()
            self._con.execute(
                "INSERT INTO dashboards (dashboard_id, name, description, columns, sort_order, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [dashboard_id, clean, description or "", columns, order, now, now],
            )
            return dashboard_id

        return self._require(self._tx(_do))

    def rename_dashboard(self, dashboard_id: str, name: str) -> DashboardInfo:
        self._require(dashboard_id)
        clean = self._check_name(name, ignore_id=dashboard_id)
        self._tx(
            lambda: self._con.execute(
                "UPDATE dashboards SET name = ?, updated_at = ? WHERE dashboard_id = ?", [clean, _now(), dashboard_id]
            )
        )
        return self._require(dashboard_id)

    def set_description(self, dashboard_id: str, description: str) -> DashboardInfo:
        self._require(dashboard_id)
        self._tx(
            lambda: self._con.execute(
                "UPDATE dashboards SET description = ?, updated_at = ? WHERE dashboard_id = ?",
                [description or "", _now(), dashboard_id],
            )
        )
        return self._require(dashboard_id)

    def set_columns(self, dashboard_id: str, columns: int) -> DashboardInfo:
        """Change the number of grid columns; panels wider than the new count are narrowed to it."""
        self._require(dashboard_id)
        if columns not in COLUMN_CHOICES:
            raise DashboardError(f"A dashboard has {' or '.join(map(str, COLUMN_CHOICES))} columns.")

        def _do() -> None:
            now = _now()
            self._con.execute(
                "UPDATE dashboards SET columns = ?, updated_at = ? WHERE dashboard_id = ?", [columns, now, dashboard_id]
            )
            self._con.execute(
                "UPDATE dashboard_panels SET w = ?, updated_at = ? WHERE dashboard_id = ? AND w > ?",
                [columns, now, dashboard_id, columns],
            )

        self._tx(_do)
        return self._require(dashboard_id)

    def move_dashboard(self, dashboard_id: str, new_index: int) -> list[DashboardInfo]:
        """Move a dashboard to ``new_index`` (0-based, clamped) in the picker order."""
        self._require(dashboard_id)

        def _do() -> None:
            ids = [d.dashboard_id for d in self.list_dashboards()]
            ids.remove(dashboard_id)
            ids.insert(max(0, min(new_index, len(ids))), dashboard_id)
            for order, did in enumerate(ids):
                self._con.execute("UPDATE dashboards SET sort_order = ? WHERE dashboard_id = ?", [order, did])

        self._tx(_do)
        return self.list_dashboards()

    def delete_dashboard(self, dashboard_id: str) -> None:
        """Delete a dashboard and its panels (experiments and data are not touched)."""
        self._require(dashboard_id)

        def _do() -> None:
            self._con.execute("DELETE FROM dashboard_panels WHERE dashboard_id = ?", [dashboard_id])
            self._con.execute("DELETE FROM dashboards WHERE dashboard_id = ?", [dashboard_id])
            for order, d in enumerate(self.list_dashboards()):
                self._con.execute(
                    "UPDATE dashboards SET sort_order = ? WHERE dashboard_id = ?", [order, d.dashboard_id]
                )

        self._tx(_do)
        if self.get_last_dashboard_id() == dashboard_id:
            self.catalog.set_meta(LAST_DASHBOARD_KEY, "")

    def duplicate_dashboard(self, dashboard_id: str, name: str | None = None) -> DashboardInfo:
        """Copy a dashboard with all its panels (new ids) to the end of the order; default name 'X (copy)', 'X (copy 2)', …"""
        src = self._require(dashboard_id)
        if name is None:
            base = f"{src.name} (copy)"
            name, n = base, 2
            taken = {d.name.casefold() for d in self.list_dashboards()}
            while name.casefold() in taken:
                name, n = f"{src.name} (copy {n})", n + 1
        clean = self._check_name(name)

        def _do() -> str:
            new_id = _new_id("DASH", lambda i: self.get_dashboard(i) is not None)
            order = int(self._con.execute("SELECT coalesce(max(sort_order) + 1, 0) FROM dashboards").fetchone()[0])
            now = _now()
            self._con.execute(
                "INSERT INTO dashboards (dashboard_id, name, description, columns, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [new_id, clean, src.description, src.columns, order, now, now],
            )
            for p in self.list_panels(dashboard_id):
                self._insert_panel(new_id, p.position, p.w, p.h, p.title, p.kind, p.spec_version, p.spec_json)
            return new_id

        return self._require(self._tx(_do))

    # ----------------------------------------------------------------------------------------------------------- panels

    @staticmethod
    def _record(r: Any) -> PanelRecord:
        return PanelRecord(r[0], r[1], int(r[2]), int(r[3]), int(r[4]), r[5], r[6], int(r[7]), r[8], r[9], r[10])

    _PANEL_COLS = "panel_id, dashboard_id, position, w, h, title, kind, spec_version, spec_json, created_at, updated_at"

    def list_panels(self, dashboard_id: str) -> list[PanelRecord]:
        """The panels of a dashboard in grid order."""
        rows = self._con.execute(
            f"SELECT {self._PANEL_COLS} FROM dashboard_panels WHERE dashboard_id = ? ORDER BY position, created_at, panel_id",
            [dashboard_id],
        ).fetchall()
        return [self._record(r) for r in rows]

    def get_panel(self, panel_id: str) -> PanelRecord | None:
        row = self._con.execute(
            f"SELECT {self._PANEL_COLS} FROM dashboard_panels WHERE panel_id = ?", [panel_id]
        ).fetchone()
        return self._record(row) if row else None

    def _require_panel(self, panel_id: str) -> PanelRecord:
        panel = self.get_panel(panel_id)
        if panel is None:
            raise DashboardError("This panel no longer exists.")
        return panel

    @staticmethod
    def _check_size(columns: int, w: int, h: int) -> None:
        if not 1 <= w <= columns:
            raise DashboardError(f"A panel is 1 to {columns} cells wide in this dashboard.")
        if h not in PANEL_HEIGHTS:
            raise DashboardError(f"A panel is {' or '.join(map(str, PANEL_HEIGHTS))} cells high.")

    def _insert_panel(
        self,
        dashboard_id: str,
        position: int,
        w: int,
        h: int,
        title: str | None,
        kind: str,
        version: int,
        spec_json: str,
    ) -> str:
        panel_id = _new_id("PNL", lambda i: self.get_panel(i) is not None)
        now = _now()
        self._con.execute(
            f"INSERT INTO dashboard_panels ({self._PANEL_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [panel_id, dashboard_id, position, w, h, title, kind, version, spec_json, now, now],
        )
        return panel_id

    def _renumber(self, dashboard_id: str, ordered_ids: list[str]) -> None:
        for pos, pid in enumerate(ordered_ids):
            self._con.execute("UPDATE dashboard_panels SET position = ? WHERE panel_id = ?", [pos, pid])

    def add_panel(
        self,
        dashboard_id: str,
        spec: PlotSpec,
        *,
        w: int = 1,
        h: int = 1,
        title: str | None = None,
        position: int | None = None,
    ) -> PanelRecord:
        """Add a panel holding ``spec`` (at the end, or at ``position``). ``title`` defaults to ``spec.title``."""
        info = self._require(dashboard_id)
        self._check_size(info.columns, w, h)
        title = (title if title is not None else spec.title) or None
        spec_json = plotspec.to_json(spec)

        def _do() -> str:
            ids = [p.panel_id for p in self.list_panels(dashboard_id)]
            pid = self._insert_panel(dashboard_id, len(ids), w, h, title, spec.kind, spec.spec_version, spec_json)
            at = len(ids) if position is None else max(0, min(position, len(ids)))
            ids.insert(at, pid)
            self._renumber(dashboard_id, ids)
            self._con.execute("UPDATE dashboards SET updated_at = ? WHERE dashboard_id = ?", [_now(), dashboard_id])
            return pid

        return self._require_panel(self._tx(_do))

    def update_panel(
        self,
        panel_id: str,
        *,
        spec: PlotSpec | None = None,
        w: int | None = None,
        h: int | None = None,
        title: Any = _UNSET,
    ) -> PanelRecord:
        """Change a panel's spec, size or title (``title=None`` clears it; leave it out to keep it)."""
        panel = self._require_panel(panel_id)
        info = self._require(panel.dashboard_id)
        new_w, new_h = (panel.w if w is None else w), (panel.h if h is None else h)
        self._check_size(info.columns, new_w, new_h)
        new_title = (
            panel.title
            if title is _UNSET
            else ((title or None) if isinstance(title, (str, type(None))) else str(title))
        )
        if isinstance(new_title, str):
            new_title = " ".join(new_title.split()) or None

        def _do() -> None:
            now = _now()
            if spec is not None:
                self._con.execute(
                    "UPDATE dashboard_panels SET kind = ?, spec_version = ?, spec_json = ? WHERE panel_id = ?",
                    [spec.kind, spec.spec_version, plotspec.to_json(spec), panel_id],
                )
            self._con.execute(
                "UPDATE dashboard_panels SET w = ?, h = ?, title = ?, updated_at = ? WHERE panel_id = ?",
                [new_w, new_h, new_title, now, panel_id],
            )
            self._con.execute("UPDATE dashboards SET updated_at = ? WHERE dashboard_id = ?", [now, panel.dashboard_id])

        self._tx(_do)
        return self._require_panel(panel_id)

    def move_panel(self, panel_id: str, new_position: int) -> list[PanelRecord]:
        """Move a panel to ``new_position`` (0-based, clamped) inside its dashboard."""
        panel = self._require_panel(panel_id)

        def _do() -> None:
            ids = [p.panel_id for p in self.list_panels(panel.dashboard_id)]
            ids.remove(panel_id)
            ids.insert(max(0, min(new_position, len(ids))), panel_id)
            self._renumber(panel.dashboard_id, ids)
            self._con.execute(
                "UPDATE dashboards SET updated_at = ? WHERE dashboard_id = ?", [_now(), panel.dashboard_id]
            )

        self._tx(_do)
        return self.list_panels(panel.dashboard_id)

    def move_panel_to_dashboard(self, panel_id: str, dashboard_id: str, position: int | None = None) -> PanelRecord:
        """Move a panel to the end (or ``position``) of another dashboard; its width is narrowed to that dashboard's columns."""
        panel = self._require_panel(panel_id)
        target = self._require(dashboard_id)
        if panel.dashboard_id == dashboard_id:
            if position is not None:
                self.move_panel(panel_id, position)
            return self._require_panel(panel_id)
        new_w = min(panel.w, target.columns)

        def _do() -> None:
            now = _now()
            self._con.execute("DELETE FROM dashboard_panels WHERE panel_id = ?", [panel_id])
            ids = [p.panel_id for p in self.list_panels(dashboard_id)]
            self._con.execute(
                f"INSERT INTO dashboard_panels ({self._PANEL_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    panel_id,
                    dashboard_id,
                    len(ids),
                    new_w,
                    panel.h,
                    panel.title,
                    panel.kind,
                    panel.spec_version,
                    panel.spec_json,
                    panel.created_at,
                    now,
                ],
            )
            ids.insert(len(ids) if position is None else max(0, min(position, len(ids))), panel_id)
            self._renumber(dashboard_id, ids)
            self._renumber(panel.dashboard_id, [p.panel_id for p in self.list_panels(panel.dashboard_id)])
            self._con.execute(
                "UPDATE dashboards SET updated_at = ? WHERE dashboard_id IN (?, ?)",
                [now, dashboard_id, panel.dashboard_id],
            )

        self._tx(_do)
        return self._require_panel(panel_id)

    def duplicate_panel(self, panel_id: str) -> PanelRecord:
        """Copy a panel right after the original."""
        panel = self._require_panel(panel_id)

        def _do() -> str:
            ids = [p.panel_id for p in self.list_panels(panel.dashboard_id)]
            pid = self._insert_panel(
                panel.dashboard_id,
                len(ids),
                panel.w,
                panel.h,
                panel.title,
                panel.kind,
                panel.spec_version,
                panel.spec_json,
            )
            ids.insert(ids.index(panel_id) + 1, pid)
            self._renumber(panel.dashboard_id, ids)
            self._con.execute(
                "UPDATE dashboards SET updated_at = ? WHERE dashboard_id = ?", [_now(), panel.dashboard_id]
            )
            return pid

        return self._require_panel(self._tx(_do))

    def remove_panel(self, panel_id: str) -> None:
        panel = self._require_panel(panel_id)

        def _do() -> None:
            self._con.execute("DELETE FROM dashboard_panels WHERE panel_id = ?", [panel_id])
            self._renumber(panel.dashboard_id, [p.panel_id for p in self.list_panels(panel.dashboard_id)])
            self._con.execute(
                "UPDATE dashboards SET updated_at = ? WHERE dashboard_id = ?", [_now(), panel.dashboard_id]
            )

        self._tx(_do)

    # ----------------------------------------------------------------------------------------------------------- queries

    def find_panels_with_recipe(self, spec: PlotSpec) -> list[tuple[DashboardInfo, PanelRecord]]:
        """Panels whose spec plots the same thing as ``spec`` (see :func:`plotspec.recipe_key`), for the star on plot cards.

        Panels whose stored spec cannot be parsed are skipped.
        """
        wanted = plotspec.recipe_key(spec)
        found: list[tuple[DashboardInfo, PanelRecord]] = []
        for dash in self.list_dashboards():
            for panel in self.list_panels(dash.dashboard_id):
                if panel.kind != spec.kind:
                    continue
                parsed = plotspec.parse(panel.spec_json)
                if parsed.spec is not None and plotspec.recipe_key(parsed.spec) == wanted:
                    found.append((dash, panel))
        return found

    def panels_using_experiment(self, experiment_id: str) -> list[PanelRecord]:
        """Panels whose spec lists ``experiment_id`` (informational: deleting an experiment leaves its panels as placeholders)."""
        out: list[PanelRecord] = []
        for dash in self.list_dashboards():
            for panel in self.list_panels(dash.dashboard_id):
                parsed = plotspec.parse(panel.spec_json)
                if parsed.spec is not None and experiment_id in parsed.spec.experiment_ids:
                    out.append(panel)
        return out

    # ------------------------------------------------------------------------------------------------------ app_meta

    def get_last_dashboard_id(self) -> str | None:
        """The dashboard shown last, if it still exists."""
        value = self.catalog.get_meta(LAST_DASHBOARD_KEY)
        return value if value and self.get_dashboard(value) is not None else None

    def set_last_dashboard_id(self, dashboard_id: str | None) -> None:
        self.catalog.set_meta(LAST_DASHBOARD_KEY, dashboard_id or "")


def reset_profile_default(store: DashboardStore, day: str = "2026-11-23") -> int:
    """Round 1123j (one-time): the measured-reference "Draw as profile" default of 1123i was a mistake: XRD panels created or updated
    on ``day`` that carry ``measured_mode = "pattern"`` go back to ``"sticks"``. Returns the number of panels reset. Panels of other
    days keep what the user chose."""
    done = 0
    for info in store.list_dashboards():
        for rec in store.list_panels(info.dashboard_id):
            if not rec.kind.startswith("xrd_") or not (str(rec.created_at).startswith(day) or str(rec.updated_at).startswith(day)):
                continue
            result = rec.load_spec()
            spec = result.spec
            if spec is None or spec.display.get("measured_mode") != "pattern":
                continue
            store.update_panel(rec.panel_id, spec=replace(spec, display={**spec.display, "measured_mode": "sticks"}))
            done += 1
    return done
