# src/reporting.py
"""Tabular console reporting for simulation.py: a mission-wide overview
(the stores the mission survival depends on, plus crew status) and a
per-module view that can combine any subset of the active modules' own
columns() into a single aligned table.

Every control module exposes columns() -> an ordered dict of {name: value}
describing what it wants shown in a table; this file only knows how to
align and print whatever columns it's handed, it doesn't know about any
specific module.
"""
from .biosim_client import read_metrics

MISSION_COLUMNS = ["tick", "food", "potable_water", "power", "o2_cabin_pct", "co2_cabin_pct", "crew_alive"]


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
    re-deriving the same values a second way."""
    metrics = read_metrics(state)
    crew = state["modules"]["Crew_Quarters_Group"]["properties"]["crewPeople"]
    alive = sum(1 for p in crew if p["currentActivity"]["name"] != "dead")
    return {
        "tick": tick,
        "food": metrics["food"],
        "potable_water": metrics["potable"],
        "power": metrics["power"],
        "o2_cabin_pct": metrics["o2_cab_pct"],
        "co2_cabin_pct": metrics["co2_cab_pct"],
        "crew_alive": f"{alive}/{len(crew)}",
    }


def print_mission_summary(rows):
    """Final recap: min/max/final for the fluctuating mission metrics (food,
    water, power, cabin air don't just accumulate like a module's totals, so
    the last row alone doesn't show whether they dipped dangerously low at
    some point) plus crew survival."""
    numeric_keys = ["food", "potable_water", "power", "o2_cabin_pct", "co2_cabin_pct"]
    widths = {"metric": 16, "min": 12, "max": 12, "final": 12}

    print()
    print("Mission summary")
    print(f"  {'metric':<{widths['metric']}}{'min':>{widths['min']}}{'max':>{widths['max']}}{'final':>{widths['final']}}")
    for key in numeric_keys:
        values = [r[key] for r in rows]
        print(f"  {key:<{widths['metric']}}{min(values):>{widths['min']}.1f}"
              f"{max(values):>{widths['max']}.1f}{values[-1]:>{widths['final']}.1f}")
    print(f"  {'ticks simulated':<{widths['metric']}}{len(rows):>{widths['min']}}")
    print(f"  {'crew alive at end':<{widths['metric']}}{rows[-1]['crew_alive']:>{widths['min']}}")


def build_module_row(tick, named_modules):
    """Combines columns() from one or more (name, module) pairs into a
    single row, prefixing each column with its module's name so two modules
    that happen to both report e.g. "temperature" don't collide."""
    row = {"tick": tick}
    for name, module in named_modules:
        for key, value in module.columns().items():
            row[f"{name}.{key}"] = value
    return row
