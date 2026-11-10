"""Phase 8d step F1: the figure template model (core, no Panel / DuckDB / Plotly): units, colours, validation, JSON, built-ins."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from kabal.core import figure_template as ft

# ---------------------------------------------------------------------------------------------------------------- units


def test_point_and_centimetre_conversions_at_96_dpi() -> None:
    assert ft.pt_to_px(72) == pytest.approx(96.0)
    assert ft.pt_to_px(12) == pytest.approx(16.0)  # 12 pt axis labels are 16 px (the app's EXPORT_AXIS_FONT_PX)
    assert ft.cm_to_px(2.54) == pytest.approx(96.0)
    assert ft.cm_to_px(8.5) == pytest.approx(321.26, abs=0.01)


def test_export_pixels_are_exact_integers() -> None:
    assert ft.export_pixels(8.5, 600) == 2008  # the PRD's own example
    assert ft.export_pixels(17.5, 600) == 4134
    assert ft.export_pixels(8.5, 300) == 1004


def test_aspect_and_height() -> None:
    assert ft.aspect_ratio("4:3") == pytest.approx(4 / 3)
    assert ft.aspect_ratio("16:9") == pytest.approx(16 / 9)
    assert ft.aspect_ratio("1:1") == 1.0
    assert ft.aspect_ratio("garbage") == pytest.approx(4 / 3)  # an invalid text never breaks a figure
    assert ft.aspect_ratio("4:0") == pytest.approx(4 / 3)
    assert ft.height_cm(8.5, "4:3") == pytest.approx(6.375)


# -------------------------------------------------------------------------------------------------------------- colours


@pytest.mark.parametrize(
    ("text", "expected"),
    [("#0072b2", "#0072B2"), ("0072B2", "#0072B2"), ("#fa0", "#FFAA00"), ("rgb(0, 114, 178)", "#0072B2"), ("  #000 ", "#000000")],
)
def test_parse_color_accepts_the_usual_forms(text: str, expected: str) -> None:
    assert ft.parse_color(text) == expected


@pytest.mark.parametrize("text", ["", "blue", "#12", "#1234567", "rgb(300, 0, 0)", "#GGGGGG"])
def test_parse_color_rejects_the_rest(text: str) -> None:
    assert ft.parse_color(text) is None


def test_parse_color_list_mixes_separators_and_reports_rejects() -> None:
    good, bad = ft.parse_color_list("#0072B2, D55E00;  rgb(0, 158, 115)\n#E69F00 nonsense #12")
    assert good == ["#0072B2", "#D55E00", "#009E73", "#E69F00"]
    assert bad == ["nonsense", "#12"]


# ---------------------------------------------------------------------------------------------------------------- built-ins


def test_there_are_exactly_five_builtin_presets_and_none_names_a_journal() -> None:
    names = [t.name for t in ft.BUILTIN_TEMPLATES]
    assert names == ["Kabal (screen)", "Single column (8.5 cm)", "Double column (17.5 cm)", "Slide 16:9", "Origin-like"]
    for banned in ("rsc", "acs", "elsevier", "wiley", "nature", "science", "ieee"):
        assert not any(banned in n.lower() for n in names)
    assert all(t.is_builtin and t.id.startswith("builtin:") for t in ft.BUILTIN_TEMPLATES)
    assert len({t.id for t in ft.BUILTIN_TEMPLATES}) == 5


def test_kabal_screen_is_the_app_default_and_has_the_look_of_prd_11_5() -> None:
    t = ft.builtin_by_id(ft.DEFAULT_TEMPLATE_ID)
    assert t is not None and t.name == "Kabal (screen)"
    assert t.palette.categorical == ft.OKABE_ITO
    assert (t.sizes.axis_title, t.sizes.tick, t.sizes.legend) == (12.0, 10.5, 9.75)
    assert t.font.family == "Arial" and t.frame.mode == "box" and t.ticks.direction == "in" and not t.ticks.minor
    assert t.grid.show is False and t.figure.background == "#FFFFFF"
    assert t.export.dpi == 600


def test_print_presets_are_tuned_for_their_width_and_the_slide_is_16_9() -> None:
    single, double, slide = ft.BUILTIN_TEMPLATES[1], ft.BUILTIN_TEMPLATES[2], ft.BUILTIN_TEMPLATES[3]
    assert single.figure.width_cm == 8.5 and double.figure.width_cm == 17.5
    assert single.size_label == "Single column" and double.size_label == "Double column"
    assert slide.figure.aspect == "16:9" and slide.size_label == "Full slide"
    assert slide.sizes.tick > double.sizes.tick > single.sizes.tick  # text grows with the size of the medium
    assert slide.lines.width_pt > double.lines.width_pt > single.lines.width_pt


def test_origin_like_uses_the_origin_colours() -> None:
    origin = ft.builtin_by_id("builtin:origin-like")
    assert origin is not None and origin.palette.categorical == ft.ORIGIN_CLASSIC and origin.lines.width_pt == 1.8


def test_named_sizes_include_a_full_and_a_half_slide() -> None:
    sizes = {label: (w, a) for label, w, a in ft.SIZE_CHOICES}
    assert set(sizes) == {"Single column", "Double column", "Full slide", "Half slide"}
    assert sizes["Half slide"][0] == pytest.approx(sizes["Full slide"][0] / 2, abs=0.01)
    custom = replace(ft.BUILTIN_TEMPLATES[0], figure=replace(ft.BUILTIN_TEMPLATES[0].figure, width_cm=10.0))
    assert custom.size_label == "Custom"


def test_core_module_imports_no_ui_storage_or_plotting_library() -> None:
    src = (Path(ft.__file__)).read_text(encoding="utf-8")
    for banned in ("import panel", "import duckdb", "import plotly", "from kabal.ui", "from kabal.storage"):
        assert banned not in src


# ------------------------------------------------------------------------------------------------------------------ JSON


@pytest.mark.parametrize("tpl", ft.BUILTIN_TEMPLATES, ids=lambda t: t.id)
def test_every_builtin_round_trips_through_json_without_warnings(tpl: ft.FigureTemplate) -> None:
    back, warnings = ft.from_json(tpl.to_json())
    assert warnings == [] and back == tpl


def test_json_is_versioned_and_uses_lists_for_colours() -> None:
    d = json.loads(ft.BUILTIN_TEMPLATES[0].to_json())
    assert d["template_version"] == ft.TEMPLATE_VERSION
    assert d["palette"]["categorical"][0] == "#0072B2" and isinstance(d["palette"]["categorical"], list)
    assert set(d) >= {"id", "name", "palette", "font", "sizes", "lines", "frame", "ticks", "grid", "legend", "figure", "export"}


def test_invalid_values_are_replaced_by_defaults_and_reported() -> None:
    d = ft.BUILTIN_TEMPLATES[0].to_dict()
    d["sizes"]["tick"] = 500  # out of range
    d["lines"]["width_pt"] = "thick"  # not a number
    d["palette"]["categorical"] = ["#0072B2", "not a colour"]
    d["frame"]["mode"] = "round"
    d["export"]["dpi"] = 123
    d["grid"]["show"] = "yes"
    tpl, warnings = ft.from_dict(d)
    assert tpl.sizes.tick == 10.0 and tpl.lines.width_pt == 1.5 and tpl.palette.categorical == ft.OKABE_ITO
    assert tpl.frame.mode == "box" and tpl.export.dpi == 600 and tpl.grid.show is False
    text = "\n".join(warnings)
    for needle in ("sizes.tick", "lines.width_pt", "palette.categorical", "frame.mode", "export.dpi", "grid.show"):
        assert needle in text
    assert len(warnings) == 6  # one per replaced value, nothing else


def test_missing_groups_and_unknown_keys_are_reported_not_silent() -> None:
    d = ft.BUILTIN_TEMPLATES[0].to_dict()
    del d["ticks"]
    d["extra"] = 1
    d["lines"]["glow"] = True
    tpl, warnings = ft.from_dict(d)
    assert tpl.ticks == ft.Ticks()
    text = "\n".join(warnings)
    assert "extra: unknown key" in text and "lines.glow: unknown setting" in text and "ticks.direction: missing" in text


def test_a_template_cannot_claim_to_be_builtin_unless_its_id_is() -> None:
    d = ft.BUILTIN_TEMPLATES[0].to_dict()
    d["id"] = "tpl-1234abcd"
    tpl, _ = ft.from_dict(d)
    assert tpl.origin == ft.ORIGIN_PROJECT and not tpl.is_builtin


def test_sequential_range_must_have_start_below_end() -> None:
    d = ft.BUILTIN_TEMPLATES[0].to_dict()
    d["palette"]["seq_lo"], d["palette"]["seq_hi"] = 0.8, 0.2
    tpl, warnings = ft.from_dict(d)
    assert (tpl.palette.seq_lo, tpl.palette.seq_hi) == (0.0, 0.9) and any("start < end" in w for w in warnings)


def test_not_a_template_and_newer_versions_raise_with_a_clear_message() -> None:
    with pytest.raises(ft.TemplateError, match="JSON object"):
        ft.from_dict([1, 2])
    with pytest.raises(ft.TemplateError, match="not valid JSON"):
        ft.from_json("{nope")
    d = ft.BUILTIN_TEMPLATES[0].to_dict()
    d["template_version"] = ft.TEMPLATE_VERSION + 1
    with pytest.raises(ft.TemplateError, match="newer Kabal"):
        ft.from_dict(d)


def test_pack_round_trip_and_single_template_files() -> None:
    pack = ft.pack_to_json(ft.BUILTIN_TEMPLATES[:3])
    assert json.loads(pack)[ft.PACK_KEY] == ft.PACK_VERSION
    back, warnings = ft.pack_from_json(pack)
    assert warnings == [] and back == list(ft.BUILTIN_TEMPLATES[:3])
    one, warnings = ft.pack_from_json(ft.BUILTIN_TEMPLATES[4].to_json())
    assert warnings == [] and one == [ft.BUILTIN_TEMPLATES[4]]


@pytest.mark.parametrize("text", ['{"hello": 1}', '{"kabal_figure_templates": 1, "templates": []}', "[1]"])
def test_pack_rejects_files_that_are_not_templates(text: str) -> None:
    with pytest.raises(ft.TemplateError):
        ft.pack_from_json(text)


def test_pack_warnings_name_the_template() -> None:
    d = ft.BUILTIN_TEMPLATES[1].to_dict()
    d["sizes"]["tick"] = -1
    _, warnings = ft.pack_from_json(json.dumps({ft.PACK_KEY: 1, "templates": [d]}))
    assert warnings and warnings[0].startswith("template 1 (Single column (8.5 cm)):")


# ------------------------------------------------------------------------------------------------ editing helpers


def test_check_value_normalises_and_refuses() -> None:
    assert ft.check_value("palette", "categorical", ["#0072b2", "d55e00"]) == (("#0072B2", "#D55E00"), None)
    assert ft.check_value("grid", "colour", "#d9d9d9") == ("#D9D9D9", None)
    value, problem = ft.check_value("sizes", "axis_title", 3.0)
    assert problem and "outside" in problem and value is None
    assert ft.check_value("export", "dpi", 300) == (300, None)
    assert ft.check_value("export", "dpi", 72)[1] is not None
    assert ft.check_value("font", "family", "   ")[1] is not None
    assert ft.check_value("nope", "x", 1)[1] is not None


def test_unique_name_adds_a_counter_ignoring_case() -> None:
    assert ft.unique_name("Mine", ["Other"]) == "Mine"
    assert ft.unique_name("Mine", ["mine"]) == "Mine (2)"
    assert ft.unique_name("Mine (2)", ["Mine", "Mine (2)"]) == "Mine (3)"
    assert ft.unique_name("  ", []) == "New template"


def test_font_stack_quotes_families_with_spaces() -> None:
    t = ft.BUILTIN_TEMPLATES[0]
    assert t.font_stack == "Arial, Helvetica, sans-serif"
    seg = replace(t, font=replace(t.font, family="Segoe UI"))
    assert seg.font_stack == '"Segoe UI", Helvetica, sans-serif'


def test_content_hash_ignores_names_and_follows_the_look() -> None:
    a = ft.BUILTIN_TEMPLATES[0]
    renamed = replace(a, id="tpl-x", name="Another name", origin=ft.ORIGIN_PROJECT, based_on="builtin:kabal-screen")
    assert renamed.content_hash() == a.content_hash()
    recoloured = replace(a, palette=replace(a.palette, categorical=("#123456",)))
    assert recoloured.content_hash() != a.content_hash()
