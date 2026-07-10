# src/reporting.py
"""Tabular console reporting for simulation.py: a mission-wide overview
(the stores the mission survival depends on, plus crew status) and a
per-module view that combines any subset of the active modules' own
columns() into one table, grouped by module with '||' separators (mirrors
mars-to-table's tests/test_integration.py column style) instead of long
module-name-prefixed headers.

Every control module exposes columns() -> an ordered dict of {short_key:
value} describing what it wants shown in a table; this file only knows how
to align and print whatever columns it's handed, it doesn't know about any
specific module.
"""
from .biosim_client import read_metrics, read_actual_flow

MISSION_COLUMNS = ["tick", "food", "food_trad", "food_impr", "water", "power", "o2_pct", "co2_pct", "crew"]

# Metricas de food_trad/food_impr son flujo real ESTE tick (no nivel de
# store), asi que print_mission_summary las suma en vez de hacerles
# min/max/final - son la contribucion total de cada via a Food_Store.
CUMULATIVE_COLUMNS = ["food_trad", "food_impr"]


def format_repr(obj, columns):
    """Formats {class_name}(k=v, k2=v2, ...) from a columns() dict - the
    shared __repr__ body for every control module."""
    body = ", ".join(
        f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}"
        for k, v in columns.items()
    )
    return f"{type(obj).__name__}({body})"


def _format_value(value):
    if isinstance(value, bool):
        return "yes" if value else ""
    if isinstance(value, float):
        return f"{value:.2f}"
    return "" if value is None else str(value)


def column_widths(columns):
    return {c: max(len(c), 8) for c in columns}


def print_header(columns, widths=None):
    widths = widths or column_widths(columns)
    print("  ".join(f"{c:>{widths[c]}}" for c in columns))
    return widths


def print_row(row, widths):
    print("  ".join(f"{_format_value(row[c]):>{widths[c]}}" for c in widths))


def mission_row(tick, state):
    """One row of mission-critical numbers: the stores crew survival
    directly depends on (food, water, power, cabin air) plus how many crew
    are still alive. Reuses biosim_client.read_metrics rather than
    re-deriving the same values a second way. food_trad/food_impr break
    down Food_Store's actual inflow THIS tick by source - the traditional
    BiomassPS/FoodProcessor path vs. the new biotinta/Impresora3D_Injector
    path - so the two can be compared directly instead of only seeing their
    combined effect on the food store level."""
    metrics = read_metrics(state)
    crew = state["modules"]["Crew_Quarters_Group"]["properties"]["crewPeople"]
    alive = sum(1 for p in crew if p["currentActivity"]["name"] != "dead")
    return {
        "tick": tick,
        "food": metrics["food"],
        "food_trad": read_actual_flow(state, "FoodProcessor", "producers", "Food"),
        "food_impr": read_actual_flow(state, "Impresora3D_Injector", "producers", "Food"),
        "water": metrics["potable"],
        "power": metrics["power"],
        "o2_pct": metrics["o2_cab_pct"],
        "co2_pct": metrics["co2_cab_pct"],
        "crew": f"{alive}/{len(crew)}",
    }


def print_mission_summary(rows):
    """Final recap: min/max/final for the fluctuating mission metrics (food,
    water, power, cabin air don't just accumulate like a module's totals, so
    the last row alone doesn't show whether they dipped dangerously low at
    some point) plus crew survival."""
    numeric_keys = ["food", "water", "power", "o2_pct", "co2_pct"]
    widths = {"metric": 16, "min": 12, "max": 12, "final": 12}

    print()
    print("Mission summary")
    print(f"  {'metric':<{widths['metric']}}{'min':>{widths['min']}}{'max':>{widths['max']}}{'final':>{widths['final']}}")
    for key in numeric_keys:
        values = [r[key] for r in rows]
        print(f"  {key:<{widths['metric']}}{min(values):>{widths['min']}.1f}"
              f"{max(values):>{widths['max']}.1f}{values[-1]:>{widths['final']}.1f}")
    print(f"  {'ticks simulated':<{widths['metric']}}{len(rows):>{widths['min']}}")
    print(f"  {'crew alive at end':<{widths['metric']}}{rows[-1]['crew']:>{widths['min']}}")

    print()
    print(f"  {'food source':<{widths['metric']}}{'total':>{widths['min']}}")
    totals = {key: sum(r[key] for r in rows) for key in CUMULATIVE_COLUMNS}
    combined = sum(totals.values())
    for key in CUMULATIVE_COLUMNS:
        pct = totals[key] / combined * 100 if combined else 0.0
        print(f"  {key:<{widths['metric']}}{totals[key]:>{widths['min']}.1f}   ({pct:.1f}%)")


def print_module_header(named_modules, tick_label="tick"):
    """Prints a header for one or more modules' columns() combined into one
    table, grouped module-by-module with '||' separators (instead of long
    "module_name.column" labels) - e.g.:
        tick ||  co2_cap  filt_eff  emerg ||  co2_comp  co2_lost  ...
    Returns {module_name: {column_key: width}} for print_module_row."""
    widths = {}
    sections = []
    for name, module in named_modules:
        section_widths = column_widths(module.columns().keys())
        widths[name] = section_widths
        sections.append("  ".join(f"{key:>{w}}" for key, w in section_widths.items()))
    print(f"{tick_label:>6} || " + " || ".join(sections))
    return widths


def print_module_row(tick, named_modules, widths):
    """Prints one row for print_module_header's table, reading each
    module's columns() fresh (call after record_result() has updated it)."""
    sections = []
    for name, module in named_modules:
        section_widths = widths[name]
        sections.append(
            "  ".join(f"{_format_value(v):>{section_widths[k]}}" for k, v in module.columns().items())
        )
    print(f"{tick:>6} || " + " || ".join(sections))
