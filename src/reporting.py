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

MISSION_COLUMNS = ["tick", "food", "food_liof", "food_impr", "food_consumed", "food_earth", "food_prod",
                    "water", "power", "dry_waste", "dirty_water", "o2_pct", "co2_pct", "crew"]

# Groups MISSION_COLUMNS (without "tick", which stands apart as the row
# label - see print_header/print_row) into blocks with '||' separators, the
# same style print_module_header already uses for the per-module view - a
# 13-column table in one flat strip is hard to scan; grouped by theme
# (food / resources / air / crew) it reads at a glance.
MISSION_COLUMN_GROUPS = [
    ("food", ["food", "food_liof", "food_impr", "food_consumed", "food_earth", "food_prod"]),
    ("resources", ["water", "power", "dry_waste", "dirty_water"]),
    ("air", ["o2_pct", "co2_pct"]),
    ("crew", ["crew"]),
]

# Window (in ticks) for self_sufficiency_stats()'s "recent" rates - the
# ratio accumulated since mission start hides whether the gap between
# production and consumption is closing or widening RIGHT NOW; 1000 ticks
# (~41.6 days) is long enough to average out the dish-printing cycle without
# being so long it dilutes a real recent trend.
SELF_SUFFICIENCY_WINDOW = 1000

# food_liof/food_impr are shown as ACCUMULATED since mission start (not the
# instantaneous flow for that tick) - with a large --print-every, seeing
# "0.50" or "0.00" in a lone row every 500 ticks says almost nothing; the
# accumulated total shows each path's real contribution up to that point.
# simulation.py is the one keeping the running total (adding up the
# instantaneous flow mission_row() returns tick by tick) and overwrites
# these two keys before saving the row into `rows` - that's why
# print_mission_summary reads the TOTAL from the last row instead of
# summing all rows (they already arrive accumulated).
CUMULATIVE_COLUMNS = ["food_liof", "food_impr"]

# Flat column glossary (same spirit as the COLUMN LEGEND from the previous
# project, mars-to-table/tests/test_integration.py, but generic: it doesn't
# depend on which combination of modules is active each run, so
# print_legend() only prints what actually appears in that run's table.
# Keys shared by name across several modules (temp, emerg, viab...) share a
# generic description - context comes from print_module_header's '||'
# grouping.
COLUMN_LEGEND = {
    "tick": "simulation tick (1 = 1 mission hour)",
    "food": "current Food_Store level",
    "food_liof": "freeze-dried food -> Food_Store, accumulated since start",
    "food_impr": "printed food (Printer3D) -> Food_Store, accumulated since start",
    "food_consumed": "actual crew consumption, accumulated since start",
    "food_earth": "remaining Earth reserve (initial+freeze-dried, see split_reserve)",
    "food_prod": "remaining Produced reserve (printer, see split_reserve)",
    "water": "current Potable_Water_Store level",
    "power": "current General_Power_Store level",
    "dry_waste": "current Dry_Waste_Store level (solid waste)",
    "dirty_water": "current Dirty_Water_Store level (grey/dirty water)",
    "o2_pct": "cabin O2 (%)",
    "co2_pct": "cabin CO2 (%)",
    "crew": "crew alive/total",
    "co2_cap": "total CO2 captured (martian_CO2_capturer)",
    "filt_eff": "filter efficiency (0-1)",
    "emerg": "emergency mode active",
    "co2_comp": "total CO2 compressed into CO2_Store",
    "co2_lost": "CO2 lost in the filter-compressor",
    "impur": "filtered impurities",
    "cmp_eff": "compressor efficiency (0-1)",
    "temp": "module temperature (C)",
    "press": "outlet pressure",
    "storm": "dust storm active",
    "fault": "CO2-capturer VCCR fault active",
    "culture": "bioreactor culture biomass",
    "viab": "culture viability (0-1)",
    "viab_bk": "backup culture viability (0-1)",
    "batches": "harvested batches",
    "biomass": "total biomass produced",
    "phb": "total PHB produced (Cupriavidus)",
    "acetate": "total acetate produced (Cupriavidus)",
    "protein": "estimated protein (Fusarium, 45% of biomass)",
    "co2_ret": "CO2 returned to CO2_Store (Fusarium respiration)",
    "acetate_in": "acetate from Cupriavidus consumed by Fusarium (secondary carbon source)",
    "phb_in": "PHB from Cupriavidus consumed by Fusarium (tertiary carbon source)",
    "power_tot": "total power consumed by this stage (injector + climate control, F1 also includes the H2 tap)",
    "co2_mars": "martian CO2 consumed by F1 (direct CO2Consumer + H2/CRS tap)",
    "h2_lvl": "current H2_Store level (F1's hard scale constraint)",
    "visc": "bioink viscosity (0-1, optimum 0.70)",
    "paused": "centrifuging paused (insufficient Biomasa_F2)",
    "insitu_out": "in-situ bioink produced (centrifuging)",
    "water_rec": "grey water recovered during centrifuging",
    "insitu": "real in-situ fraction of the blend (target 0.60)",
    "earth": "real Earth fraction of the blend (target 0.40)",
    "quality": "bioink quality (viscosity + nutritional ratio)",
    "bioink": "total final bioink produced",
    "dish": "dishes produced since the last report, and how many of each ((none) if none completed)",
    "fidel": "geometric fidelity of the dish in progress (0-1)",
    "nozzle": "nozzle efficiency (0-1)",
    "prod": "dishes produced (accepted) since the last report",
    "reject": "dishes rejected (fidelity < minimum) since the last report",
    "prod_tot": "dishes produced (accepted), accumulated since mission start",
    "reject_tot": "dishes rejected (fidelity < minimum), accumulated since mission start",
    "fidel_med": "mission-average fidelity",
    "cal": "total calories produced",
    "divers": "distinct dishes served successfully",
    "accept": "crew acceptability (diversity + fidelity)",
    "contin": "contingency mode active (crew eats raw bioink)",
    "jam": "nozzle jam active (with or without a duration, see trigger_nozzle_jam)",
    "grey_prod": "grey water produced by hygiene",
    "potable_used": "potable water consumed by hygiene",
    "grey_lvl": "current Grey_Water_Store level",
    "potable_lvl": "current Potable_Water_Store level",
    "main_lvl": "current main-store level (General_Power_Store or Potable_Water_Store)",
    "backup_lvl": "current backup-store level (Backup_Power_Store or Backup_Potable_Water_Store)",
    "active": "backup (power or water) active this tick",
    "transferred": "total transferred from backup to the main store (power or water)",
    "regen": "total regenerated in Backup_Potable_Water_Store from Grey_Water_Store",
    "selfsuf": "accumulated self-sufficiency ratio (produced/consumed, %)",
    "risk": "derived risk index 0-100% (CrewWellbeing, see that module - own model, not simulated by BioSim)",
}


def split_reserve(initial_level, earth_delivered_total, produced_total, food_now):
    """"Protected reserve": splits Food_Store's current level into two
    accounting origins - Earth (Food_Store's initial level + freeze-dried
    food delivered) and Produced (printed food) - assuming crew consumption
    is subtracted from Produced first, and only touches the Earth reserve if
    what's Produced isn't enough to cover accumulated consumption.

    BioSim blends all mass into a single Food_Store with no batches or real
    FIFO, so there's no way to physically measure which specific unit of
    mass the crew actually ate - this is an accounting convention derived by
    exact mass balance (total_consumed is solved for, not measured
    directly), not a physical measurement. It's internally consistent by
    construction: earth_remaining + produced_remaining == food_now always.

    Returns (earth_remaining, produced_remaining)."""
    earth_total = initial_level + earth_delivered_total
    consumed_total = earth_total + produced_total - food_now
    if consumed_total <= produced_total:
        return earth_total, produced_total - consumed_total
    return earth_total - (consumed_total - produced_total), 0.0


def self_sufficiency_stats(rows, window=SELF_SUFFICIENCY_WINDOW):
    """Derives food self-sufficiency metrics from `rows` (one row per tick,
    with food_impr/food_consumed already accumulated since start - see
    CUMULATIVE_COLUMNS/mission_row - and food_earth already computed by
    split_reserve). Pure function of rows -> dict, never touches BioSim, so
    it can be reused both for the final summary and for the "recent pace"
    line printed every --print-every ticks during the mission (with
    window = ticks since the last print, instead of SELF_SUFFICIENCY_WINDOW).

    - ratio_total/produced_rate_total/consumed_rate_total: averaged over the
      WHOLE mission since tick 1 - hides the recent trend, only says "where
      we stand overall". A fault that ended thousands of ticks ago (or that
      never actually affected production, see docs/modules/malfunctions.md
      on --co2-fault alone) can end up completely diluted here without that
      being a calculation error - these are full-mission averages, not a
      snapshot of the moment.
    - produced_rate/consumed_rate/ratio_window: the same but only over the
      last `window` ticks - the CURRENT trend, which is what matters for
      knowing whether the gap is closing or widening RIGHT NOW, not overall
      since the start.
    - ticks_to_self_sufficiency: estimated ticks (extrapolating the recent
      pace) until accumulated production catches up with accumulated
      consumption; 0 if already reached; None if it's never reached at the
      recent pace (recent surplus <= 0).
    - buffer_ticks: how many ticks the remaining Earth reserve (food_earth)
      would last if production stopped today and consumption kept going at
      the recent pace; None if recent consumption is 0."""
    last = rows[-1]
    produced_total = last["food_impr"]
    consumed_total = last["food_consumed"]
    ratio_total = produced_total / consumed_total * 100 if consumed_total else 0.0
    produced_rate_total = produced_total / last["tick"] if last["tick"] else 0.0
    consumed_rate_total = consumed_total / last["tick"] if last["tick"] else 0.0

    base = rows[max(0, len(rows) - 1 - window)]
    ticks_window = last["tick"] - base["tick"]
    produced_window = last["food_impr"] - base["food_impr"]
    consumed_window = last["food_consumed"] - base["food_consumed"]
    produced_rate = produced_window / ticks_window if ticks_window else 0.0
    consumed_rate = consumed_window / ticks_window if ticks_window else 0.0
    ratio_window = produced_window / consumed_window * 100 if consumed_window else 0.0

    deficit = consumed_total - produced_total
    surplus_rate = produced_rate - consumed_rate
    if deficit <= 0:
        ticks_to_self_sufficiency = 0
    elif surplus_rate > 0:
        ticks_to_self_sufficiency = deficit / surplus_rate
    else:
        ticks_to_self_sufficiency = None

    buffer_ticks = last["food_earth"] / consumed_rate if consumed_rate > 0 else None

    return {
        "produced_total": produced_total,
        "consumed_total": consumed_total,
        "ratio_total": ratio_total,
        "produced_rate_total": produced_rate_total,
        "consumed_rate_total": consumed_rate_total,
        "produced_rate": produced_rate,
        "consumed_rate": consumed_rate,
        "ratio_window": ratio_window,
        "ticks_to_self_sufficiency": ticks_to_self_sufficiency,
        "buffer_ticks": buffer_ticks,
    }


def _cumulative_at_or_before(series, key, target_tick):
    """Cumulative value of `key` in a module_series list ({"tick": t, ...}
    entries, sampled every --print-every ticks) at the last sampled point
    with tick <= target_tick. 0.0 if the series starts after target_tick or
    is empty - same "no data yet" convention as the rest of this module."""
    value = 0.0
    for entry in series or []:
        if entry["tick"] > target_tick:
            break
        value = entry.get(key, 0.0)
    return value


def success_metrics(module_series, rows, window=SELF_SUFFICIENCY_WINDOW):
    """Three 'success' metrics for the full ISRU chain, derived from the
    accumulated totals (last row) of co2_capturer/cupriavidus_fermenter/
    fusarium_fermenter/bioink_blend - all 0 (and therefore None here, see
    below) in --baseline mode, where those modules never get to tick.
    `rows` (the full mission series, see mission_row) is needed for
    co2_conversion_efficiency - see below for why.

    - co2_conversion_efficiency: final bioink produced per unit of CO2
      entering CO2_Store, summing all FOUR real inflows (life-support VCCR,
      ISRU capturer+compressor, F2 respiration, incinerator - see
      docs/modules/malfunctions.md) - NOT just the ISRU path
      (co2_capturer/filter_compressor), unlike this metric's first version.
      Changed after discovering live that using only that path produced a
      misleading ratio: the life-support VCCR alone already more than
      covers F1's CO2 demand (verified repeatedly this session), so
      suppressing only the ISRU path with --co2-fault doesn't affect real
      food production at all - but it DID crater the metric's denominator
      the longer the fault lasted, inflating the ratio 60x with no real
      improvement in system performance (identical numerator across the two
      compared runs). Summing all 4 sources, the denominator no longer
      depends on which one of them is faulted.

      Still not fault-invariant, though: a fault that suppresses just ONE of
      the four sources (e.g. CO2_Store capacity loss) shrinks the
      denominator without a proportional change in bioink output, so the
      ratio can rise even while absolute food output falls (see
      docs/baseline_vs_isru_report.md). co2_conversion_efficiency_window/
      co2_efficiency_diverging below exist to flag exactly that case instead
      of relying on a human noticing it across scenario tables.
    - co2_conversion_efficiency_window: the same ratio, but computed only
      from the deltas of the last `window` ticks (mirrors
      self_sufficiency_stats's ratio_window) - the CURRENT trend rather than
      the whole-mission average.
    - co2_efficiency_diverging: True when the recent ratio is higher than
      the whole-mission ratio WHILE the recent bioink production rate is
      lower than the whole-mission average rate - i.e. the ratio is
      improving only because its denominator shrank, not because more food
      is actually being made. False (never diverging) whenever either ratio
      is None (no data).
    - martian_energy: martian CO2 processed by F1 (its direct CO2Consumer +
      what the H2/CRS tap spends indirectly, see
      cupriavidus_fermenter.columns()['co2_mars']) per unit of real energy
      spent fermenting (both F1+F2: main Injector + climate control + F1's
      H2 tap) - how much CO2 gets fixed per watt invested.
    - co2_cycle: fraction of the martian CO2 F1 consumes that F2 returns via
      its own respiration - how closed the CO2 loop is between the two
      fermenters.

    Returns a dict; any ratio with a 0 denominator is returned as None (not
    0.0) so as not to confuse "no data" with "a genuinely null ratio"."""
    def _last(name, key):
        series = module_series.get(name) or []
        return series[-1].get(key, 0.0) if series else 0.0

    last_row = rows[-1] if rows else {}
    last_tick = last_row.get("tick", 0)
    co2_compressed = _last("filter_compressor", "co2_comp")
    co2_vccr = last_row.get("co2_vccr", 0.0)
    co2_f2_returned = _last("fusarium_fermenter", "co2_ret")
    co2_incinerator = last_row.get("co2_incinerador", 0.0)
    co2_total_in = co2_compressed + co2_vccr + co2_f2_returned + co2_incinerator

    bioink_produced = _last("bioink_blend", "bioink")
    martian_co2_used = _last("cupriavidus_fermenter", "co2_mars")
    total_fermentation_energy = _last("cupriavidus_fermenter", "power_tot") + _last("fusarium_fermenter", "power_tot")

    base_row = rows[max(0, len(rows) - 1 - window)] if rows else {}
    base_tick = base_row.get("tick", 0)
    base_co2_total_in = (
        _cumulative_at_or_before(module_series.get("filter_compressor"), "co2_comp", base_tick)
        + base_row.get("co2_vccr", 0.0)
        + _cumulative_at_or_before(module_series.get("fusarium_fermenter"), "co2_ret", base_tick)
        + base_row.get("co2_incinerador", 0.0)
    )
    base_bioink_produced = _cumulative_at_or_before(module_series.get("bioink_blend"), "bioink", base_tick)

    co2_total_in_window = co2_total_in - base_co2_total_in
    bioink_produced_window = bioink_produced - base_bioink_produced
    window_ticks = last_tick - base_tick

    co2_conversion_efficiency = bioink_produced / co2_total_in if co2_total_in else None
    co2_conversion_efficiency_window = (
        bioink_produced_window / co2_total_in_window if co2_total_in_window else None
    )
    diverging = False
    if co2_conversion_efficiency is not None and co2_conversion_efficiency_window is not None \
            and window_ticks > 0 and last_tick > 0:
        rate_total = bioink_produced / last_tick
        rate_window = bioink_produced_window / window_ticks
        diverging = co2_conversion_efficiency_window > co2_conversion_efficiency and rate_window < rate_total

    return {
        "co2_conversion_efficiency": co2_conversion_efficiency,
        "co2_conversion_efficiency_window": co2_conversion_efficiency_window,
        "co2_efficiency_diverging": diverging,
        "martian_energy": martian_co2_used / total_fermentation_energy if total_fermentation_energy else None,
        "co2_cycle": co2_f2_returned / martian_co2_used if martian_co2_used else None,
    }


def format_recent_pace(stats, window_ticks):
    """One-line summary of self_sufficiency_stats() for the periodic
    "since last report" style output during the mission loop (see
    simulation.py) - mirrors the maintenance-events line, same spirit."""
    return (f"      >>> pace (last {window_ticks} ticks): "
            f"produced {stats['produced_rate']:.2f}/tick, "
            f"consumed {stats['consumed_rate']:.2f}/tick "
            f"(interval self-suf. {stats['ratio_window']:.1f}%)")


def print_section_title(title):
    """Shared header style for every top-level block of the report (legend,
    mission summary) - a blank line, the title, and a rule under it sized to
    the title, so every section of the output reads the same way instead of
    each block inventing its own spacing."""
    print()
    print(title)
    print("-" * len(title))


def print_legend(columns, title="COLUMN LEGEND"):
    """Prints a flat glossary for whichever columns actually appear in this
    run's table (mission columns, or the selected modules' combined
    columns) - unknown keys just show the key itself, so this never breaks
    for a module that hasn't been added to COLUMN_LEGEND yet."""
    print_section_title(title)
    for key in columns:
        if key == "tick":
            continue
        print(f"  {key:<14} {COLUMN_LEGEND.get(key, key)}")
    print("-" * len(title))


def format_repr(obj, columns):
    """Formats {class_name}(k=v, k2=v2, ...) from a columns() dict - the
    shared __repr__ body for every control module."""
    body = ", ".join(
        f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}"
        for k, v in columns.items()
    )
    return f"{type(obj).__name__}({body})"


# Max width of a text value in the CONSOLE tables - beyond this it's
# truncated to "item, item, ... +N more" (see _format_value). Only affects
# console formatting: columns()/the HTML report still receive the full
# string untouched. Meant for printer_3d-style "dish" columns (a "name xN,
# name xN, ..." breakdown that can grow to hundreds of characters with a
# 70-dish catalog and break the alignment of the following columns in the
# same row) - generic, not specific to that module, for any text column
# that grows too large.
MAX_TEXT_WIDTH = 70


def _format_value(value):
    if isinstance(value, bool):
        return "yes" if value else ""
    if isinstance(value, float):
        return f"{value:.2f}"
    if value is None:
        return ""
    text = str(value)
    if len(text) <= MAX_TEXT_WIDTH:
        return text
    items = text.split(", ")
    shown, length = [], 0
    for item in items:
        length += len(item) + 2
        if length > MAX_TEXT_WIDTH and shown:
            break
        shown.append(item)
    remaining = len(items) - len(shown)
    return ", ".join(shown) + (f", +{remaining} more" if remaining else "")


def column_widths(columns):
    return {c: max(len(c), 8) for c in columns}


def print_header(columns, widths=None, groups=None):
    """groups: optional list of (label, [column_keys]) - e.g.
    MISSION_COLUMN_GROUPS - to print with '||' separators between blocks
    (mirrors print_module_header's style) instead of one long flat row.
    "tick" is expected to lead `columns` but is never part of a group - it
    prints on its own to the left of the first '||', same as
    print_module_header's tick_label."""
    widths = widths or column_widths(columns)
    if groups is None:
        print("  ".join(f"{c:>{widths[c]}}" for c in columns))
    else:
        sections = ["  ".join(f"{c:>{widths[c]}}" for c in keys) for _, keys in groups]
        print(f"{'tick':>{widths.get('tick', 8)}} || " + " || ".join(sections))
    return widths


def print_row(row, widths, groups=None):
    """groups: see print_header - must match what was passed there."""
    if groups is None:
        print("  ".join(f"{_format_value(row[c]):>{widths[c]}}" for c in widths))
    else:
        sections = ["  ".join(f"{_format_value(row[c]):>{widths[c]}}" for c in keys) for _, keys in groups]
        print(f"{row['tick']:>{widths.get('tick', 8)}} || " + " || ".join(sections))


def crew_alive_count(state):
    """(alive, total) crew members in Crew_Quarters_Group. Separate from
    mission_row so simulation.py can check it EVERY tick (a death is a
    point event - it's only visible in the printed row if it coincides with
    --print-every, and mission_row itself is only called in mission mode,
    never in --modules) and warn on the console at the exact moment, without
    waiting for the next row."""
    crew = state["modules"]["Crew_Quarters_Group"]["properties"]["crewPeople"]
    alive = sum(1 for p in crew if p["currentActivity"]["name"] != "dead")
    return alive, len(crew)


def mission_row(tick, state):
    """One row of mission-critical numbers: the stores crew survival
    directly depends on (food, water, power, waste, cabin air) plus how many
    crew are still alive. Reuses biosim_client.read_metrics rather than
    re-deriving the same values a second way.

    food_liof/food_impr are the actual INSTANTANEOUS inflow into Food_Store
    THIS tick by source (freeze-dried cargo imported from Earth, no crops/
    BiomassPS/FoodProcessor in this mission's design, see the XML; vs. the
    bioink/Printer3D_Injector path) - the caller (simulation.py) turns
    these into running totals before storing/printing the row, see
    CUMULATIVE_COLUMNS.

    food_consumed is different: metrics["food_actual"] (Crew_Quarters_Group's
    Food consumer actualFlowRates[0]) is NOT an instantaneous per-tick flow
    like the Injector connectors above - verified empirically (advance_tick
    a few times, watch actualFlowRates[0] grow by a constant ~0.43/tick from
    tick 1): it's BioSim's OWN running total of food consumed since
    simulation start. So it's already cumulative and must be used as-is;
    accumulating it again in simulation.py (like food_liof/food_impr)
    double-counts it and blows up quadratically (caught via a live sim
    showing food_consumed reaching tens of millions by tick 12000).

    co2_vccr/co2_incinerador: same "instantaneous flow, caller accumulates"
    deal as food_liof/food_impr, but for the two of CO2_Store's four real
    inflows that have no Python module of their own (the life-support VCCR
    and Waste_Incinerator are both native BioSim modules - see
    docs/modules/malfunctions.md on the four CO2 sources). Added
    specifically so success_metrics() can compute co2_conversion_efficiency
    against ALL FOUR sources feeding CO2_Store, not just the ISRU path
    (co2_capturer/filter_compressor) - using only that one source produced a
    misleading ratio: suppressing it alone barely dents food production
    (the life-support VCCR alone covers F1's tiny demand), so the ratio
    could swing wildly just from how long that one source was faulted,
    without any real change in outcome."""
    metrics = read_metrics(state)
    alive, total = crew_alive_count(state)
    return {
        "tick": tick,
        "food": metrics["food"],
        "food_liof": read_actual_flow(state, "FreezeDried_Food_Injector", "producers", "Food"),
        "food_impr": read_actual_flow(state, "Printer3D_Injector", "producers", "Food"),
        "food_consumed": metrics["food_actual"],
        "water": metrics["potable"],
        "power": metrics["power"],
        "dry_waste": metrics["dry_waste"],
        "dirty_water": metrics["dirty_water"],
        "o2_pct": metrics["o2_cab_pct"],
        "co2_pct": metrics["co2_cab_pct"],
        "crew": f"{alive}/{total}",
        # numeric, not printed in the table (not in MISSION_COLUMNS) but
        # needed to chart crew survival in the HTML report.
        "crew_alive": alive,
        "crew_total": total,
        # also not printed in the mission table (they feed CO2_Store, not
        # Food_Store) - only used by success_metrics(), see above.
        "co2_vccr": read_actual_flow(state, "VCCR", "producers", "CO2"),
        "co2_incinerador": read_actual_flow(state, "Waste_Incinerator", "producers", "CO2"),
    }


def _print_metric_row(label, value_str, widths):
    """One aligned 'label: value' row shared by every sub-block of
    print_mission_summary - value_str is already formatted (number, percent,
    or free text like 'already reached'), so every row lines up on the same
    column regardless of what kind of value it holds."""
    print(f"  {label:<{widths['metric']}}{value_str:>{widths['min']}}")


def print_mission_summary(rows):
    """Final recap: min/max/final for the fluctuating mission metrics (food,
    water, power, cabin air don't just accumulate like a module's totals, so
    the last row alone doesn't show whether they dipped dangerously low at
    some point), crew survival, food provenance and self-sufficiency."""
    numeric_keys = ["food", "water", "power", "dry_waste", "dirty_water", "o2_pct", "co2_pct"]
    widths = {"metric": 20, "min": 12, "max": 12, "final": 12}

    print_section_title("Mission summary")
    print(f"  {'metric':<{widths['metric']}}{'min':>{widths['min']}}{'max':>{widths['max']}}{'final':>{widths['final']}}")
    for key in numeric_keys:
        values = [r[key] for r in rows]
        print(f"  {key:<{widths['metric']}}{min(values):>{widths['min']}.1f}"
              f"{max(values):>{widths['max']}.1f}{values[-1]:>{widths['final']}.1f}")
    _print_metric_row("ticks simulated", str(len(rows)), widths)
    _print_metric_row("crew alive at end", rows[-1]["crew"], widths)

    print()
    print(f"  {'food source':<{widths['metric']}}{'total':>{widths['min']}}")
    # Already accumulated (see CUMULATIVE_COLUMNS) - the mission total is
    # the last row's value, not the sum of all rows (that would count each
    # tick several times over).
    totals = {key: rows[-1][key] for key in CUMULATIVE_COLUMNS}
    combined = sum(totals.values())
    for key in CUMULATIVE_COLUMNS:
        pct = totals[key] / combined * 100 if combined else 0.0
        _print_metric_row(key, f"{totals[key]:.1f}  ({pct:.1f}%)", widths)

    # "how much came in overall" (above) is a different question from "how
    # much of each origin remains right now" (this) - food_earth/food_prod
    # are already computed per tick via split_reserve() (see
    # simulation.py), so it's enough to read the last row, same as food
    # source above.
    print()
    print(f"  {'food reserve':<{widths['metric']}}{'remaining':>{widths['min']}}")
    _print_metric_row("earth", f"{rows[-1]['food_earth']:.1f}", widths)
    _print_metric_row("produced", f"{rows[-1]['food_prod']:.1f}", widths)

    # Self-sufficiency: "food source"/"food reserve" above say how much has
    # come in and how much remains right now by origin; this says whether
    # the F1->F2->bioink->printer chain is gaining ground on crew
    # consumption, and how far/close it is to being enough on its own - the
    # mission's real sustainability question. See self_sufficiency_stats().
    print()
    stats = self_sufficiency_stats(rows)
    window_shown = min(len(rows) - 1, SELF_SUFFICIENCY_WINDOW)
    print(f"  {'self-sufficiency':<{widths['metric']}}{'value':>{widths['min']}}   (last {window_shown} ticks)")
    _print_metric_row("produced pace", f"{stats['produced_rate']:.2f} /tick", widths)
    _print_metric_row("consumed pace", f"{stats['consumed_rate']:.2f} /tick", widths)
    _print_metric_row("accumulated ratio", f"{stats['ratio_total']:.1f}%", widths)
    _print_metric_row("recent ratio", f"{stats['ratio_window']:.1f}%", widths)

    if stats["ticks_to_self_sufficiency"] == 0:
        crossover = "already reached"
    elif stats["ticks_to_self_sufficiency"] is None:
        crossover = "not reached at current pace"
    else:
        crossover_tick = rows[-1]["tick"] + stats["ticks_to_self_sufficiency"]
        more_days = stats["ticks_to_self_sufficiency"] / 24
        crossover = f"tick {crossover_tick:.0f}  (~{more_days:.0f} more days)"
    _print_metric_row("self-suf. crossover", crossover, widths)

    if stats["buffer_ticks"] is None:
        buffer_txt = "n/a (recent consumption = 0)"
    else:
        buffer_txt = f"{stats['buffer_ticks'] / 24:.0f} days"
    _print_metric_row("emergency reserve", buffer_txt, widths)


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
