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
            "food_consumed": t * 0.66,
            "food_earth": 10000.0,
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


# --- line_chart (only used for the 2 mission trend charts) ---

def test_line_chart_returns_decodable_png_base64():
    img = line_chart([1, 2, 3], {"series": [1.0, 2.0, 3.0]}, "title", "unit")
    raw = base64.b64decode(img)
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"  # valid PNG magic bytes


def test_line_chart_supports_multiple_series_and_hlines():
    img = line_chart([1, 2, 3], {"a": [1, 2, 3], "b": [3, 2, 1]}, "title", "unit",
                      hlines=[(2.0, "reference", "#000000")])
    assert base64.b64decode(img)[:8] == b"\x89PNG\r\n\x1a\n"


# --- dict_table ---

def test_dict_table_renders_rows_and_headers():
    html = dict_table(["tick", "valor"], [{"tick": 1, "valor": 2.5}, {"tick": 2, "valor": 3.0}])
    assert "<th>tick</th>" in html and "<th>valor</th>" in html
    assert "2.50" in html and "3.00" in html


def test_dict_table_empty_rows_shows_placeholder():
    html = dict_table(["tick"], [])
    assert "No data" in html


# --- module_table: table + boolean-column summary ---

def test_module_table_includes_all_numeric_and_bool_columns():
    series = [{"tick": t, "co2_cap": float(t), "emerg": (t % 2 == 0)} for t in range(1, 5)]
    table_html, bool_stats = module_table("co2_capturer", series)
    assert "co2_cap" in table_html
    assert "emerg" in table_html  # bool also appears as a column in the table
    assert len(bool_stats) == 1
    assert "50.0%" in bool_stats[0]


def test_module_table_empty_series_returns_empty():
    table_html, bool_stats = module_table("co2_capturer", [])
    assert table_html == "" and bool_stats == []


def test_module_table_handles_text_columns():
    series = [{"tick": t, "dish": name} for t, name in enumerate(["pure", "pure", "nuggets"], start=1)]
    table_html, bool_stats = module_table("printer_3d", series)
    assert "pure" in table_html and "nuggets" in table_html
    assert bool_stats == []


# --- render_report / write_report ---

def test_render_report_includes_mission_and_module_sections():
    module_series = {
        "co2_capturer": [{"tick": t, "co2_cap": float(t), "emerg": False} for t in range(1, 6)],
    }
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), module_series)
    assert html.startswith("<!doctype html>")
    assert "Mission Overview" in html
    assert "CO2 Capturer" in html  # pretty name, not the raw NAME "co2_capturer"
    assert "Summary (Min / Max / Final)" in html
    assert "Self-Sufficiency" in html
    assert "data:image/png;base64," in html


def test_render_report_charts_the_main_stores_not_just_food():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), {})
    # 7 trend charts: food, self-sufficiency, water, power, waste,
    # air, crew alive
    assert html.count("data:image/png;base64,") == 7


def test_render_report_charts_crew_survival():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), {})
    assert "Crew alive" in html


def test_render_report_uses_brand_colors():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), {})
    assert "#6b558e" in html  # brand purple
    assert "#ffd880" in html  # brand gold


def test_render_report_mission_summary_table_has_min_max_final():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": False}, _rows(5), {})
    assert "<th>Min</th>" in html and "<th>Max</th>" in html and "<th>Final</th>" in html


def test_render_report_marks_baseline_mode():
    html = render_report({"ticks": 5, "dias": "0.2", "baseline": True}, _rows(5), {})
    assert "BASELINE" in html


def test_render_report_handles_empty_rows_without_crashing():
    html = render_report({"ticks": 0, "dias": "0.0", "baseline": False}, [], {})
    assert html.startswith("<!doctype html>")
    assert "No data" in html


def test_render_report_skips_modules_with_no_series():
    module_series = {"empty": []}
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series)
    assert '<h3>empty</h3>' not in html


def test_render_report_includes_a_small_glossary_per_module_section():
    # A COMPACT, collapsible glossary per section (not one giant global one) -
    # see _glossary_html in src/html_report.py.
    module_series = {"co2_capturer": [{"tick": t, "co2_cap": float(t)} for t in range(1, 4)]}
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series)
    assert html.count('<details class="glossary">') >= 2  # at least mission + co2_capturer
    assert "<code>co2_cap</code>" in html
    assert "total CO2 captured" in html  # real COLUMN_LEGEND description, not just the key


def test_module_table_header_has_tooltip_from_column_legend():
    series = [{"tick": t, "co2_cap": float(t)} for t in range(1, 4)]
    table_html, _ = module_table("co2_capturer", series)
    assert 'title="total CO2 captured' in table_html


# --- extra_legends (per-module short-name -> full-name decoder) ---

def test_render_report_includes_extra_legend_when_given():
    module_series = {"printer_3d": [{"tick": t, "dish": "CheBur x1"} for t in range(1, 4)]}
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series,
                          extra_legends={"printer_3d": {"CheBur": "Cheese burger"}})
    assert "Full names" in html
    assert "<code>CheBur</code>" in html
    assert "Cheese burger" in html


def test_render_report_omits_extra_legend_when_not_given():
    module_series = {"printer_3d": [{"tick": t, "dish": "CheBur x1"} for t in range(1, 4)]}
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series)
    assert "Full names" not in html


def test_render_report_extra_legend_does_not_leak_into_other_modules():
    module_series = {
        "printer_3d": [{"tick": t, "dish": "CheBur x1"} for t in range(1, 4)],
        "co2_capturer": [{"tick": t, "co2_cap": float(t)} for t in range(1, 4)],
    }
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), module_series,
                          extra_legends={"printer_3d": {"CheBur": "Cheese burger"}})
    assert html.count("Full names") == 1


def test_render_report_uses_pretty_module_name_for_unknown_module():
    # A module with no entry in MODULE_TITLES falls back to the automatic
    # conversion (snake_case -> Title Case), it doesn't break or show the
    # raw name.
    module_series = {"new_module_x": [{"tick": 1, "value": 1.0}]}
    html = render_report({"ticks": 1, "dias": "0.0", "baseline": False}, _rows(1), module_series)
    assert "<h3>New Module X</h3>" in html


# --- fault_schedule (faults actually applied this run, see simulation.py) ---

def test_render_report_omits_faults_applied_section_when_not_given():
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), {})
    assert "Faults Applied" not in html


def test_render_report_omits_faults_applied_section_when_empty_list():
    html = render_report({"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), {}, fault_schedule=[])
    assert "Faults Applied" not in html


def test_render_report_includes_faults_applied_table():
    fault_schedule = [
        {"type": "dust_storm", "tick": 30, "duration": 10},
        {"type": "store_leak", "tick": 145, "duration": 62, "intensity": "SEVERE_MALF", "store": "CO2_Store"},
        {"type": "nozzle_jam", "tick": 210, "duration": None},
    ]
    html = render_report({"ticks": 300, "dias": "12.5", "baseline": False}, _rows(300), {},
                          fault_schedule=fault_schedule)
    assert "Faults Applied" in html
    assert "Dust storm (compressor)" in html  # FAULT_LABELS friendly name, not the raw type
    assert "Store leak" in html
    assert "CO2_Store" in html
    assert "SEVERE" in html  # _MALF suffix stripped for display
    assert "Nozzle jam" in html


def test_render_report_faults_applied_table_is_sorted_by_tick():
    fault_schedule = [
        {"type": "nozzle_jam", "tick": 210, "duration": None},
        {"type": "dust_storm", "tick": 30, "duration": 10},
    ]
    html = render_report({"ticks": 300, "dias": "12.5", "baseline": False}, _rows(300), {},
                          fault_schedule=fault_schedule)
    assert html.index("Dust storm") < html.index("Nozzle jam")


def test_write_report_passes_fault_schedule_through(tmp_path):
    path = tmp_path / "report.html"
    fault_schedule = [{"type": "dust_storm", "tick": 30, "duration": 10}]
    write_report(str(path), {"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), {},
                 fault_schedule=fault_schedule)
    content = path.read_text(encoding="utf-8")
    assert "Faults Applied" in content


def test_write_report_writes_file_to_disk(tmp_path):
    path = tmp_path / "report.html"
    write_report(str(path), {"ticks": 3, "dias": "0.1", "baseline": False}, _rows(3), {})
    assert path.exists()
    content = path.read_text(encoding="utf-8")
    assert content.startswith("<!doctype html>")
