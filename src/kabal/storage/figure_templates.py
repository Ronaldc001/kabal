"""Figure style templates of a project (Phase 8d, schema v16): CRUD over ``figure_templates`` plus the project default.

The five built-in presets (``core/figure_template.py``) are code and read-only; this store holds the templates the user made,
duplicated or imported. The project default template id lives in ``app_meta`` (``figure_default_template``); an empty or dangling
value means the app default ``Kabal (screen)``. UI-independent; invalid requests raise :class:`TemplateError` with a message fit
for the user (no silent failures).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from kabal.core import figure_template as ft
from kabal.core.figure_template import FigureTemplate, TemplateError
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

DEFAULT_KEY = "figure_default_template"


@dataclass(frozen=True)
class ImportResult:
    """What an import added and everything the user should be told about it."""

    added: tuple[FigureTemplate, ...]
    warnings: tuple[str, ...]


_last_now: datetime | None = None


def _now() -> str:
    """Now (UTC, ISO), strictly later than the previous call (round 1124 night): two templates created within the clock's resolution
    (Windows) got the same ``created_at`` and the list fell back to the random id, so "in creation order" was not."""
    global _last_now
    now = datetime.now(UTC)
    if _last_now is not None and now <= _last_now:
        now = _last_now + timedelta(microseconds=1)
    _last_now = now
    return now.isoformat()


class FigureTemplateStore:
    """The templates of a project on top of a :class:`CatalogManager` connection."""

    def __init__(self, catalog: CatalogManager) -> None:
        self.catalog = catalog
        #: problems met when the stored rows were last read (an unreadable row is skipped and reported, never hidden)
        self.problems: list[str] = []

    @property
    def _con(self) -> Any:
        return self.catalog.con

    # ------------------------------------------------------------------------------------------------------- reading

    def project_templates(self) -> list[FigureTemplate]:
        """The user's templates, oldest first. Rows that cannot be read are skipped and listed in :attr:`problems`."""
        self.problems = []
        rows = self._con.execute(
            "SELECT template_id, template_json FROM figure_templates ORDER BY created_at, template_id"
        ).fetchall()
        out: list[FigureTemplate] = []
        for tid, text in rows:
            try:
                tpl, warnings = ft.from_json(text)
            except TemplateError as exc:
                msg = f"Template {tid} could not be read and is hidden: {exc}"
                logger.error(msg)
                self.problems.append(msg)
                continue
            for w in warnings:
                logger.warning("Template %s: %s", tid, w)
            self.problems.extend(f"Template '{tpl.name}': {w}" for w in warnings)
            # the row id is the truth (a hand-edited JSON cannot claim another id or become a built-in)
            out.append(replace(tpl, id=str(tid), origin=ft.ORIGIN_PROJECT))
        return out

    def all_templates(self) -> list[FigureTemplate]:
        """The built-in presets followed by the project's templates."""
        return [*ft.BUILTIN_TEMPLATES, *self.project_templates()]

    def get(self, template_id: str) -> FigureTemplate | None:
        """A template (built-in or project) by id, or None."""
        built = ft.builtin_by_id(template_id)
        if built is not None:
            return built
        for t in self.project_templates():
            if t.id == template_id:
                return t
        return None

    def _names(self, except_id: str | None = None) -> list[str]:
        return [t.name for t in self.all_templates() if t.id != except_id]

    # ------------------------------------------------------------------------------------------------------- writing

    def _insert(self, tpl: FigureTemplate) -> None:
        now = _now()
        self._con.execute(
            "INSERT INTO figure_templates (template_id, name, template_version, template_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [tpl.id, tpl.name, ft.TEMPLATE_VERSION, tpl.to_json(), now, now],
        )

    def create(self, name: str, base: FigureTemplate | None = None) -> FigureTemplate:
        """A new project template named ``name`` (made unique), a copy of ``base`` (default: ``Kabal (screen)``)."""
        base = base or ft.BUILTIN_TEMPLATES[0]
        tpl = replace(
            base,
            id=ft.new_template_id(),
            name=ft.unique_name(self._clean_name(name), self._names()),
            origin=ft.ORIGIN_PROJECT,
            based_on=base.based_on or (base.id if base.is_builtin else ""),
        )
        self._insert(tpl)
        return tpl

    def duplicate(self, template_id: str) -> FigureTemplate:
        """An editable copy of any template, named ``<name> (copy)`` (made unique)."""
        src = self.get(template_id)
        if src is None:
            raise TemplateError("That template no longer exists.")
        return self.create(f"{src.name} (copy)", base=src)

    def save(self, tpl: FigureTemplate) -> FigureTemplate:
        """Write the edited template. A built-in cannot be saved; a name already used by another template is refused."""
        if ft.builtin_by_id(tpl.id) is not None or tpl.is_builtin:
            raise TemplateError("Built-in templates are read-only. Duplicate it to make an editable copy.")
        name = self._clean_name(tpl.name)
        if name.casefold() in {n.casefold() for n in self._names(except_id=tpl.id)}:
            raise TemplateError(f"A template named '{name}' already exists. Choose another name.")
        tpl = replace(tpl, name=name, origin=ft.ORIGIN_PROJECT)
        n = self._con.execute("SELECT count(*) FROM figure_templates WHERE template_id = ?", [tpl.id]).fetchone()[0]
        if not n:
            raise TemplateError("That template no longer exists.")
        self._con.execute(
            "UPDATE figure_templates SET name = ?, template_version = ?, template_json = ?, updated_at = ? WHERE template_id = ?",
            [tpl.name, ft.TEMPLATE_VERSION, tpl.to_json(), _now(), tpl.id],
        )
        return tpl

    def rename(self, template_id: str, name: str) -> FigureTemplate:
        """Rename a project template (a built-in cannot be renamed)."""
        tpl = self.get(template_id)
        if tpl is None:
            raise TemplateError("That template no longer exists.")
        return self.save(replace(tpl, name=name))

    def figures_using(self, template_id: str) -> list[str]:
        """Names of the saved figures that reference the template (their own snapshot keeps them drawable)."""
        rows = self._con.execute("SELECT name FROM figures WHERE template_id = ? ORDER BY sort_order, name", [template_id]).fetchall()
        return [str(r[0]) for r in rows]

    def delete(self, template_id: str) -> None:
        """Delete a project template. Refused for a built-in and for a template a saved figure uses; deleting the default resets it."""
        if ft.builtin_by_id(template_id) is not None:
            raise TemplateError("Built-in templates cannot be deleted.")
        used = self.figures_using(template_id)
        if used:
            raise TemplateError(
                "This template is used by the figure(s): " + ", ".join(used) + ". Delete or restyle them first."
            )
        self._con.execute("DELETE FROM figure_templates WHERE template_id = ?", [template_id])
        if self.catalog.get_meta(DEFAULT_KEY) == template_id:
            self.catalog.set_meta(DEFAULT_KEY, "")

    # ---------------------------------------------------------------------------------------------------- project default

    def default_id(self) -> str:
        """The id of the project default template (``Kabal (screen)`` when none is set or the stored one is gone)."""
        value = (self.catalog.get_meta(DEFAULT_KEY) or "").strip()
        if value and self.get(value) is not None:
            return value
        return ft.DEFAULT_TEMPLATE_ID

    def default_template(self) -> FigureTemplate:
        """The project default template."""
        tpl = self.get(self.default_id())
        return tpl if tpl is not None else ft.BUILTIN_TEMPLATES[0]

    def set_default(self, template_id: str) -> None:
        """Make a template the project default."""
        if self.get(template_id) is None:
            raise TemplateError("That template no longer exists.")
        self.catalog.set_meta(DEFAULT_KEY, "" if template_id == ft.DEFAULT_TEMPLATE_ID else template_id)

    # ---------------------------------------------------------------------------------------------------- import / export

    def export_text(self, template_ids: list[str]) -> str:
        """The ``.json`` pack holding the given templates (built-in or project)."""
        found = [t for t in (self.get(i) for i in template_ids) if t is not None]
        if not found:
            raise TemplateError("Nothing to export: select a template first.")
        return ft.pack_to_json(found)

    def import_text(self, text: str) -> ImportResult:
        """Add the templates of a ``.json`` file (a pack or a single template) to the project. Every one is kept: a name or an
        id that already exists gets a new id / ``(2)`` suffix, nothing is replaced. All or none are stored."""
        templates, warnings = ft.pack_from_json(text)
        taken = self._names()
        used_ids = {t.id for t in self.all_templates()}
        added: list[FigureTemplate] = []
        out_warnings = list(warnings)
        con = self._con
        con.execute("BEGIN TRANSACTION")
        try:
            for tpl in templates:
                tid = tpl.id if (tpl.id not in used_ids and not tpl.id.startswith("builtin:")) else ft.new_template_id()
                name = ft.unique_name(tpl.name, taken)
                if name != tpl.name:
                    out_warnings.append(f"'{tpl.name}' already exists; imported as '{name}'.")
                new = replace(tpl, id=tid, name=name, origin=ft.ORIGIN_PROJECT)
                self._insert(new)
                taken.append(name)
                used_ids.add(tid)
                added.append(new)
            con.execute("COMMIT")
        except Exception:
            try:
                con.execute("ROLLBACK")
            except Exception:
                logger.exception("Rollback of a template import failed")
            raise
        return ImportResult(tuple(added), tuple(out_warnings))

    @staticmethod
    def _clean_name(name: str) -> str:
        n = " ".join(str(name or "").split())
        if not n:
            raise TemplateError("A template needs a name.")
        return n[: ft.NAME_MAX_LEN]
