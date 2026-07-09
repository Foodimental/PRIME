from src.reporting import (
    format_repr, column_widths, print_header, print_row,
    mission_row, print_mission_summary, print_module_header, print_module_row,
)


class _FakeModule:
    NAME = "fake"

    def __init__(self, value):
        self.value = value

    def columns(self):
        return {"value": self.value, "active": self.value > 0}


def _crew_state(alive=15, total=15, ticks_gone=10):
    crew = [{"currentActivity": {"name": "mission"}} for _ in range(alive)]
    crew += [{"currentActivity": {"name": "dead"}} for _ in range(total - alive)]
    return {
        "modules": {
            "Crew_Quarters_Environment": {"properties": {"totalMoles": 100.0, "o2Moles": 21.0, "co2Moles": 0.04}},
            "Crew_Quarters_Group": {
                "properties": {"crewPeople": crew},
                "consumers": [
                    {"type": "Food", "rates": {"actualFlowRates": [75.0], "desiredFlowRates": [75.0]}},
                    {"type": "PotableWater", "rates": {"actualFlowRates": [45.0], "desiredFlowRates": [45.0]}},
                ],
            },
            "Food_Store": {"properties": {"currentLevel": 10000.0}},
            "Biomass_Store": {"properties": {"currentLevel": 100000.0}},
            "Dirty_Water_Store": {"properties": {"currentLevel": 0.0}},
            "Grey_Water_Store": {"properties": {"currentLevel": 50000.0}},
            "General_Power_Store": {"properties": {"currentLevel": 94000.0}},
            "Dry_Waste_Store": {"properties": {"currentLevel": 0.0}},
            "CO2_Store": {"properties": {"currentLevel": 20000.0}},
            "O2_Store": {"properties": {"currentLevel": 30000.0}},
            "Potable_Water_Store": {"properties": {"currentLevel": 40000.0}},
            "O22GasConcentrationSensor": {"properties": {"value": 0.21}},
            "Co2GasConcentrationSensor": {"properties": {"value": 0.0004}},
            "BiomassPS": {"producers": [{"type": "Biomass", "rates": {"actualFlowRates": [4000.0]}}],
                          "properties": {"shelves": [{"timeTillCanopyClosure": 100.0}]}},
            "CrewProductivitySensor": {"properties": {"value": 1.0}},
            "globals": {},
        },
        "globals": {"simulationEnded": False, "ticksGoneBy": ticks_gone},
    }


# --- format_repr ---

def test_format_repr_formats_floats_with_two_decimals():
    assert format_repr(object(), {"x": 1.0}) == "object(x=1.00)"


def test_format_repr_leaves_non_floats_as_is():
    assert format_repr(object(), {"active": True, "count": 3}) == "object(active=True, count=3)"


# --- flat table printing helpers (used for the mission view) ---

def test_column_widths_at_least_as_wide_as_the_name():
    widths = column_widths(["tick", "a_very_long_column_name"])
    assert widths["tick"] == 8
    assert widths["a_very_long_column_name"] == len("a_very_long_column_name")


def test_print_header_returns_widths_used(capsys):
    widths = print_header(["tick", "value"])
    out = capsys.readouterr().out
    assert "tick" in out and "value" in out
    assert widths == column_widths(["tick", "value"])


def test_print_row_formats_bool_and_float(capsys):
    widths = column_widths(["ok", "amount"])
    print_row({"ok": True, "amount": 12.3456}, widths)
    out = capsys.readouterr().out
    assert "yes" in out
    assert "12.35" in out


def test_print_row_blank_for_false(capsys):
    widths = column_widths(["ok"])
    print_row({"ok": False}, widths)
    out = capsys.readouterr().out
    assert "yes" not in out


# --- mission_row / print_mission_summary ---

def test_mission_row_reports_crew_alive_fraction():
    row = mission_row(1, _crew_state(alive=13, total=15))
    assert row["tick"] == 1
    assert row["crew"] == "13/15"


def test_mission_row_pulls_the_expected_metrics():
    row = mission_row(5, _crew_state())
    assert row["food"] == 10000.0
    assert row["water"] == 40000.0
    assert row["power"] == 94000.0
    assert row["o2_pct"] == 21.0
    assert row["co2_pct"] == 0.04


def test_mission_summary_reports_min_max_final(capsys):
    rows = [mission_row(t, _crew_state(ticks_gone=t)) for t in (1, 2, 3)]
    rows[1]["food"] = 5.0  # force a dip so min != final
    print_mission_summary(rows)
    out = capsys.readouterr().out
    assert "Mission summary" in out
    assert "ticks simulated" in out
    assert "3" in out  # ticks simulated
    assert "15/15" in out  # crew alive at end


# --- grouped module table (print_module_header / print_module_row) ---

def test_module_header_groups_columns_with_double_pipe(capsys):
    print_module_header([("fake", _FakeModule(1.0))])
    out = capsys.readouterr().out
    assert "||" in out
    assert "value" in out and "active" in out
    assert "fake.value" not in out  # short keys, no module-name prefix in the header


def test_module_row_reads_columns_fresh(capsys):
    module = _FakeModule(1.0)
    widths = print_module_header([("fake", module)])
    module.value = 9.0  # changes after the header was printed
    print_module_row(1, [("fake", module)], widths)
    out = capsys.readouterr().out
    assert "9.00" in out


def test_module_row_combines_multiple_modules_without_collision(capsys):
    a, b = _FakeModule(1.0), _FakeModule(-1.0)
    widths = print_module_header([("a", a), ("b", b)])
    print_module_row(1, [("a", a), ("b", b)], widths)
    out = capsys.readouterr().out
    assert out.count("||") >= 2  # tick || a's columns || b's columns
    assert "1.00" in out and "-1.00" in out
