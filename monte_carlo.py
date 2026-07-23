# monte_carlo.py
# Paired Monte Carlo comparison: the same batch of random faults applied
# both to the --baseline scenario (only the Earth-imported food reserve)
# and to the full ISRU system (F1->F2->bioink->printer), to see whether
# ISRU holds up better under stress than baseline.
#
# simulation.py isn't importable as a library (everything runs at module
# level, with no run_mission() function) - this script follows the same
# pattern already used by several debugging scripts this session: it
# imports the module classes directly and runs the tick loop by hand with
# start_simulation/advance_tick/read_simulation_state.
#
# Paired design: for each trial ONE fault schedule is drawn (with
# random.Random(seed) so it's reproducible) and applied IDENTICALLY to both
# scenarios - so any difference in outcome is due to the system, not to
# which faults randomly landed on which scenario.
#
# Run: python3 monte_carlo.py --trials 12 --ticks 500 --workers 3
import argparse
import random
import re
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from src.biosim_client import start_simulation, advance_tick, read_simulation_state
from src.modulos.co2_capturer import CO2Capturer
from src.modulos.filter_compressor import FilterCompressor
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter
from src.modulos.fusarium_fermenter import FusariumFermenter
from src.modulos.bioink_processing import BioinkProcessing
from src.modulos.bioink_blend import BioinkBlend
from src.modulos.printer_3d import Printer3D
from src.modulos.hygiene_grey_water import HygieneGreyWater
from src.modulos.crew_wellbeing import CrewWellbeing
from src.modulos.power_backup import PowerBackup
from src.modulos.malfunctions import (
    FaultTimer, REAL_STORES,
    trigger_store_leak, trigger_store_capacity_loss, end_store_fault,
    trigger_culture_contamination,
    trigger_earth_supply_cutoff, end_earth_supply_cutoff,
    trigger_life_support_vccr_fault, end_life_support_vccr_fault,
    trigger_incinerator_shutdown, end_incinerator_shutdown,
)
from src.reporting import mission_row, self_sufficiency_stats, split_reserve, crew_alive_count
from src.monte_carlo_report import write_report

CONFIG_PATH = Path(__file__).resolve().parent / "configuration" / "prime_simulation.biosim"

# Relevant to both scenarios (baseline also runs co2_capturer/
# filter_compressor/hygiene/wellbeing). earth_supply_cutoff belongs here:
# it's native to the XML, independent of which Python modules are active.
BOTH_RELEVANT = [
    "dust_storm", "co2_capturer_fault", "life_support_vccr_fault",
    "incinerator_shutdown", "store_leak", "store_capacity_loss",
    "earth_supply_cutoff",
]
# Only have an effect on ISRU (harmless no-op in baseline, those modules
# don't even run there) - left in the catalog on purpose: more possible
# fault surface on the more complex system is a fair comparison.
ISRU_ONLY = ["culture_contamination", "nozzle_jam", "under_sterilization", "fusarium_shutdown"]

INTENSITIES = ["LOW_MALF", "MEDIUM_MALF", "SEVERE_MALF"]


EARTH_SUPPLY_CUTOFF_WEIGHT = 0.8  # see the comment on why it's overweighted, below


def build_fault_schedule(rng, ticks):
    """Fault schedule for ONE trial: between 3 and 6 DISTINCT types (no
    repeats), ~70% from the "both scenarios" pool and the rest from the
    "ISRU only" pool. Each entry carries its own trigger tick, duration, and
    intensity (where applicable).

    earth_supply_cutoff is overweighted (80% chance of appearing, instead
    of the ~1/7 a uniform draw would give it): it's the ONLY fault in the
    catalog that touches baseline's food (the rest affect CO2/water/power,
    which baseline never converts into food any way) - without this,
    baseline's final food barely varied from trial to trial in the earlier
    batch (~7071 kg in nearly all of them), because the vast majority of
    trials never touched its one food source at all."""
    total = rng.randint(3, 6)
    n_both = min(len(BOTH_RELEVANT), max(1, round(total * 0.7)))
    n_isru = min(len(ISRU_ONLY), total - n_both)

    both_pool = list(BOTH_RELEVANT)
    both_picks = []
    if rng.random() < EARTH_SUPPLY_CUTOFF_WEIGHT:
        both_picks.append("earth_supply_cutoff")
        both_pool.remove("earth_supply_cutoff")
    both_picks += rng.sample(both_pool, min(max(0, n_both - len(both_picks)), len(both_pool)))

    fault_types = both_picks + rng.sample(ISRU_ONLY, n_isru)

    schedule = []
    for fault_type in fault_types:
        entry = {
            "type": fault_type,
            "tick": rng.randint(50, max(51, ticks - 150)),
            "duration": rng.randint(20, 80),
            "intensity": rng.choice(INTENSITIES),
        }
        if fault_type in ("store_leak", "store_capacity_loss"):
            entry["store"] = rng.choice(sorted(REAL_STORES))
        if fault_type == "culture_contamination":
            entry["target"] = rng.choice(["f1", "f2"])
        schedule.append(entry)
    return schedule


def instantiate_modules():
    """The same set of 9 modules as simulation.py, always instantiated in
    full (even in baseline mode) - so "ISRU only" faults have a real object
    to trigger on (they do nothing useful if the module isn't in
    active_modules, but they don't crash either). auto_maintenance=True on
    the printer is essential: it's the ONLY way for nozzle_jam to recover on
    its own within the trial window (it has no end_* of its own)."""
    capturer = CO2Capturer(auto_cleaning=True, max_ticks_without_cleaning=30)
    # auto_storms=False on purpose: by default FilterCompressor can trigger
    # spontaneous dust storms via the global random.random(), bypassing our
    # seeded rng - that breaks the paired design's reproducibility (same
    # seed, same fault schedule, but baseline's compressor and ISRU's would
    # roll dice independently and uncontrolled). All storms in this Monte
    # Carlo come ONLY from the schedule drawn by build_fault_schedule().
    compressor = FilterCompressor(auto_maintenance=True, max_ticks_without_maintenance=30,
                                   auto_filter_cleaning=True, max_ticks_without_filter_cleaning=30,
                                   auto_storms=False)
    fermenter = CupriavidusFermenter(ticks_per_batch=24)
    fusarium = FusariumFermenter()
    bioink = BioinkProcessing()
    blend = BioinkBlend(bioink)
    printer = Printer3D(bioink, auto_maintenance=True, max_ticks_without_maintenance=20)
    hygiene = HygieneGreyWater()
    wellbeing = CrewWellbeing(printer)
    power_backup = PowerBackup()
    all_modules = [capturer, compressor, fermenter, fusarium, bioink, blend, printer, hygiene,
                   wellbeing, power_backup]
    return {
        "capturer": capturer, "compressor": compressor, "fermenter": fermenter,
        "fusarium": fusarium, "bioink": bioink, "blend": blend,
        "printer": printer, "hygiene": hygiene, "wellbeing": wellbeing,
        "power_backup": power_backup,
        "all": all_modules,
    }


def _trigger_fault(sim_id, entry, mods, fermenters_by_target, timers):
    """Dispatches a scheduled fault to its corresponding object/function.
    Self-repairing faults (dust_storm/co2_capturer_fault/fusarium_shutdown/
    under_sterilization) carry their own internal FaultTimer, nothing to
    track here. A one-shot fault with no duration (culture_contamination,
    nozzle_jam) doesn't need a timer either. The rest are "loose": they have
    no Python class of their own (or don't use it for this), so they need a
    FaultTimer here in the driver + their matching end_* when it expires -
    same pattern as simulation.py."""
    ftype = entry["type"]
    intensity = entry["intensity"]
    duration = entry["duration"]

    if ftype == "dust_storm":
        mods["compressor"].trigger_storm(sim_id, duration=duration, intensity=intensity)
    elif ftype == "co2_capturer_fault":
        mods["capturer"].trigger_fault(sim_id, duration, intensity)
    elif ftype == "fusarium_shutdown":
        mods["fusarium"].trigger_shutdown(sim_id, duration, intensity)
    elif ftype == "under_sterilization":
        mods["bioink"].trigger_under_sterilization(duration)
    elif ftype == "nozzle_jam":
        mods["printer"].trigger_nozzle_jam()
    elif ftype == "culture_contamination":
        trigger_culture_contamination(fermenters_by_target[entry["target"]])
    elif ftype == "life_support_vccr_fault":
        trigger_life_support_vccr_fault(sim_id, intensity)
        timer = FaultTimer()
        timer.start(duration)
        timers[id(entry)] = (timer, lambda: end_life_support_vccr_fault(sim_id))
    elif ftype == "incinerator_shutdown":
        trigger_incinerator_shutdown(sim_id, intensity)
        timer = FaultTimer()
        timer.start(duration)
        timers[id(entry)] = (timer, lambda: end_incinerator_shutdown(sim_id))
    elif ftype == "earth_supply_cutoff":
        trigger_earth_supply_cutoff(sim_id, intensity)
        timer = FaultTimer()
        timer.start(duration)
        timers[id(entry)] = (timer, lambda: end_earth_supply_cutoff(sim_id))
    elif ftype == "store_leak":
        trigger_store_leak(sim_id, entry["store"], intensity)
        timer = FaultTimer()
        timer.start(duration)
        timers[id(entry)] = (timer, lambda store=entry["store"]: end_store_fault(sim_id, store))
    elif ftype == "store_capacity_loss":
        # ALWAYS with a duration (unlike simulation.py, where it's
        # optional) - without this the store stays broken for the rest of
        # the trial, a disproportionate outcome compared to the other
        # faults.
        trigger_store_capacity_loss(sim_id, entry["store"], intensity)
        timer = FaultTimer()
        timer.start(duration)
        timers[id(entry)] = (timer, lambda store=entry["store"]: end_store_fault(sim_id, store))
    else:
        raise ValueError(f"unknown fault type: {ftype}")


SAMPLE_POINTS = 60  # samples per trial/scenario for the store charts - independent of `ticks`

# "NAME has died from CAUSE on tick N" - the only source for the REAL cause
# of death is this SLF4J log shared by the whole container (it's not in the
# per-tick structured state), with no sim_id on the line itself. It's
# cross-referenced by (name, tick) against the death events each trial
# already records on its own - see _parse_death_causes/_annotate_death_causes.
# " - " anchors to the fixed separator SLF4J always inserts between the
# logger's class name and the actual message - without this, the name group
# (non-greedy, but with nothing shorter to latch onto before the literal
# ' has died from', which only appears once per line) ends up capturing the
# whole line back from the log level (INFO), including the full Java
# package, instead of just the name.
_DEATH_LOG_RE = re.compile(r" - ([A-Z][\w .'-]*?) has died from ([a-z0-9 ]+?) on tick (\d+)")


def run_scenario(schedule, ticks, scenario, sample_points=SAMPLE_POINTS):
    """Runs a fresh `ticks`-tick simulation, applying `schedule`, with
    `scenario`'s module set ("baseline" or "isru"). Cuts the loop short as
    soon as the whole crew dies (crew_alive==0): besides saving compute on
    trials with early extinction, this avoids computing
    self_sufficiency_stats() over ticks after death, where food_consumed
    freezes (no one left to eat) but food_impr keeps accumulating "phantom"
    production - that was inflating the self-sufficiency ratio precisely in
    the worst trials.

    Returns a dict: rows, crew_alive/crew_total (from the last state read),
    death_events (a list of {name, tick} in the order they died - the cause
    is filled in afterward, in run_batch, with a single pass over the
    logs), min_food (the lowest Food_Store level reached) and series (~60
    samples per tick of food/water/power/accumulated production/crew
    alive, for the report's comparison charts)."""
    sim_id = start_simulation(str(CONFIG_PATH))
    mods = instantiate_modules()
    active_modules = (
        [mods["capturer"], mods["compressor"], mods["hygiene"], mods["wellbeing"], mods["power_backup"]]
        if scenario == "baseline" else mods["all"]
    )
    fermenters_by_target = {"f1": mods["fermenter"], "f2": mods["fusarium"]}
    timers = {}

    state = read_simulation_state(sim_id)
    food_store_initial_level = state["modules"]["Food_Store"]["properties"]["currentLevel"]
    food_liof_total = 0.0
    food_impr_total = 0.0
    rows = []
    death_events = []
    dead_names = set()
    min_food = food_store_initial_level
    sample_every = max(1, ticks // sample_points)
    series = []

    for t in range(1, ticks + 1):
        for entry in schedule:
            if entry["tick"] == t:
                _trigger_fault(sim_id, entry, mods, fermenters_by_target, timers)

        expired = [key for key, (timer, _) in timers.items() if timer.tick()]
        for key in expired:
            _, end_fn = timers.pop(key)
            end_fn()

        for module in active_modules:
            module.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        for module in active_modules:
            module.record_result(state)

        row = mission_row(t, state)
        food_liof_total += row["food_liof"]
        food_impr_total += row["food_impr"]
        row["food_liof"] = food_liof_total
        row["food_impr"] = food_impr_total
        row["food_earth"], row["food_prod"] = split_reserve(
            food_store_initial_level, food_liof_total, food_impr_total, row["food"])
        rows.append(row)
        min_food = min(min_food, row["food"])

        for person in state["modules"]["Crew_Quarters_Group"]["properties"]["crewPeople"]:
            if person["currentActivity"]["name"] == "dead" and person["name"] not in dead_names:
                dead_names.add(person["name"])
                death_events.append({"name": person["name"], "tick": t})

        if t % sample_every == 0 or t == ticks:
            series.append({
                "tick": t, "food": row["food"], "water": row["water"], "power": row["power"],
                "food_impr_total": food_impr_total, "crew_alive": row["crew_alive"],
            })

        if row["crew_alive"] == 0:
            break

    alive, total = crew_alive_count(state)

    # A self-sufficiency score comparable across scenarios (unlike
    # ratio_total = produced/consumed, which in baseline is ALWAYS 0% by
    # construction - the printer never runs there, there's nothing to fix
    # about that, it's a fact, not a bug): what fraction of the Earth
    # reserve (Food_Store's initial stock + all the freeze-dried food
    # resupplied during the mission - the mission's only finite/
    # non-renewable mass) is still intact at the end. In baseline, 100% of
    # consumption comes from that reserve, so it decays naturally with
    # mission duration (and faster if earth_supply_cutoff cuts the
    # resupply) - it's never 0 unless the reserve runs out entirely. In
    # ISRU, printed food covers consumption first (see split_reserve),
    # protecting the Earth reserve, so it decays much less for the same
    # mission duration.
    earth_total = food_store_initial_level + food_liof_total
    protected_reserve_pct = (rows[-1]["food_earth"] / earth_total * 100) if earth_total else 0.0

    return {
        "rows": rows, "crew_alive": alive, "crew_total": total,
        "death_events": death_events, "min_food": min_food, "series": series,
        "protected_reserve_pct": protected_reserve_pct,
    }


def run_trial(seed, trial_id, ticks):
    rng = random.Random(seed)
    schedule = build_fault_schedule(rng, ticks)

    baseline = run_scenario(schedule, ticks, "baseline")
    isru = run_scenario(schedule, ticks, "isru")

    baseline_stats = self_sufficiency_stats(baseline["rows"])
    isru_stats = self_sufficiency_stats(isru["rows"])

    return {
        "trial_id": trial_id,
        "seed": seed,
        "n_faults": len(schedule),
        "fault_types": ",".join(e["type"] for e in schedule),
        "schedule": schedule,  # full detail (tick/duration/intensity/store/target) - for the report
        "crew_total": baseline["crew_total"],
        "baseline_crew_alive": baseline["crew_alive"],
        "baseline_food_final": baseline["rows"][-1]["food"],
        "baseline_min_food": baseline["min_food"],
        "baseline_ratio_total": baseline_stats["ratio_total"],
        "baseline_produced_total": baseline_stats["produced_total"],
        "baseline_buffer_ticks": baseline_stats["buffer_ticks"],
        "baseline_ticks_to_self_sufficiency": baseline_stats["ticks_to_self_sufficiency"],
        "baseline_protected_reserve_pct": baseline["protected_reserve_pct"],
        "baseline_death_events": baseline["death_events"],
        "baseline_series": baseline["series"],
        "isru_crew_alive": isru["crew_alive"],
        "isru_food_final": isru["rows"][-1]["food"],
        "isru_min_food": isru["min_food"],
        "isru_ratio_total": isru_stats["ratio_total"],
        "isru_produced_total": isru_stats["produced_total"],
        "isru_buffer_ticks": isru_stats["buffer_ticks"],
        "isru_ticks_to_self_sufficiency": isru_stats["ticks_to_self_sufficiency"],
        "isru_protected_reserve_pct": isru["protected_reserve_pct"],
        "isru_death_events": isru["death_events"],
        "isru_series": isru["series"],
    }


def _parse_death_causes(container="biosim-biosim-server-1"):
    """A single pass over `docker logs` (not per trial, so as not to reread
    a log that only grows throughout the whole batch) building a lookup
    (name, tick) -> {causes seen}. Several concurrent trials share this same
    stream with no sim_id on the line, so a collision (same name dying on
    the same tick in two different trials, with different causes) is
    possible though rare - it's marked ambiguous instead of guessed, see
    _annotate_death_causes."""
    try:
        proc = subprocess.run(["docker", "logs", container], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"      >>> warning: could not read 'docker logs {container}' for death causes: {exc}")
        return {}
    causes = {}
    for line in proc.stdout.splitlines() + proc.stderr.splitlines():
        m = _DEATH_LOG_RE.search(line)
        if not m:
            continue
        key = (m.group(1), int(m.group(3)))
        causes.setdefault(key, set()).add(m.group(2).strip())
    return causes


def _annotate_death_causes(results, causes):
    for r in results:
        for scenario in ("baseline", "isru"):
            for event in r[f"{scenario}_death_events"]:
                matches = causes.get((event["name"], event["tick"]), set())
                if len(matches) == 1:
                    event["cause"] = next(iter(matches))
                elif len(matches) > 1:
                    event["cause"] = f"ambiguous ({'/'.join(sorted(matches))})"
                else:
                    event["cause"] = "unknown"


def run_batch(n_trials, ticks, seed0, max_workers):
    """A trial that fails (e.g. advance_tick exhausts its retries against a
    real connection drop - see biosim_client._request) must not take down
    the whole batch: it's logged and the rest continue, so a single
    one-off failure doesn't lose hours of compute already done."""
    results = []
    failed = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(run_trial, seed0 + i, i, ticks): i for i in range(n_trials)}
        for future in as_completed(futures):
            trial_id = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                failed.append(trial_id)
                print(f"      >>> trial {trial_id} failed and is discarded: {exc}")
    if failed:
        print(f"WARNING: {len(failed)}/{n_trials} trials failed and are excluded from the report: {sorted(failed)}")
    results.sort(key=lambda r: r["trial_id"])

    if results:
        _annotate_death_causes(results, _parse_death_causes())
    return results


def print_summary_table(results, ticks):
    n = len(results)
    if n == 0:
        print("No trial completed successfully - nothing to summarize.")
        return
    baseline_survival = sum(1 for r in results if r["baseline_crew_alive"] == r["crew_total"]) / n * 100
    isru_survival = sum(1 for r in results if r["isru_crew_alive"] == r["crew_total"]) / n * 100
    baseline_ratio = statistics.mean(r["baseline_ratio_total"] for r in results)
    isru_ratio = statistics.mean(r["isru_ratio_total"] for r in results)
    baseline_food = statistics.mean(r["baseline_food_final"] for r in results)
    isru_food = statistics.mean(r["isru_food_final"] for r in results)
    isru_wins = sum(1 for r in results if r["isru_food_final"] > r["baseline_food_final"])

    print()
    print(f"=== MONTE CARLO SUMMARY ({n} paired trials, {ticks} ticks each) ===")
    print(f"{'metric':<32}{'baseline':>14}{'ISRU':>14}")
    print(f"{'crew survival %':<32}{baseline_survival:>14.1f}{isru_survival:>14.1f}")
    print(f"{'mean self-sufficiency %':<32}{baseline_ratio:>14.1f}{isru_ratio:>14.1f}")
    print(f"{'mean final food (kg)':<32}{baseline_food:>14.1f}{isru_food:>14.1f}")
    print(f"ISRU produced more final food than baseline in {isru_wins}/{n} trials ({isru_wins/n*100:.1f}%)")


def main():
    parser = argparse.ArgumentParser(description="Paired Monte Carlo comparison of baseline vs ISRU under random faults.")
    parser.add_argument("--trials", type=int, default=12)
    parser.add_argument("--ticks", type=int, default=500)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--workers", type=int, default=3,
                         help="less concurrent pressure on the BioSim server for long batches")
    parser.add_argument("--report", type=str, default="reports/monte_carlo_report.html",
                         help="path for the HTML report (success metrics + fault breakdown, "
                              "folder created if missing)")
    args = parser.parse_args()

    print(f"Running {args.trials} paired trials x {args.ticks} ticks, "
          f"base seed={args.seed}, {args.workers} threads...")
    t0 = time.time()
    results = run_batch(args.trials, args.ticks, args.seed, args.workers)
    elapsed = time.time() - t0
    print(f"Finished in {elapsed:.1f}s ({elapsed / args.trials:.1f}s/trial on average).")

    print_summary_table(results, args.ticks)

    meta = {"trials": args.trials, "ticks": args.ticks, "seed": args.seed}
    write_report(args.report, meta, results)
    print(f"Full report (success metrics + fault breakdown): {args.report}")


if __name__ == "__main__":
    main()
