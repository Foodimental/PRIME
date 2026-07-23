import base64

import pytest

from src.html_report import dict_table, line_chart, module_table, render_report, write_report


def _rows(n=10):
    return [
        {
            "tick": t,
            "food": 10000.0 + t * 5,
            "food_liof": t * 0.4,
            "food_impr": t * 0.5,
            "food_consumido": t * 0.66,
            "food_tierra": 10000.0,
            "food_prod": t * 0.5 - t * 0.1,
            "water": 40000.0,
            "power": 90000.0,
            "dry_waste": 0.0,
            "dirty_water": 0.0,
            "o2_pct": 21.0,
            "co2_pct": 0.1,
            "crew": "15/15",
            "crew_alive": 15,
            "crew_total": 15,
        }
        for t in range(1, n + 1)
    ]


# --- line_chart (solo se usa para las 2 graficas de tendencia de mision) ---

def test_line_chart_returns_decodable_png_base64():
    img = line_chart([1, 2, 3], {"serie": [1.0, 2.0, 3.0]}, "titulo", "unidad")
    raw = base64.b64decode(img)
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"  # magic bytes de un PNG valido


def test_line_chart_supports_multiple_series_and_hlines():
    img = line_chart([1, 2, 3], {"a": [1, 2, 3], "b": [3, 2, 1]}, "titulo", "unidad",
                      hlines=[(2.0, "referencia", "#000000")])
    assert base64.b64decode(img)[:8] == b"\x89PNG\r\n\x1a\n"


# --- dict_table ---

def test_dict_table_renders_rows_and_headers():
    html = dict_table(["tick", "valor"], [{"tick": 1, "valor": 2.5}, {"tick": 2, "valor": 3.0}])
    assert "<th>tick</th>" in html and "<th>valor</th>" in html
    assert "2.50" in html and "3.00" in html


def test_dict_table_empty_rows_shows_placeholder():
    html = dict_table(["tick"], [])
    assert "Sin datos" in html


# --- module_table: tabla + resumen de columnas booleanas ---

def test_module_table_includes_all_numeric_and_bool_columns():
    series = [{"tick": t, "co2_cap": float(t), "emerg": (t % 2 == 0)} for t in range(1, 5)]
    table_html, bool_stats = module_table("co2_capturer", series)
    assert "co2_cap" in table_html
    assert "emerg" in table_html  # bool tambien aparece como columna en la tabla
    assert len(bool_stats) == 1
    assert "50.0%" in bool_stats[0]


def test_module_table_empty_series_returns_empty():
    table_html, bool_stats = module_table("co2_capturer", [])
    assert table_html == "" and bool_stats == []


def test_module_table_handles_text_columns():
    series = [{"tick": t, "plato": name} for t, name in enumerate(["pure", "pure", "nuggets"], start=1)]
    table_html, bool_stats = module_table("impresora_3d", series)
    assert "pure" in table_html and "nuggets" in table_html
    assert bool_stats == []


# --- render_report / write_report ---

def test_render_report_includes_mission_and_module_sections():
    module_series = {
        "co2_capturer": [{"tick": t, "co2_cap": float(t), "emerg": False} for t in range(1, 6)],
    }
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), module_series)
    assert html.startswith("<!doctype html>")
    assert "Vision de Mision" in html
    assert "Captador de CO2" in html  # nombre bonito, no el NAME crudo "co2_capturer"
    assert "Resumen (Min / Max / Final)" in html
    assert "Autosuficiencia" in html
    assert "data:image/png;base64," in html


def test_render_report_charts_the_main_stores_not_just_food():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), {})
    # 7 graficas de tendencia: comida, autosuficiencia, agua, potencia, residuos,
    # aire, tripulacion viva
    assert html.count("data:image/png;base64,") == 7


def test_render_report_charts_crew_survival():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), {})
    assert "Tripulacion viva" in html


def test_render_report_uses_brand_colors():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), {})
    assert "#6b558e" in html  # morado de marca
    assert "#ffd880" in html  # dorado de marca


def test_render_report_mission_summary_table_has_min_max_final():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), {})
    assert "<th>Min</th>" in html and "<th>Max</th>" in html and "<th>Final</th>" in html


def test_render_report_marks_baseline_mode():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": True}, _rows(5), {})
    assert "BASELINE" in html


def test_render_report_handles_empty_rows_without_crashing():
    html = render_report({"ticks": 0, "dias": "0.0", "baseline": False}, [], {})
    assert html.startswith("<!doctype html>")
    assert "Sin datos" in html


def test_render_report_skips_modules_with_no_series():
    module_series = {"vacio": []}
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series)
    assert '<h3>vacio</h3>' not in html


def test_render_report_includes_a_small_glossary_per_module_section():
    # Un glosario COMPACTO y plegable por seccion (no uno global gigante) -
    # ver _glossary_html en src/html_report.py.
    module_series = {"co2_capturer": [{"tick": t, "co2_cap": float(t)} for t in range(1, 4)]}
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series)
    assert "Glosario de Columnas" not in html  # ya no hay un glosario global
    assert html.count('<details class="glossary">') >= 2  # al menos mision + co2_capturer
    assert "<code>co2_cap</code>" in html
    assert "CO2 total capturado" in html  # descripcion real de COLUMN_LEGEND, no solo la clave


def test_module_table_header_has_tooltip_from_column_legend():
    series = [{"tick": t, "co2_cap": float(t)} for t in range(1, 4)]
    table_html, _ = module_table("co2_capturer", series)
    assert 'title="CO2 total capturado' in table_html


# --- extra_legends (decodificador nombre-corto -> nombre-completo por modulo) ---

def test_render_report_includes_extra_legend_when_given():
    module_series = {"impresora_3d": [{"tick": t, "plato": "CheBur x1"} for t in range(1, 4)]}
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series,
                          extra_legends={"impresora_3d": {"CheBur": "Cheese burger"}})
    assert "Nombres completos" in html
    assert "<code>CheBur</code>" in html
    assert "Cheese burger" in html


def test_render_report_omits_extra_legend_when_not_given():
    module_series = {"impresora_3d": [{"tick": t, "plato": "CheBur x1"} for t in range(1, 4)]}
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series)
    assert "Nombres completos" not in html


def test_render_report_extra_legend_does_not_leak_into_other_modules():
    module_series = {
        "impresora_3d": [{"tick": t, "plato": "CheBur x1"} for t in range(1, 4)],
        "co2_capturer": [{"tick": t, "co2_cap": float(t)} for t in range(1, 4)],
    }
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series,
                          extra_legends={"impresora_3d": {"CheBur": "Cheese burger"}})
    assert html.count("Nombres completos") == 1


def test_render_report_uses_pretty_module_name_for_unknown_module():
    # Un modulo sin entrada en MODULE_TITLES cae al fallback automatico
    # (snake_case -> Title Case), no se rompe ni muestra el nombre crudo.
    module_series = {"modulo_nuevo_x": [{"tick": 1, "valor": 1.0}]}
    html = render_report({"ticks": 1, "dias": "0.0", "baseline": False}, _rows(1), module_series)
    assert "<h3>Modulo Nuevo X</h3>" in html


def test_write_report_writes_file_to_disk(tmp_path):
    path = tmp_path / "reporte.html"
    write_report(str(path), {"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), {})
    assert path.exists()
    content = path.read_text(encoding="utf-8")
    assert content.startswith("<!doctype html>")
