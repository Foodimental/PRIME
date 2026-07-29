import pytest

from src.reporting import (
    format_repr, column_widths, print_header, print_row,
    mission_row, print_mission_summary, print_module_header, print_module_row,
    split_reserve, self_sufficiency_stats, format_recent_pace, success_metrics,
    _format_value, MAX_TEXT_WIDTH,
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
            "Dirty_Water_Store": {"properties": {"currentLevel": 0.0}},
            "Grey_Water_Store": {"properties": {"currentLevel": 50000.0}},
            "General_Power_Store": {"properties": {"currentLevel": 94000.0}},
            "Dry_Waste_Store": {"properties": {"currentLevel": 0.0}},
            "CO2_Store": {"properties": {"currentLevel": 20000.0}},
            "O2_Store": {"properties": {"currentLevel": 30000.0}},
            "Potable_Water_Store": {"properties": {"currentLevel": 40000.0}},
            "O22GasConcentrationSensor": {"properties": {"value": 0.21}},
            "Co2GasConcentrationSensor": {"properties": {"value": 0.0004}},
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


# --- truncation of long text in the console (see printer_3d's dish column) ---

def test_format_value_leaves_short_text_untouched():
    assert _format_value("steak x3") == "steak x3"


def test_format_value_truncates_long_comma_list_keeping_whole_items():
    items = [f"dish_{i} x1" for i in range(30)]
    text = ", ".join(items)
    assert len(text) > MAX_TEXT_WIDTH
    formatted = _format_value(text)
    assert len(formatted) < len(text)
    assert "more" in formatted
    # each shown item must be whole, never cut in half
    shown_part = formatted.rsplit(", +", 1)[0]
    for item in shown_part.split(", "):
        assert item in items


def test_format_value_truncation_never_exceeds_a_reasonable_margin():
    text = ", ".join(f"dish_{i} x1" for i in range(50))
    formatted = _format_value(text)
    # generous margin over MAX_TEXT_WIDTH for the "+N more" suffix
    assert len(formatted) <= MAX_TEXT_WIDTH + 20


def test_print_header_groups_columns_with_double_pipe(capsys):
    groups = [("a", ["x", "y"]), ("b", ["z"])]
    widths = print_header(["tick", "x", "y", "z"], groups=groups)
    out = capsys.readouterr().out
    assert "||" in out
    assert out.count("||") == 2  # tick || a's columns || b's columns
    assert widths == column_widths(["tick", "x", "y", "z"])


def test_print_row_groups_matches_header_layout(capsys):
    groups = [("a", ["x", "y"]), ("b", ["z"])]
    widths = print_header(["tick", "x", "y", "z"], groups=groups)
    capsys.readouterr()  # discard the header line, only checking the row below
    print_row({"tick": 5, "x": 1.0, "y": 2.0, "z": 3.0}, widths, groups=groups)
    out = capsys.readouterr().out
    assert out.count("||") == 2
    assert "1.00" in out and "2.00" in out and "3.00" in out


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
    # print_mission_summary expects food_earth/food_prod already computed -
    # in the real driver (simulation.py) split_reserve() fills them in every
    # tick before saving the row; here it's simulated by hand for the test.
    for row in rows:
        row["food_earth"], row["food_prod"] = split_reserve(10000.0, 0.0, 0.0, row["food"])
    print_mission_summary(rows)
    out = capsys.readouterr().out
    assert "Mission summary" in out
    assert "ticks simulated" in out
    assert "3" in out  # ticks simulated
    assert "15/15" in out  # crew alive at end


# --- split_reserve ---

def test_split_reserve_keeps_earth_intact_when_produced_covers_consumption():
    # 10000 initial + 0 freeze-dried, 500 produced, food_now barely 100 below
    # the theoretical max (10500) - consumption is entirely covered by
    # what's produced.
    earth, produced = split_reserve(10000.0, 0.0, 500.0, 10400.0)
    assert earth == 10000.0
    assert produced == pytest.approx(400.0)


def test_split_reserve_touches_earth_when_produced_falls_short():
    # 10000 initial + 0 freeze-dried, 500 produced, but food_now dropped to
    # 9800 - consumption (10500-9800=700) exceeds what was produced (500),
    # so the Earth reserve is touched for the difference (200).
    earth, produced = split_reserve(10000.0, 0.0, 500.0, 9800.0)
    assert earth == pytest.approx(9800.0)
    assert produced == 0.0


def test_split_reserve_with_no_production_matches_food_now_exactly():
    # With nothing produced, the whole remaining reserve is, by definition,
    # exactly what's in Food_Store right now.
    earth, produced = split_reserve(10000.0, 0.0, 0.0, 7000.0)
    assert earth == pytest.approx(7000.0)
    assert produced == 0.0


def test_split_reserve_includes_freeze_dried_in_earth():
    earth, produced = split_reserve(10000.0, 300.0, 0.0, 10300.0)
    assert earth == pytest.approx(10300.0)
    assert produced == 0.0


def test_split_reserve_invariant_sums_to_food_now():
    for initial, liof, prod, food_now in [
        (10000.0, 0.0, 500.0, 10400.0),
        (10000.0, 0.0, 500.0, 9800.0),
        (10000.0, 250.0, 700.0, 10600.0),
        (5000.0, 0.0, 0.0, 3000.0),
    ]:
        earth, produced = split_reserve(initial, liof, prod, food_now)
        assert earth + produced == pytest.approx(food_now)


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


# --- self_sufficiency_stats ---

def _rows(n, food_impr_fn, food_consumed_fn, food_earth=1000.0):
    """Synthetic rows with food_impr/food_consumed ALREADY accumulated (as
    simulation.py leaves them, see CUMULATIVE_COLUMNS) - self_sufficiency_stats
    doesn't accumulate them, it only reads what each row already carries."""
    return [
        {"tick": t, "food_impr": food_impr_fn(t), "food_consumed": food_consumed_fn(t), "food_earth": food_earth}
        for t in range(1, n + 1)
    ]


def test_self_sufficiency_stats_recent_window_can_differ_from_cumulative_ratio():
    # Printer stopped for the first 5 ticks, then starts at 6/tick;
    # consumption constant at 5/tick for the whole mission - the recent
    # window (just the 2nd half) shows a better ratio than the accumulated
    # one (which carries the first 5 ticks producing nothing).
    rows = _rows(10, lambda t: 0.0 if t <= 5 else (t - 5) * 6.0, lambda t: t * 5.0)
    stats = self_sufficiency_stats(rows, window=5)
    assert stats["produced_rate"] == pytest.approx(6.0)
    assert stats["consumed_rate"] == pytest.approx(5.0)
    assert stats["ratio_window"] == pytest.approx(120.0)  # 30/25 within the window
    assert stats["ratio_total"] == pytest.approx(60.0)    # 30/50 accumulated (carries the first 5 ticks at 0)
    assert stats["ratio_window"] > stats["ratio_total"]


def test_self_sufficiency_stats_projects_crossover_tick_when_recent_surplus_positive():
    rows = _rows(10, lambda t: 0.0 if t <= 5 else (t - 5) * 6.0, lambda t: t * 5.0)
    stats = self_sufficiency_stats(rows, window=5)
    # accumulated deficit = 50 - 30 = 20; recent surplus = 6 - 5 = 1/tick
    assert stats["ticks_to_self_sufficiency"] == pytest.approx(20.0)


def test_self_sufficiency_stats_returns_none_crossover_when_recent_rate_never_catches_up():
    # Same printer startup, but recent consumption (7/tick) exceeds the
    # recent production pace (6/tick) - it's never reached this way.
    rows = _rows(10, lambda t: 0.0 if t <= 5 else (t - 5) * 6.0, lambda t: t * 7.0)
    stats = self_sufficiency_stats(rows, window=5)
    assert stats["ticks_to_self_sufficiency"] is None


def test_self_sufficiency_stats_returns_zero_crossover_when_already_self_sufficient():
    rows = _rows(10, lambda t: t * 10.0, lambda t: t * 5.0)
    stats = self_sufficiency_stats(rows, window=5)
    assert stats["ticks_to_self_sufficiency"] == 0


def test_self_sufficiency_stats_buffer_ticks_uses_recent_consumption_rate():
    rows = _rows(10, lambda t: t * 10.0, lambda t: t * 5.0, food_earth=1000.0)
    stats = self_sufficiency_stats(rows, window=5)
    assert stats["buffer_ticks"] == pytest.approx(1000.0 / 5.0)


def test_self_sufficiency_stats_buffer_ticks_none_when_recent_consumption_is_zero():
    rows = _rows(10, lambda t: t * 1.0, lambda t: 50.0)  # consumption doesn't grow within the window
    stats = self_sufficiency_stats(rows, window=5)
    assert stats["buffer_ticks"] is None


def test_self_sufficiency_stats_handles_window_larger_than_available_rows():
    rows = _rows(3, lambda t: t * 1.0, lambda t: t * 2.0)
    stats = self_sufficiency_stats(rows, window=1000)  # more than simulated ticks
    assert stats["ratio_total"] == pytest.approx(stats["ratio_window"])


def test_format_recent_pace_includes_rates_and_window():
    stats = {"produced_rate": 1.23, "consumed_rate": 4.56, "ratio_window": 78.9}
    line = format_recent_pace(stats, window_ticks=500)
    assert "1.23" in line
    assert "4.56" in line
    assert "78.9" in line
    assert "500" in line


# --- success_metrics ---

def _module_series(**last_row_overrides):
    """Only the last row matters (success_metrics always reads series[-1]) -
    any earlier row confirms it isn't read by accident."""
    defaults = {"filter_compressor": {"co2_comp": 0.0}, "bioink_blend": {"bioink": 0.0},
                "cupriavidus_fermenter": {"co2_mars": 0.0, "power_tot": 0.0},
                "fusarium_fermenter": {"co2_ret": 0.0, "power_tot": 0.0}}
    series = {name: [{"tick": 1, **row}] for name, row in defaults.items()}
    for name, overrides in last_row_overrides.items():
        series[name].append({"tick": 2, **defaults[name], **overrides})
    return series


def _mission_rows(co2_vccr=0.0, co2_incinerador=0.0):
    return [{"tick": 1, "co2_vccr": co2_vccr, "co2_incinerador": co2_incinerador}]


def test_success_metrics_computes_the_three_ratios():
    # co2_conversion_efficiency sums the 4 sources feeding CO2_Store
    # (ISRU compressor + life-support VCCR + F2 respiration + incinerator),
    # not just the ISRU path - see success_metrics' docstring for why.
    series = _module_series(
        filter_compressor={"co2_comp": 100.0},
        bioink_blend={"bioink": 40.0},
        cupriavidus_fermenter={"co2_mars": 50.0, "power_tot": 25.0},
        fusarium_fermenter={"co2_ret": 10.0, "power_tot": 5.0},
    )
    rows = _mission_rows(co2_vccr=200.0, co2_incinerador=5.0)
    metrics = success_metrics(series, rows)
    co2_total_in = 100.0 + 200.0 + 10.0 + 5.0
    assert metrics["co2_conversion_efficiency"] == pytest.approx(40.0 / co2_total_in)
    assert metrics["martian_energy"] == pytest.approx(50.0 / (25.0 + 5.0))
    assert metrics["co2_cycle"] == pytest.approx(10.0 / 50.0)


def test_success_metrics_returns_none_on_baseline_zero_denominators():
    # --baseline: the ISRU chain never ticks, all totals stay at their
    # initial value (0) - the three ratios must be None, not 0 / a
    # ZeroDivisionError. co2_vccr isn't actually 0 in baseline in practice
    # (the VCCR is still native), but this tests the 0/0 edge case.
    series = _module_series()
    metrics = success_metrics(series, _mission_rows())
    assert metrics == {
        "co2_conversion_efficiency": None,
        "co2_conversion_efficiency_window": None,
        "co2_efficiency_diverging": False,
        "martian_energy": None,
        "co2_cycle": None,
    }


def test_success_metrics_handles_missing_module_series():
    # e.g. --modules with a subset that doesn't include these modules.
    metrics = success_metrics({}, [])
    assert metrics == {
        "co2_conversion_efficiency": None,
        "co2_conversion_efficiency_window": None,
        "co2_efficiency_diverging": False,
        "martian_energy": None,
        "co2_cycle": None,
    }


def test_success_metrics_co2_conversion_efficiency_uses_all_four_co2_sources():
    # Real case that motivated the change: suppressing ONLY the ISRU path
    # (co2_capturer/filter_compressor) for longer must not inflate the
    # ratio if the VCCR (or another source) still covers most of the real
    # CO2 - before, with co2_comp as the ONLY denominator, this would spike
    # the ratio without production actually changing.
    series = _module_series(
        filter_compressor={"co2_comp": 1.0},  # ISRU path almost zeroed out by a long fault
        bioink_blend={"bioink": 40.0},   # production UNCHANGED (the VCCR already covered everything)
    )
    rows = _mission_rows(co2_vccr=5000.0)  # the VCCR dominates the total, as in practice
    metrics = success_metrics(series, rows)
    assert metrics["co2_conversion_efficiency"] == pytest.approx(40.0 / 5001.0)
    assert metrics["co2_conversion_efficiency"] < 0.01  # doesn't spike just from the compressor fault
