"""Edit Experiment Info form polish (round 5): section headings, help texts under their own field, small outline ✓ Confirm buttons and
one "✓ Confirm all suggestions" when more than one field is amber."""

from __future__ import annotations

from pathlib import Path

import panel as pn
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.metadata_editor import CONFIRM_CSS, FIELD_BOX_CSS, FORM_HEADING_CSS, FORM_HELP_CSS, MetadataEditor


@pytest.fixture()
def catalog(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "f.batdb")
    cat = CatalogManager(db)
    cat.create_experiment(
        experiment_id="EXP-AMBER", name="amber cell", batch="B07", batch_source="filename", cell_id="ZQ6",
        cell_id_source="filename", composition="1M V2S3", composition_source="filename",
    )  # fmt: skip
    cat.create_experiment(
        experiment_id="EXP-ONE", name="one amber", batch="B08", batch_source="user", batch_confirmed=True, cell_id="ZQ7",
        cell_id_source="filename",
    )  # fmt: skip
    yield cat
    db.close()


def _all(editor: MetadataEditor) -> list:
    return list(editor.panel().select())


def _confirm_buttons(editor: MetadataEditor) -> list[pn.widgets.Button]:
    return [o for o in _all(editor) if isinstance(o, pn.widgets.Button) and o.name == "✓ Confirm" and o.visible and not o.disabled]


def _confirm_all(editor: MetadataEditor) -> pn.widgets.Button:
    return next(o for o in _all(editor) if isinstance(o, pn.widgets.Button) and "kabal-confirm-all" in (o.css_classes or []))


def test_group_names_are_headings_and_help_texts_sit_under_their_field(catalog: CatalogManager) -> None:
    ed = MetadataEditor(catalog=catalog)
    ed.set_selection("EXP-AMBER", "experiment")
    panes = [o for o in _all(ed) if isinstance(o, pn.pane.HTML)]
    headings = [p for p in panes if "kabal-section-header" in str(p.object)]
    assert {h.object.split(">")[1].split("<")[0] for h in headings} >= {"Identification", "Cell", "Notes", "Files"}
    assert all(FORM_HEADING_CSS in h.stylesheets for h in headings)
    helps = [p for p in panes if "kabal-field-subtext" in str(p.object)]
    assert helps and all(FORM_HELP_CSS in h.stylesheets and h.margin == (0, 10, 0, 10) for h in helps)
    # every help text is inside the bordered box of its own field (so it never reads as the label of the next one)
    boxes = [o for o in _all(ed) if isinstance(o, pn.Column) and "kabal-field-container" in (o.css_classes or [])]
    assert boxes and all(FIELD_BOX_CSS in b.stylesheets for b in boxes)
    in_boxes = {id(p) for b in boxes for p in b.select(pn.pane.HTML)}
    assert all(id(h) in in_boxes for h in helps if "Project laboratory notebook reference" in str(h.object))


def test_confirm_buttons_are_small_outline_buttons(catalog: CatalogManager) -> None:
    ed = MetadataEditor(catalog=catalog)
    ed.set_selection("EXP-AMBER", "experiment")
    buttons = _confirm_buttons(ed)
    assert len(buttons) >= 2
    for b in buttons:
        assert b.button_type == "default" and b.button_style == "outline" and CONFIRM_CSS in b.stylesheets


def test_confirm_all_appears_with_more_than_one_amber_field_and_confirms_them_all(catalog: CatalogManager) -> None:
    ed = MetadataEditor(catalog=catalog)
    told: list[int] = []
    ed.on_change_callback = lambda: told.append(1)
    ed.set_selection("EXP-AMBER", "experiment")
    n = len(_confirm_buttons(ed))
    btn = _confirm_all(ed)
    assert btn.visible and f"({n})" in btn.name
    btn.clicks += 1
    exp = catalog.get_experiment("EXP-AMBER")
    assert exp["batch_confirmed"] and exp["cell_id_confirmed"] and exp["composition_confirmed"]
    assert exp["batch"] == "B07" and exp["cell_id"] == "ZQ6"  # confirmed as shown, not changed
    assert told == [1]  # the views are told once
    assert not _confirm_buttons(ed) and not _confirm_all(ed).visible


def test_confirm_all_is_hidden_with_a_single_amber_field(catalog: CatalogManager) -> None:
    ed = MetadataEditor(catalog=catalog)
    ed.set_selection("EXP-ONE", "experiment")
    assert len(_confirm_buttons(ed)) == 1  # only the cell ID read from the file name
    assert not _confirm_all(ed).visible
