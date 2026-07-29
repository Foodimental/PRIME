# src/html_report.py
"""Final mission report: a self-contained .html (no external dependencies,
no internet connection) with the mission overview and one section per active
module with its own time series.

Mostly TABLES (like the ones already shown in the console), plus trend
charts for the main mission stores (food, self-sufficiency, water, power,
waste, air) - tables give exact values and read better when a module has
many columns; charts are reserved for what genuinely benefits from seeing a
shape/trend at a glance. A COMPACT, collapsible glossary per section (not
one global one) explains short keys like "co2_cap"/"filt_eff" right where
they're used.

This module doesn't know anything about specific modules (co2_capturer,
printer_3d, ...) - it only consumes lists of dicts {tick, **columns()} the
same way reporting.py consumes columns() without knowing the module, so this
file doesn't need to be touched every time a new module is added."""
import base64
import io
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # no display/X server - only renders to PNG in memory
import matplotlib.pyplot as plt

from .reporting import (
    self_sufficiency_stats, success_metrics, CUMULATIVE_COLUMNS, COLUMN_LEGEND, SELF_SUFFICIENCY_WINDOW,
)
from .modules.malfunctions import FAULT_LABELS

# Readable names for module sections - each class's NAME is a snake_case
# identifier (co2_capturer, crew_wellbeing...), not a reader-facing title.
# Only covers the modules that exist today; a new one falls back
# automatically to _pretty_name without breaking anything.
MODULE_TITLES = {
    "co2_capturer": "CO2 Capturer",
    "filter_compressor": "Filter-Compressor",
    "cupriavidus_fermenter": "F1 Fermenter (Cupriavidus necator)",
    "fusarium_fermenter": "F2 Fermenter (Fusarium venenatum)",
    "bioink_processing": "Bioink Processing",
    "bioink_blend": "Bioink Blend",
    "printer_3d": "3D Printer",
    "hygiene_grey_water": "Hygiene / Grey Water",
    "crew_wellbeing": "Crew Wellbeing",
    "power_backup": "Power Backup (Solar)",
    "potable_water_backup": "Potable Water Backup",
}


def _pretty_name(name):
    return MODULE_TITLES.get(name, name.replace("_", " ").title())

# Project brand: purple + gold. Gold (#ffd880) is too light to read as a thin
# line on a light background (the same issue the dataviz skill flags for its
# own "yellow" slot - sub-3:1 contrast), so in charts it's only used as a UI
# accent (backgrounds, hover, chips); for data lines a darker amber from the
# same family is used (#c98500, the same "yellow" step the skill validates
# for dark mode, reused here for light-mode legibility).
BRAND_PRIMARY = "#6b558e"   # purple - main accent (titles, highlighted values)
BRAND_ACCENT = "#ffd880"    # gold - UI accent (backgrounds, hover, chips)
BRAND_ACCENT_LINE = "#c98500"  # dark amber - gold variant fit for data lines

SURFACE = "#fcfcfb"
PAGE = "#f9f9f7"
INK_PRIMARY = "#0b0b0b"
INK_SECONDARY = "#52514e"
INK_MUTED = "#898781"
GRIDLINE = "#e1e0d9"
BASELINE = "#c3c2b7"
STATUS_GOOD = "#0ca30c"

MISSION_NUMERIC_KEYS = ["food", "water", "power", "dry_waste", "dirty_water", "o2_pct", "co2_pct"]
MISSION_GLOSSARY_KEYS = ["food", "food_liof", "food_impr", "food_consumed", "food_earth", "food_prod",
                          "water", "power", "dry_waste", "dirty_water", "o2_pct", "co2_pct"]


def _fig_to_base64(fig):
    buf = io.BytesIO()
    # High dpi (~2x what on-screen size would call for) on purpose: the
    # image is shown at width:100% in CSS, so on HiDPI/Retina screens (2-3
    # physical px per CSS px) an image rendered at 110dpi looks blurry when
    # scaled up - over-rendering and letting the browser downscale is the
    # standard "retina asset" technique, never the other way around.
    fig.savefig(buf, format="png", dpi=220, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def line_chart(x, series, title, ylabel, figsize=(6.4, 3.2), hlines=None):
    """Line chart of one or more series on the same axis (always a single
    axis). `series`: ordered dict {name: [values]}. `hlines`: optional list
    of (value, label, color) for reference lines.

    Default matplotlib style on purpose (white background, standard cycle
    colors, no branding at all) - explicitly requested so the mission
    report's charts look like the previous project's (tests/
    test_integration.py -> graficar_integration, see
    plots/resultados_integration.png there: a dense grid of plain panels,
    not "designed" charts). Deliberately doesn't use the brand palette -
    see BRAND_PRIMARY/BRAND_ACCENT below, used only in the HTML/CSS
    template, not in this chart."""
    fig, ax = plt.subplots(figsize=figsize, facecolor="white")
    ax.grid(True, color="#e6e6e6", linewidth=0.7, zorder=0)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for name, values in series.items():
        ax.plot(x, values, linewidth=1.6, label=name, solid_capstyle="round")
    for value, label, color in (hlines or []):
        ax.axhline(value, color=color, linewidth=1.0, linestyle="--", label=label)
    if len(series) > 1 or hlines:
        ax.legend(loc="best", fontsize=8, frameon=False)
    ax.set_title(title, fontsize=10.5, fontweight="bold", pad=8)
    ax.set_ylabel(ylabel, fontsize=8.5)
    ax.set_xlabel("tick", fontsize=8.5)
    ax.tick_params(labelsize=8, colors="#444444")
    return _fig_to_base64(fig)


def _fmt(value):
    if isinstance(value, bool):
        return "yes" if value else ""
    if isinstance(value, float):
        return f"{value:.2f}"
    return "" if value is None else str(value)


def dict_table(headers, rows_of_dicts, keys=None, header_titles=None):
    """Generic HTML table from a list of dicts - headers are the column
    labels, keys (if given) the order/subset of keys to read from each dict
    (defaults to the first dict's keys). header_titles (optional, same
    order as headers): native browser tooltip text per column - for short
    keys like "co2_cap" that are better understood with the glossary at
    hand (see _legend_html) without having to widen the table with long
    names. Wrapped in a div with its own horizontal scroll because some
    modules have many columns."""
    if not rows_of_dicts:
        return "<p><em>No data.</em></p>"
    keys = keys or list(rows_of_dicts[0].keys())
    header_titles = header_titles or [None] * len(headers)
    thead = "".join(
        f'<th title="{t}">{h}</th>' if t else f"<th>{h}</th>"
        for h, t in zip(headers, header_titles)
    )
    body_rows = []
    for row in rows_of_dicts:
        cells = "".join(f"<td>{_fmt(row.get(k))}</td>" for k in keys)
        body_rows.append(f"<tr>{cells}</tr>")
    return (f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead>'
            f'<tbody>{"".join(body_rows)}</tbody></table></div>')


def _metric_table(headers, rows_of_tuples):
    """Simpler table from already-formatted tuples (metric, val1, val2,
    ...) - for blocks like "Mission summary" where each row is a distinct
    metric, not a time series."""
    thead = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows_of_tuples)
    return f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead><tbody>{body}</tbody></table></div>'


def _mission_summary_tables(rows):
    """Recreates the text block that used to be printed to the console
    (print_mission_summary) as HTML tables - min/max/final, food origin,
    remaining reserve, self-sufficiency."""
    summary_rows = []
    for key in MISSION_NUMERIC_KEYS:
        values = [r[key] for r in rows]
        summary_rows.append((key, f"{min(values):.1f}", f"{max(values):.1f}", f"{values[-1]:.1f}"))
    summary_rows.append(("Simulated ticks", "", "", str(len(rows))))
    summary_rows.append(("Final crew", "", "", rows[-1]["crew"]))
    summary_html = _metric_table(["Metric", "Min", "Max", "Final"], summary_rows)

    last = rows[-1]
    totals = {key: last[key] for key in CUMULATIVE_COLUMNS}
    combined = sum(totals.values())
    source_rows = [(key, f"{totals[key]:.1f}", f"{totals[key] / combined * 100 if combined else 0:.1f}%")
                    for key in CUMULATIVE_COLUMNS]
    source_html = _metric_table(["Source", "Total", "%"], source_rows)

    reserve_html = _metric_table(["Reserve", "Remaining"], [
        ("Earth", f"{last['food_earth']:.1f}"),
        ("Produced", f"{last['food_prod']:.1f}"),
    ])

    stats = self_sufficiency_stats(rows)
    if stats["ticks_to_self_sufficiency"] == 0:
        crossover = "already reached"
    elif stats["ticks_to_self_sufficiency"] is None:
        crossover = "not reached at current pace"
    else:
        crossover = f"tick {last['tick'] + stats['ticks_to_self_sufficiency']:.0f}"
    buffer_txt = "n/a" if stats["buffer_ticks"] is None else f"{stats['buffer_ticks'] / 24:.0f} days"
    selfsuf_html = _metric_table(["Self-sufficiency", "Value"], [
        ("Produced rate (full mission mean)", f"{stats['produced_rate_total']:.2f} /tick"),
        ("Consumed rate (full mission mean)", f"{stats['consumed_rate_total']:.2f} /tick"),
        (f"Produced rate (last {min(len(rows) - 1, SELF_SUFFICIENCY_WINDOW)} ticks)",
         f"{stats['produced_rate']:.2f} /tick"),
        (f"Consumed rate (last {min(len(rows) - 1, SELF_SUFFICIENCY_WINDOW)} ticks)",
         f"{stats['consumed_rate']:.2f} /tick"),
        ("Accumulated ratio (full mission)", f"{stats['ratio_total']:.1f}%"),
        (f"Recent ratio (last {min(len(rows) - 1, SELF_SUFFICIENCY_WINDOW)} ticks)",
         f"{stats['ratio_window']:.1f}%"),
        ("Self-sufficiency crossover", crossover),
        ("Emergency reserve", buffer_txt),
    ])

    return summary_html, source_html, reserve_html, selfsuf_html


def _success_metrics_table(module_series, mission_rows):
    """Table of the full ISRU chain's 3 'success' metrics (see
    reporting.success_metrics) - None (--baseline, those modules never tick)
    is shown as 'n/a' instead of a misleading 0. Appends a warning note when
    co2_efficiency_diverging is True - see that key's docstring in
    reporting.success_metrics for why the ratio alone can be misleading."""
    metrics = success_metrics(module_series, mission_rows)
    rows = []
    for label, key, unit in [
        ("CO2 -> food conversion efficiency", "co2_conversion_efficiency", "kg bioink / mol CO2"),
        ("Energy autonomy (Martian CO2 / energy)", "martian_energy", "mol CO2 / Wh"),
        ("CO2 cycle closure ratio (F1 <-> F2)", "co2_cycle", "%"),
    ]:
        value = metrics[key]
        if value is None:
            value_txt = "n/a"
        elif unit == "%":
            value_txt = f"{value * 100:.1f}%"
        else:
            value_txt = f"{value:.4f}"
        rows.append((label, value_txt, "" if value is None else unit))
    table_html = _metric_table(["Success criterion", "Value", "Unit"], rows)
    if metrics["co2_efficiency_diverging"]:
        table_html += (
            '<p class="note-warn">&#9888; CO2-&gt;food efficiency is rising recently while '
            "bioink output is falling - a suppressed CO2 source is shrinking the ratio's "
            "denominator, not real gains. Read it alongside absolute food totals, not "
            "instead of them.</p>"
        )
    return table_html


def _fault_schedule_table(fault_schedule):
    """Table of every fault actually applied during the mission - manual
    CLI flags (--dust-storm, --co2-fault, ...) and/or --random-faults, see
    simulation.py's `applied_faults`. Agnostic to which of the two
    triggered a given entry: both use the same {type, tick, duration,
    intensity, store/target} shape. Empty string (no section rendered) if
    nothing was applied this run."""
    if not fault_schedule:
        return ""
    rows = []
    for entry in sorted(fault_schedule, key=lambda e: e["tick"]):
        intensity = entry.get("intensity")
        duration = entry.get("duration")
        rows.append({
            "fault": FAULT_LABELS.get(entry["type"], entry["type"]),
            "tick": entry["tick"],
            "duration": duration if duration is not None else "-",
            "intensity": intensity.replace("_MALF", "") if intensity else "-",
            "target": entry.get("store") or entry.get("target") or "-",
        })
    return dict_table(["Fault", "Tick", "Duration", "Intensity", "Target"], rows,
                       keys=["fault", "tick", "duration", "intensity", "target"])


def _mission_charts(rows, module_series=None):
    """Mission trends: food, self-sufficiency, and the main life-support
    stores (water, power, waste, air) - the rest of the detail (min/max/
    final, origin, reserve...) goes in tables, see _mission_summary_tables.

    Potable water and Power add a second line with the corresponding backup
    store's level (see power_backup.py/potable_water_backup.py) when that
    module is present in module_series - read from there (not from rows,
    which doesn't carry backup_lvl) and at that module's own sampling tick
    (--print-every, more spaced out than rows) so both lines share a single
    consistent x axis; the module's own main_lvl replaces rows' water/power
    for the same reason. Without that module (e.g. tests that pass
    module_series={}), it falls back to the previous single-line-over-rows
    behavior."""
    ticks = [r["tick"] for r in rows]
    charts = []
    module_series = module_series or {}

    charts.append(("Available food", line_chart(
        ticks, {
            "food": [r["food"] for r in rows],
            "food_earth": [r["food_earth"] for r in rows],
            "food_prod": [r["food_prod"] for r in rows],
        }, "Available Food (total / Earth reserve / produced)", "kg (Food_Store)")))

    ratios = [100 * r["food_impr"] / r["food_consumed"] if r["food_consumed"] else 0.0 for r in rows]
    charts.append(("Self-sufficiency", line_chart(
        ticks, {"self_sufficiency": ratios}, "Accumulated Self-Sufficiency Ratio", "%",
        hlines=[(100.0, "100% (self-sufficient)", STATUS_GOOD)])))

    water_backup = module_series.get("potable_water_backup")
    if water_backup:
        wticks = [r["tick"] for r in water_backup]
        charts.append(("Potable water", line_chart(
            wticks, {
                "water": [r["main_lvl"] for r in water_backup],
                "backup": [r["backup_lvl"] for r in water_backup],
            }, "Potable Water (main / backup)", "L (Potable_Water_Store)")))
    else:
        charts.append(("Potable water", line_chart(
            ticks, {"water": [r["water"] for r in rows]}, "Potable Water", "L (Potable_Water_Store)")))

    power_backup = module_series.get("power_backup")
    if power_backup:
        pticks = [r["tick"] for r in power_backup]
        charts.append(("Power", line_chart(
            pticks, {
                "power": [r["main_lvl"] for r in power_backup],
                "backup": [r["backup_lvl"] for r in power_backup],
            }, "Available Power (main / backup)", "W (General_Power_Store)")))
    else:
        charts.append(("Power", line_chart(
            ticks, {"power": [r["power"] for r in rows]}, "Available Power", "W (General_Power_Store)")))

    charts.append(("Waste", line_chart(
        ticks, {"dry_waste": [r["dry_waste"] for r in rows], "dirty_water": [r["dirty_water"] for r in rows]},
        "Accumulated Cabin Waste", "kg / L")))

    charts.append(("Cabin air", line_chart(
        ticks, {"o2_pct": [r["o2_pct"] for r in rows], "co2_pct": [r["co2_pct"] for r in rows]},
        "Cabin O2 / CO2", "%")))

    crew_total = rows[0]["crew_total"]
    charts.append(("Crew alive", line_chart(
        ticks, {"crew_alive": [r["crew_alive"] for r in rows]}, "Crew Alive", "people",
        hlines=[(crew_total, f"{crew_total} (initial crew)", STATUS_GOOD)])))

    return charts


def _glossary_html(keys, open_by_default=False):
    """COMPACT, collapsible glossary (native <details>, no JS) of only the
    keys relevant to the section it's inserted into - reuses COLUMN_LEGEND
    from reporting.py, the same glossary already shown in the console
    (print_legend). One small glossary per section instead of one giant one
    up front: easier to check without losing your place in the section
    you're reading."""
    keys = [k for k in dict.fromkeys(keys) if k not in ("tick", "crew")]
    if not keys:
        return ""
    items = "".join(
        f"<li><code>{key}</code> &mdash; {COLUMN_LEGEND.get(key, '(no description)')}</li>"
        for key in keys
    )
    open_attr = " open" if open_by_default else ""
    return f'<details class="glossary"{open_attr}><summary>Glossary</summary><ul>{items}</ul></details>'


def _mapping_glossary_html(title, mapping):
    """Generic key->description glossary, same visual style as
    _glossary_html but for an arbitrary dict instead of columns() +
    COLUMN_LEGEND - used by extra_legends (see render_report), e.g.
    printer_3d's short-name -> full-name decoder. This file still doesn't
    know anything specific about printer_3d: it just renders whatever dict
    it's handed, whoever generated it."""
    if not mapping:
        return ""
    items = "".join(f"<li><code>{key}</code> &mdash; {value}</li>" for key, value in sorted(mapping.items()))
    return f'<details class="glossary"><summary>{title}</summary><ul>{items}</ul></details>'


def module_table(name, series):
    """HTML table with a module's full time series (tick + columns()
    sampled every --print-every ticks) - same information as
    print_module_row in the console, but all rows together instead of just
    the last one."""
    if not series:
        return "", []
    keys = [k for k in series[0].keys() if k != "tick"]
    headers = ["tick"] + keys
    header_titles = [None] + [COLUMN_LEGEND.get(k) for k in keys]
    table_html = dict_table(headers, series, keys=["tick"] + keys, header_titles=header_titles)

    bool_stats = []
    for key in keys:
        sample = series[0][key]
        if isinstance(sample, bool):
            pct_active = 100 * sum(1 for row in series if row[key]) / len(series)
            bool_stats.append(f"{key}: active in {pct_active:.1f}% of sampled rows")
    return table_html, bool_stats


# Vivid (saturated, distinguishable) palette for the condensed per-module
# charts - deliberately different from line_chart's default cycle (more
# muted): here several series share a single axis, so they need to stand
# apart at a glance.
_VIVID_COLORS = ["#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4",
                  "#42d4f4", "#f032e6", "#9a6324", "#000075", "#a9a9a9",
                  "#469990", "#800000", "#808000"]

def _condensed_module_chart(ticks, chart_series, title, figsize=(5.6, 3.2)):
    """All of a module's series on the same axis, vivid colors + legend.
    Switches to a symmetric-log scale (symlog, not plain log: handles zeros
    without breaking - almost every cumulative column starts at 0) when the
    different series' peaks differ a lot (>50x) - without this, one series
    in kg and another in 0-1 on the same linear axis flattens the smaller
    one against the bottom."""
    fig, ax = plt.subplots(figsize=figsize, facecolor="white")
    ax.grid(True, color="#e6e6e6", linewidth=0.6, zorder=0)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)

    for i, (key, values) in enumerate(chart_series.items()):
        color = _VIVID_COLORS[i % len(_VIVID_COLORS)]
        ax.plot(ticks, values, color=color, linewidth=1.5, label=key, solid_capstyle="round")

    peaks = [max((abs(v) for v in values), default=0) for values in chart_series.values()]
    significant_peaks = [p for p in peaks if p > 0]
    if len(significant_peaks) >= 2 and max(significant_peaks) / min(significant_peaks) > 50:
        ax.set_yscale("symlog", linthresh=max(1e-3, min(significant_peaks) / 2))

    # Legend ALWAYS outside the plot area (below, in several columns) -
    # loc="best" was tried first, but with several series + a symlog scale
    # it often couldn't find a free spot and ended up covering data.
    n_cols = min(len(chart_series), 4)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), fontsize=7,
              frameon=False, ncol=n_cols)
    ax.set_title(title, fontsize=9, fontweight="bold", pad=6)
    ax.set_xlabel("tick", fontsize=7.5)
    ax.tick_params(labelsize=7, colors="#444444")
    return _fig_to_base64(fig)


def _module_charts(series):
    """Condenses ALL of a module's NUMERIC columns into ONE single chart
    (not one per column, nor split into two - see _condensed_module_chart
    for how series with very different scales stay legible on the same
    axis) - agnostic to the specific module (same spirit as module_table):
    doesn't need to know what each column means. Skips bools (already
    summarized as % in bool_stats, see module_table) and non-numeric values
    (e.g. "dish" in Printer3D)."""
    if not series:
        return []
    ticks = [row["tick"] for row in series]
    keys = [k for k in series[0].keys() if k != "tick"]
    numeric_keys = [k for k in keys
                     if isinstance(series[0][k], (int, float)) and not isinstance(series[0][k], bool)]
    if not numeric_keys:
        return []

    chart_series = {key: [row[key] for row in series] for key in numeric_keys}
    img = _condensed_module_chart(ticks, chart_series, "Parameter evolution")
    return [("parameters", img)]


def render_report(meta, rows, module_series, extra_legends=None, fault_schedule=None):
    """Assembles the complete HTML. meta: dict with ticks/days/baseline/etc
    for the header. rows: full mission series (one dict per tick).
    module_series: {module_name: [ {tick, **columns()}, ... ]}. extra_legends:
    {module_name: {key: description}} optional - an extra glossary per
    module in addition to columns()'s (e.g. printer_3d passes its short
    dish-name decoder) - this file doesn't know what any of it means, it
    just renders it if it's given. fault_schedule: optional list of the
    faults simulation.py actually applied this run (see
    _fault_schedule_table) - omitted from the report entirely if empty."""
    extra_legends = extra_legends or {}
    last = rows[-1] if rows else {}
    fault_schedule_html = _fault_schedule_table(fault_schedule)
    fault_schedule_block = (f'<div><h3>Faults Applied</h3>{fault_schedule_html}</div>'
                             if fault_schedule_html else "")

    if rows:
        summary_html, source_html, reserve_html, selfsuf_html = _mission_summary_tables(rows)
        success_html = _success_metrics_table(module_series, rows)
        mission_charts = _mission_charts(rows, module_series)
    else:
        summary_html = source_html = reserve_html = selfsuf_html = success_html = "<p><em>No data.</em></p>"
        mission_charts = []

    charts_html = "".join(
        f'<figure class="chart"><img src="data:image/png;base64,{img}" alt="{title}"></figure>'
        for title, img in mission_charts
    )

    mission_glossary_html = _glossary_html(MISSION_GLOSSARY_KEYS) if rows else ""

    module_html = []
    for name, series in module_series.items():
        if not series:
            continue
        table_html, bool_stats = module_table(name, series)
        stats_html = "".join(f"<li>{line}</li>" for line in bool_stats)
        stats_block = f'<ul class="stats">{stats_html}</ul>' if stats_html else ""
        module_glossary_html = _glossary_html(series[0].keys())
        extra_glossary_html = _mapping_glossary_html("Full names", extra_legends.get(name))
        module_charts_html = "".join(
            f'<figure class="chart chart-small"><img src="data:image/png;base64,{img}" alt="{key}"></figure>'
            for key, img in _module_charts(series)
        )
        module_html.append(f'''
          <section class="module">
            <h3>{_pretty_name(name)}</h3>
            {module_glossary_html}
            {extra_glossary_html}
            {stats_block}
            <div class="chart-grid">{module_charts_html}</div>
            {table_html}
          </section>''')

    html = f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Mission Report - Mars to Table</title>
<style>
  body {{
    background: {PAGE}; color: {INK_PRIMARY};
    font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
    margin: 0; padding: 2rem;
  }}
  h1 {{
    font-size: 1.6rem; margin-bottom: 0.25rem; color: {BRAND_PRIMARY};
    display: inline-block; padding-bottom: 0.15rem; border-bottom: 4px solid {BRAND_ACCENT};
  }}
  h2 {{ font-size: 1.15rem; margin-top: 2.5rem; color: {BRAND_PRIMARY}; border-bottom: 2px solid {BRAND_PRIMARY}; padding-bottom: 0.4rem; }}
  h3 {{ font-size: 1rem; color: {BRAND_PRIMARY}; margin-bottom: 0.3rem; }}
  .subtitle {{ color: {INK_SECONDARY}; margin-top: 0.6rem; }}
  .summary {{
    background: {SURFACE}; border: 1px solid {GRIDLINE}; border-top: 4px solid {BRAND_ACCENT}; border-radius: 8px;
    padding: 1rem 1.5rem; margin: 1.5rem 0; display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 0.75rem;
  }}
  .summary .stat {{ display: flex; flex-direction: column; }}
  .summary .stat .label {{ font-size: 0.75rem; color: {INK_MUTED}; }}
  .summary .stat .value {{ font-size: 1.3rem; font-weight: 700; color: {BRAND_PRIMARY}; }}
  .tables-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 1rem; align-items: start; }}
  .chart-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 0.5rem; margin: 1rem 0; }}
  figure.chart-small {{ max-width: 460px; }}
  figure.chart {{ margin: 0; background: {SURFACE}; border: 1px solid {GRIDLINE}; border-radius: 8px; padding: 0.5rem; }}
  figure.chart img {{ width: 100%; height: auto; display: block; }}
  section.module {{ margin-top: 1.5rem; padding-top: 0.5rem; border-top: 1px solid {GRIDLINE}; }}
  ul.stats {{ color: {INK_SECONDARY}; font-size: 0.9rem; }}
  details.glossary {{ margin: 0.4rem 0 0.8rem; font-size: 0.82rem; color: {INK_SECONDARY}; }}
  details.glossary summary {{
    cursor: pointer; display: inline-block; color: {BRAND_PRIMARY}; font-weight: 600;
    background: {BRAND_ACCENT}; border-radius: 999px; padding: 0.15rem 0.75rem;
  }}
  details.glossary ul {{ margin: 0.5rem 0 0; padding-left: 1.1rem; }}
  details.glossary code {{ color: {BRAND_PRIMARY}; }}
  .table-wrap {{ overflow-x: auto; background: {SURFACE}; border: 1px solid {GRIDLINE}; border-radius: 8px; }}
  .note-warn {{
    background: rgba(255, 216, 128, 0.35); border-left: 4px solid {BRAND_ACCENT}; border-radius: 4px;
    padding: 0.5rem 0.9rem; font-size: 0.85rem; color: {INK_SECONDARY}; margin: 0.5rem 0 1rem;
  }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.85rem; white-space: nowrap; }}
  th, td {{ text-align: right; padding: 0.35rem 0.7rem; border-bottom: 1px solid {GRIDLINE}; }}
  th:first-child, td:first-child {{ text-align: left; }}
  th {{ color: {BRAND_PRIMARY}; font-weight: 700; background: rgba(255, 216, 128, 0.35); position: sticky; top: 0; }}
  tbody tr:hover {{ background: rgba(255, 216, 128, 0.18); }}
  footer {{ color: {INK_MUTED}; font-size: 0.8rem; margin-top: 3rem; }}
</style>
</head>
<body>
  <h1>Mars to Table &mdash; Mission Report</h1>
  <p class="subtitle">{meta.get("ticks", "?")} simulated ticks ({meta.get("dias", "?")} Earth days)
     {" &mdash; BASELINE MODE (no ISRU chain)" if meta.get("baseline") else ""}</p>

  <div class="summary">
    <div class="stat"><span class="label">Crew</span><span class="value">{last.get("crew", "-")}</span></div>
    <div class="stat"><span class="label">Food (final level)</span><span class="value">{last.get("food", 0):.1f} kg</span></div>
    <div class="stat"><span class="label">Earth reserve remaining</span><span class="value">{last.get("food_earth", 0):.1f} kg</span></div>
    <div class="stat"><span class="label">Produced reserve remaining</span><span class="value">{last.get("food_prod", 0):.1f} kg</span></div>
    <div class="stat"><span class="label">Cabin O2</span><span class="value">{last.get("o2_pct", 0):.2f}%</span></div>
    <div class="stat"><span class="label">Cabin CO2</span><span class="value">{last.get("co2_pct", 0):.2f}%</span></div>
  </div>

  <h2>Mission Overview</h2>
  {mission_glossary_html}
  <div class="chart-grid">{charts_html}</div>
  <div class="tables-grid">
    <div><h3>Summary (Min / Max / Final)</h3>{summary_html}</div>
    <div><h3>Food Origin</h3>{source_html}</div>
    <div><h3>Remaining Reserve by Origin</h3>{reserve_html}</div>
    <div><h3>Self-Sufficiency</h3>{selfsuf_html}</div>
    <div><h3>Success Criteria (ISRU chain)</h3>{success_html}</div>
    {fault_schedule_block}
  </div>

  <h2>Modules</h2>
  {"".join(module_html)}

  <footer>Generated by simulation.py &mdash; no internet connection.</footer>
</body>
</html>'''
    return html


def write_report(path, meta, rows, module_series, extra_legends=None, fault_schedule=None):
    html = render_report(meta, rows, module_series, extra_legends=extra_legends,
                          fault_schedule=fault_schedule)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path
