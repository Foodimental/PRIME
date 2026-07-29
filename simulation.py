# simulation.py
# General driver for the Mars-to-Table simulation: starts the simulation and
# applies, tick by tick, the active control modules (src/modules/). To add a
# new module, instantiate it and add it to ACTIVE_MODULES - it must expose
# apply(sim_id, state), record_result(state) and columns(), same as
# CO2Capturer/FilterCompressor/CupriavidusFermenter.
#
# Reporting has two views (see src/reporting.py):
#   python3 simulation.py                              -> mission overview
#   python3 simulation.py --modules co2_capturer        -> just that module
#   python3 simulation.py --modules co2_capturer,filter_compressor  -> combined
#
# Run: python3 simulation.py
# Requires the BioSim server to be up (docker compose up in /srv/bioinformatica/nasa/biosim).
import argparse
import random
from pathlib import Path

from src.biosim_client import start_simulation, advance_tick, read_simulation_state
from src.modules.co2_capturer import CO2Capturer
from src.modules.filter_compressor import FilterCompressor
from src.modules.cupriavidus_fermenter import CupriavidusFermenter
from src.modules.fusarium_fermenter import FusariumFermenter
from src.modules.bioink_processing import BioinkProcessing
from src.modules.bioink_blend import BioinkBlend
from src.modules.printer_3d import Printer3D, dish_name_legend
from src.modules.hygiene_grey_water import HygieneGreyWater
from src.modules.crew_wellbeing import CrewWellbeing
from src.modules.power_backup import PowerBackup
from src.modules.potable_water_backup import PotableWaterBackup
from src.modules.malfunctions import (
    FaultTimer, trigger_store_leak, trigger_store_capacity_loss,
    end_store_fault, trigger_culture_contamination, REAL_STORES,
    trigger_earth_supply_cutoff, end_earth_supply_cutoff,
    trigger_life_support_vccr_fault, end_life_support_vccr_fault,
    trigger_incinerator_shutdown, end_incinerator_shutdown,
    build_fault_schedule, dispatch_scheduled_fault, FAULT_LABELS,
)
from src.reporting import (
    MISSION_COLUMNS, MISSION_COLUMN_GROUPS, mission_row, crew_alive_count,
    print_header, print_row, print_module_header, print_module_row, print_legend, split_reserve,
    success_metrics, print_section_title,
)
from src.html_report import write_report

CONFIG_PATH = Path(__file__).resolve().parent / "configuration" / "prime_simulation.biosim"


def _malf_intensity(name):
    """CLI flags take the bare 'LOW'/'MEDIUM'/'SEVERE' (argparse choices,
    see below); BioSim's REST API wants the '..._MALF' suffix."""
    return f"{name}_MALF"


def parse_arguments(module_names):
    parser = argparse.ArgumentParser(
        description="General driver for the Mars-to-Table simulation.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    sim = parser.add_argument_group("simulation and reporting")
    sim.add_argument("--ticks", type=int, default=12330,
                      help="number of ticks to simulate (default: 12330, ~500 Martian sols at "
                           "1 tick = 1 hour)")
    sim.add_argument("--print-every", type=int, default=500,
                      help="print a row every N ticks (always plus the last one); "
                           "the final summary still uses every tick regardless")
    sim.add_argument("--modules", type=str, default=None,
                      help="comma-separated list: shows those modules' detailed table "
                           f"instead of the mission summary. Available: {', '.join(module_names)}")
    sim.add_argument("--report", type=str, default="reports/mission_report.html",
                      help="path for the final HTML report (with charts, folder created if "
                           "missing); skipped in --modules mode")
    sim.add_argument("--baseline", action="store_true",
                      help="disables the ISRU food chain (F1/F2/bioink/printer); only "
                           "life support + the XML's pre-positioned food remain, to compare "
                           "self-sufficiency with vs. without the system")

    maint = parser.add_argument_group("automatic maintenance", "every N ticks of use, the "
                                       "module itself self-repairs (no manual intervention)")
    maint.add_argument("--clean-every", type=int, default=30,
                        help="ticks between automatic cleanings of the CO2 capturer's filter")
    maint.add_argument("--service-every", type=int, default=30,
                        help="ticks between automatic compressor servicing")
    maint.add_argument("--filter-clean-every", type=int, default=30,
                        help="ticks between automatic cleanings of the compressor's filter")
    maint.add_argument("--nozzle-service-every", type=int, default=20,
                        help="active ticks between automatic servicing of the 3D printer's "
                             "nozzle (without this, it degrades endlessly and ends up in "
                             "contingency)")
    maint.add_argument("--batch-ticks", type=int, default=24,
                        help="ticks per Cupriavidus fermenter batch before harvesting (~1 day); "
                             "shorter batches avoid F2's downstream feast/famine cycle")

    # --- faults: one per type, same flag trio pattern:
    # --<fault> enables it, --<fault>-tick when it triggers, --<fault>-duration/
    # -intensity for how it behaves while active. All either via native
    # BioSim or direct Python-state mutation - see src/modules/malfunctions.py.
    storm = parser.add_argument_group("fault: dust storm (compressor)")
    storm.add_argument("--dust-storm", action="store_true",
                        help="martian storm over the filter-compressor: cuts ALL its flows "
                             "at once while it lasts (all-or-nothing, not graduated)")
    storm.add_argument("--storm-tick", type=int, default=30, help="tick the storm starts")
    storm.add_argument("--storm-duration", type=int, default=10, help="storm duration in ticks")

    co2f = parser.add_argument_group("fault: martian CO2 capturer (VCCR)")
    co2f.add_argument("--co2-fault", action="store_true",
                       help="SUSTAINED, GRADUATED efficiency degradation (0.75/0.25/0.0 for "
                            "LOW/MEDIUM/SEVERE) - unlike the storm, doesn't cut the flow outright")
    co2f.add_argument("--co2-fault-tick", type=int, default=30, help="tick the fault starts")
    co2f.add_argument("--co2-fault-duration", type=int, default=50,
                       help="ticks it lasts before self-repairing")
    co2f.add_argument("--co2-fault-intensity", choices=("LOW", "MEDIUM", "SEVERE"), default="MEDIUM",
                       help="fault severity")

    ls_vccr = parser.add_argument_group(
        "fault: life-support VCCR (cabin CO2 recycler)",
        "The native VCCR that recycles crew-exhaled CO2 into CO2_Store (up to "
        "15000/tick) - DIFFERENT from --co2-fault (which targets martian_CO2_capturer, "
        "the martian ISRU path). CO2_Store has 4 sources total (this VCCR, the "
        "--dust-storm compressor, F2/Fusarium respiration, and the incinerator - see "
        "--fusarium-shutdown/--incinerator-shutdown below); cutting just one is never "
        "enough for F1 to notice a CO2 shortage, because the others more than cover "
        "for it - verified live this session. To reliably threaten food via CO2, use "
        "--capacity-loss-store CO2_Store instead of trying to cut inflow sources.",
    )
    ls_vccr.add_argument("--life-support-co2-fault", action="store_true",
                          help="same graduated 0.75/0.25/0.0 degradation as --co2-fault, but on "
                               "the cabin CO2 recycler")
    ls_vccr.add_argument("--life-support-co2-fault-tick", type=int, default=30,
                          help="tick the fault starts")
    ls_vccr.add_argument("--life-support-co2-fault-duration", type=int, default=50,
                          help="ticks it lasts before self-repairing")
    ls_vccr.add_argument("--life-support-co2-fault-intensity", choices=("LOW", "MEDIUM", "SEVERE"),
                          default="MEDIUM", help="fault severity")

    fus_shut = parser.add_argument_group(
        "fault: Fusarium_Fermenter (F2) shutdown",
        "Generic injector - the fault stops ALL its flows at once (biomass, O2, grey "
        "water, solid waste AND its CO2Producer), not just CO2 respiration. F2 stops "
        "fermenting entirely while it lasts, this isn't a surgical CO2-only fault.",
    )
    fus_shut.add_argument("--fusarium-shutdown", action="store_true",
                           help="stops Fusarium_Fermenter completely (all-or-nothing, like --dust-storm)")
    fus_shut.add_argument("--fusarium-shutdown-tick", type=int, default=30, help="tick it occurs")
    fus_shut.add_argument("--fusarium-shutdown-duration", type=int, default=50,
                           help="ticks it lasts before self-repairing")
    fus_shut.add_argument("--fusarium-shutdown-intensity", choices=("LOW", "MEDIUM", "SEVERE"),
                           default="SEVERE", help="fault severity")

    inc_shut = parser.add_argument_group(
        "fault: waste incinerator shutdown",
        "Its contribution to CO2_Store is deliberately tiny (~0.0145-0.02/tick measured) - "
        "on its own this fault changes nothing observable, it only matters combined with "
        "the other three.",
    )
    inc_shut.add_argument("--incinerator-shutdown", action="store_true",
                           help="stops Waste_Incinerator completely")
    inc_shut.add_argument("--incinerator-shutdown-tick", type=int, default=30, help="tick it occurs")
    inc_shut.add_argument("--incinerator-shutdown-duration", type=int, default=50,
                           help="ticks it lasts before self-repairing")
    inc_shut.add_argument("--incinerator-shutdown-intensity", choices=("LOW", "MEDIUM", "SEVERE"),
                           default="SEVERE", help="fault severity")

    ster = parser.add_argument_group("fault: under-sterilization (bioink processing)")
    ster.add_argument("--under-sterilization", action="store_true",
                       help="caps viscosity for a window of ticks - degrades batch quality "
                            "and, downstream, raises dish rejection")
    ster.add_argument("--under-sterilization-tick", type=int, default=30, help="tick it starts")
    ster.add_argument("--under-sterilization-duration", type=int, default=50,
                       help="ticks the cap lasts before lifting on its own")

    nozzle = parser.add_argument_group("fault: nozzle jam (3D printer)")
    nozzle.add_argument("--nozzle-jam", action="store_true",
                         help="instantaneous efficiency drop (unlike gradual per-dish wear) - "
                              "forces contingency immediately and SUSPENDS routine automatic "
                              "maintenance while it lasts (otherwise it would self-repair in "
                              "<=20 ticks regardless of --nozzle-jam-duration)")
    nozzle.add_argument("--nozzle-jam-tick", type=int, default=30, help="tick it jams")
    nozzle.add_argument("--nozzle-jam-duration", type=int, default=None,
                         help="ticks the jam lasts before self-repairing; without this flag, the "
                              "jam NEVER repairs on its own (same behavior as a store leak/"
                              "capacity loss with no duration)")

    contam = parser.add_argument_group("fault: culture contamination (fermenters)")
    contam.add_argument("--contaminate", type=str, default=None,
                         help="comma-separated list of fermenters to contaminate (kills half "
                              "the biomass, craters viability) - values: f1,f2")
    contam.add_argument("--contaminate-tick", type=int, default=30, help="tick it occurs")

    earth = parser.add_argument_group(
        "fault: cutoff of the freeze-dried supply from Earth",
        "FreezeDried_Food_Injector doesn't depend on any Python module (not even ISRU "
        "F1/F2/bioink/printer) - it's the ONLY food source still working in --baseline. "
        "Cutting it off is how to compare starvation: in --baseline, Food_Store gets no "
        "inflow at all; in the full system, the printer keeps producing food via ISRU.",
    )
    earth.add_argument("--cut-earth-supply", action="store_true",
                        help="cuts ALL of the freeze-dried drip flow while active "
                             "(all-or-nothing, same behavior as --dust-storm)")
    earth.add_argument("--cut-earth-supply-tick", type=int, default=30, help="tick it's cut")
    earth.add_argument("--cut-earth-supply-duration", type=int, default=50,
                        help="ticks the cutoff lasts before repairing")

    stores = parser.add_argument_group(
        "fault: resource stores",
        "only on the 8 stores where the fault was verified LIVE to have real effect "
        "(the rest of the XML's catalog registers in BioSim but never does anything - see "
        "REAL_STORES in src/modules/malfunctions.py)",
    )
    stores.add_argument("--leak-store", choices=sorted(REAL_STORES), default=None,
                         help="continuous leak: drains a %% of the level every tick (5/10/20%% "
                              "for LOW/MEDIUM/SEVERE) until --leak-duration; doesn't stop on its own")
    stores.add_argument("--leak-tick", type=int, default=30, help="tick the leak starts")
    stores.add_argument("--leak-duration", type=int, default=50, help="ticks active before repairing")
    stores.add_argument("--leak-intensity", choices=("LOW", "MEDIUM", "SEVERE"), default="MEDIUM",
                         help="leak severity")
    stores.add_argument("--capacity-loss-store", choices=sorted(REAL_STORES), default=None,
                         help="one-shot capacity cut (0/25/50%% for SEVERE/MEDIUM/LOW), rescaling "
                              "the level to keep the same fill %%. With SEVERE, capacity stays at "
                              "0 no matter what any other module tries to put in there (useful to "
                              "force a real shortage no producer can mask - e.g. CO2_Store with "
                              "SEVERE and a ~15-25 tick duration is the reliable way to make F1/"
                              "Cupriavidus run short of CO2, even with F2 respiring CO2 back into "
                              "the same store)")
    stores.add_argument("--capacity-loss-tick", type=int, default=30, help="tick it occurs")
    stores.add_argument("--capacity-loss-intensity", choices=("LOW", "MEDIUM", "SEVERE"), default="MEDIUM",
                         help="cut severity")
    stores.add_argument("--capacity-loss-duration", type=int, default=None,
                         help="if given, repairs on its own after this many ticks (by default, it "
                              "never self-repairs - stays broken for the rest of the mission, same "
                              "as BioSim's native behavior)")

    random_faults = parser.add_argument_group(
        "random faults",
        "draws and applies a batch of 3-6 random, distinct faults (see "
        "build_fault_schedule in src/modules/malfunctions.py) on top of any "
        "manual flags above",
    )
    random_faults.add_argument("--random-faults", action="store_true",
                                help="enable a random batch of faults for this run")
    random_faults.add_argument("--random-faults-seed", type=int, default=None,
                                help="seed for the random schedule; omit for a different draw every run")
    random_faults.add_argument("--random-faults-severity", choices=("LOW", "MEDIUM", "SEVERE"), default="MEDIUM",
                                help="scales both duration and intensity of the drawn faults together - "
                                     "LOW: short/mild, MEDIUM: moderate, SEVERE: long/harsh")

    args = parser.parse_args()

    if args.modules:
        requested = args.modules.split(",")
        unknown = [name for name in requested if name not in module_names]
        if unknown:
            parser.error(f"unknown module(s): {', '.join(unknown)}. Available: {', '.join(module_names)}.")
        args.modules = requested

    if args.contaminate:
        targets = args.contaminate.split(",")
        unknown = [name for name in targets if name not in ("f1", "f2")]
        if unknown:
            parser.error(f"--contaminate only accepts f1/f2, got: {', '.join(unknown)}.")
        args.contaminate = targets
    return args


MODULE_NAMES = [CO2Capturer.NAME, FilterCompressor.NAME, CupriavidusFermenter.NAME,
                FusariumFermenter.NAME, BioinkProcessing.NAME, BioinkBlend.NAME, Printer3D.NAME,
                HygieneGreyWater.NAME, CrewWellbeing.NAME, PowerBackup.NAME, PotableWaterBackup.NAME]
args = parse_arguments(MODULE_NAMES)

capturer = CO2Capturer(auto_cleaning=True, max_ticks_without_cleaning=args.clean_every)
# auto_storms=False on purpose: by default FilterCompressor can trigger
# spontaneous dust storms via the global random.random(), unrelated to
# --dust-storm or any seed - that made two runs with the same flags produce
# different results (verified live this session: 17448 vs 17450 kg of food
# across two identical runs). All storms in a simulation.py mission now come
# ONLY from --dust-storm/--random-faults.
compressor = FilterCompressor(auto_maintenance=True, max_ticks_without_maintenance=args.service_every,
                               auto_filter_cleaning=True, max_ticks_without_filter_cleaning=args.filter_clean_every,
                               auto_storms=False)
fermenter = CupriavidusFermenter(ticks_per_batch=args.batch_ticks)
fusarium = FusariumFermenter()
bioink = BioinkProcessing()
blend = BioinkBlend(bioink)
printer = Printer3D(bioink, auto_maintenance=True,
                         max_ticks_without_maintenance=args.nozzle_service_every)
hygiene = HygieneGreyWater()
power_backup = PowerBackup()
water_backup = PotableWaterBackup()
# power_backup/water_backup passed in so CrewWellbeing has a fault-responsive
# fallback for baseline mode - see the class docstring in crew_wellbeing.py.
wellbeing = CrewWellbeing(printer, power_backup, water_backup)
ALL_MODULES = [capturer, compressor, fermenter, fusarium, bioink, blend, printer, hygiene, wellbeing,
               power_backup, water_backup]
MODULES_BY_NAME = {module.NAME: module for module in ALL_MODULES}
# --baseline: only life support (CO2/water), no ISRU food chain - see the
# flag's docstring above. FreezeDried_Food_Injector keeps working the same
# (it's native to the XML, doesn't depend on any Python module in
# ACTIVE_MODULES), so this alone already models "without our system":
# Food_Store only receives the initial level + that fixed drip.
# wellbeing is ALWAYS active (also in baseline): it's exactly the comparison
# we want to see - with the printer never ticking in baseline, its
# attributes stay at their initial values (acceptability=0, total
# production=0), so wellbeing's record_result() reflects the worst case
# on its own, no special-casing needed here. power_backup is ALSO always
# active (also in baseline): it's life-support resilience (power), not part
# of the ISRU food chain that --baseline turns off.
ACTIVE_MODULES = [capturer, compressor, hygiene, wellbeing, power_backup, water_backup] if args.baseline else ALL_MODULES

print("=== MARS TO TABLE: MISSION SIMULATION ===")
if args.baseline:
    print("[BASELINE MODE: no F1->F2->bioink->printer ISRU chain, only imported Earth stock]")
print(f"Mission duration: {args.ticks} ticks ({args.ticks / 24:.1f} Earth days, tickLength=1h)")

sim_id = start_simulation(str(CONFIG_PATH))
print(f"[DEBUG] sim_id: {sim_id}")

selected = [(name, MODULES_BY_NAME[name]) for name in args.modules] if args.modules else None

if selected:
    legend_columns = list(dict.fromkeys(key for _, module in selected for key in module.columns().keys()))
else:
    legend_columns = MISSION_COLUMNS
print_legend(legend_columns)

# Decodes the short names that appear in the "dish" column (see
# window_dish_summary() in printer_3d.py) - only makes sense when that
# column will actually show up in the console table, i.e. in --modules mode
# with printer_3d among the ones selected (mission mode never shows
# per-module columns at all).
if selected and any(name == Printer3D.NAME for name, _ in selected):
    print_section_title("DISH LEGEND (short name -> full name)")
    for short, full in sorted(dish_name_legend().items()):
        print(f"  {short:<10} {full}")
    print("-" * len("DISH LEGEND (short name -> full name)"))

state = read_simulation_state(sim_id)
rows = []
widths = None
food_liof_total = 0.0
food_impr_total = 0.0
co2_vccr_total = 0.0
co2_incinerador_total = 0.0
# Actual Food_Store level at startup (not hardcoded to 10000, so it doesn't
# drift out of sync if the XML changes) - the "Earth reserve" in
# split_reserve().
food_store_initial_level = state["modules"]["Food_Store"]["properties"]["currentLevel"]

# Counts automatic-maintenance events between printed rows instead of
# printing one per event - with a large --print-every, printing every event
# (every ~30 ticks by default) floods the screen between data rows. Only
# printed in --modules mode (live detailed view); in the default mission
# view, this information lives in the final HTML report instead.
maintenance_counts = {"cleaning": 0, "maintenance": 0, "filter_cleaning": 0, "nozzle": 0}

# Time series for ALL modules (not just the ones selected with --modules),
# sampled every --print-every ticks, for the final HTML report - see
# src/html_report.py. Always collected (even in --modules mode, though only
# used if --modules wasn't given) because it's cheap (columns() doesn't
# touch BioSim, it's pure Python state) and keeps the code simple instead of
# having two separate collection paths.
module_series = {module.NAME: [] for module in ALL_MODULES}

# The store leak doesn't belong to any specific module (it can target any
# of REAL_STORES' 8 stores), so its FaultTimer lives here in the driver
# instead of inside a class - see src/modules/malfunctions.py.
leak_timer = FaultTimer()

# Same reason: FreezeDried_Food_Injector has no Python class of its own (no
# module in this project controls it), so it also lives in the driver.
earth_supply_timer = FaultTimer()

# Same reason again: the VCCR (the native, always-open cabin CO2 recycler)
# also has no Python class of its own - not to be confused with
# co2_capturer's own _vccr_fault, which is about martian_CO2_capturer.
life_support_co2_timer = FaultTimer()

# Waste_Incinerator has no Python class of its own (nothing in this project
# calls set_flow on it), so its FaultTimer lives here in the driver, same as
# earth_supply_timer/life_support_co2_timer above.
# Fusarium_Fermenter (F2) is different: it DOES have its own class
# (fusarium_fermenter.py) that calls set_flow every tick, so its FaultTimer
# lives INSIDE that class (see FusariumFermenter._shutdown_fault) -
# triggering it from outside without the class knowing would corrupt the
# module (see the comment in fusarium_fermenter.py.__init__).
incinerator_shutdown_timer = FaultTimer()

# OPTIONAL duration for the capacity loss (by default, without
# --capacity-loss-duration, it never self-repairs - same native behavior it
# already had). Only used if the user asks for a duration.
capacity_loss_timer = FaultTimer()

FERMENTERS_BY_TARGET = {"f1": fermenter, "f2": fusarium}

# --random-faults: catalog/dispatcher from src/modules/malfunctions.py,
# driven from this single-run tick loop. random_fault_timers is deliberately
# separate from the manual-flag timers above (leak_timer etc.) - the two
# mechanisms don't interact, even if a random draw happens to pick the same
# fault type as a manual flag. applied_faults collects EVERY fault actually
# triggered this run (manual flags below AND the random schedule here) for
# the HTML report's "Faults Applied" table - see write_report() at the end.
mods = {"capturer": capturer, "compressor": compressor, "fermenter": fermenter,
        "fusarium": fusarium, "bioink": bioink, "printer": printer}
random_fault_timers = {}
applied_faults = []
random_schedule = []
if args.random_faults:
    rng = random.Random(args.random_faults_seed)
    random_schedule = build_fault_schedule(rng, args.ticks, severity=args.random_faults_severity)
    title = "RANDOM FAULT SCHEDULE"
    print_section_title(title)
    for entry in sorted(random_schedule, key=lambda e: e["tick"]):
        label = FAULT_LABELS.get(entry["type"], entry["type"])
        extra = ", ".join(f"{k}={v}" for k, v in entry.items() if k not in ("type", "tick"))
        print(f"  tick {entry['tick']:<6} {label}" + (f" ({extra})" if extra else ""))
    print("-" * len(title))

# Checked every tick (not just on the rows printed every --print-every, and
# not just in mission mode - mission_row() isn't even called in --modules)
# so a death shows up the exact moment it happens, without depending on it
# coinciding with a printed row.
crew_alive_before, crew_total = crew_alive_count(state)

for t in range(1, args.ticks + 1):
    if args.dust_storm and t == args.storm_tick:
        print(f"      >>> dust storm: triggered at tick {t} (duration={args.storm_duration})")
        compressor.trigger_storm(sim_id, duration=args.storm_duration)
        applied_faults.append({"type": "dust_storm", "tick": t, "duration": args.storm_duration})

    if args.leak_store and t == args.leak_tick:
        print(f"      >>> store leak: triggered on {args.leak_store} at tick {t} "
              f"(duration={args.leak_duration}, intensity={args.leak_intensity})")
        trigger_store_leak(sim_id, args.leak_store, _malf_intensity(args.leak_intensity))
        leak_timer.start(args.leak_duration)
        applied_faults.append({"type": "store_leak", "tick": t, "duration": args.leak_duration,
                                "intensity": _malf_intensity(args.leak_intensity), "store": args.leak_store})
    if leak_timer.tick():
        print(f"      >>> store leak: repaired on {args.leak_store} at tick {t}")
        end_store_fault(sim_id, args.leak_store)

    if args.capacity_loss_store and t == args.capacity_loss_tick:
        print(f"      >>> capacity loss: triggered on {args.capacity_loss_store} at tick {t} "
              f"(intensity={args.capacity_loss_intensity}"
              f"{f', duration={args.capacity_loss_duration}' if args.capacity_loss_duration else ''})")
        trigger_store_capacity_loss(sim_id, args.capacity_loss_store, _malf_intensity(args.capacity_loss_intensity))
        if args.capacity_loss_duration:
            capacity_loss_timer.start(args.capacity_loss_duration)
        applied_faults.append({"type": "store_capacity_loss", "tick": t, "duration": args.capacity_loss_duration,
                                "intensity": _malf_intensity(args.capacity_loss_intensity),
                                "store": args.capacity_loss_store})
    if capacity_loss_timer.tick():
        print(f"      >>> capacity loss: repaired on {args.capacity_loss_store} at tick {t}")
        end_store_fault(sim_id, args.capacity_loss_store)

    if args.contaminate and t == args.contaminate_tick:
        for target in args.contaminate:
            print(f"      >>> culture contamination: triggered on {target} at tick {t}")
            trigger_culture_contamination(FERMENTERS_BY_TARGET[target])
            applied_faults.append({"type": "culture_contamination", "tick": t, "target": target})

    if args.cut_earth_supply and t == args.cut_earth_supply_tick:
        print(f"      >>> earth supply cutoff: triggered at tick {t} "
              f"(duration={args.cut_earth_supply_duration})")
        trigger_earth_supply_cutoff(sim_id)
        earth_supply_timer.start(args.cut_earth_supply_duration)
        applied_faults.append({"type": "earth_supply_cutoff", "tick": t, "duration": args.cut_earth_supply_duration})
    if earth_supply_timer.tick():
        print(f"      >>> earth supply cutoff: repaired at tick {t}")
        end_earth_supply_cutoff(sim_id)

    if args.nozzle_jam and t == args.nozzle_jam_tick:
        print(f"      >>> nozzle jam: triggered at tick {t}"
              + (f" (duration={args.nozzle_jam_duration})" if args.nozzle_jam_duration else ""))
        printer.trigger_nozzle_jam(duration=args.nozzle_jam_duration)
        applied_faults.append({"type": "nozzle_jam", "tick": t, "duration": args.nozzle_jam_duration})

    if args.under_sterilization and t == args.under_sterilization_tick:
        print(f"      >>> under-sterilization: triggered at tick {t} "
              f"(duration={args.under_sterilization_duration})")
        bioink.trigger_under_sterilization(args.under_sterilization_duration)
        applied_faults.append({"type": "under_sterilization", "tick": t,
                                "duration": args.under_sterilization_duration})

    if args.co2_fault and t == args.co2_fault_tick:
        print(f"      >>> co2 capturer fault: triggered at tick {t} "
              f"(duration={args.co2_fault_duration}, intensity={args.co2_fault_intensity})")
        capturer.trigger_fault(sim_id, args.co2_fault_duration, _malf_intensity(args.co2_fault_intensity))
        applied_faults.append({"type": "co2_capturer_fault", "tick": t, "duration": args.co2_fault_duration,
                                "intensity": _malf_intensity(args.co2_fault_intensity)})

    if args.life_support_co2_fault and t == args.life_support_co2_fault_tick:
        print(f"      >>> life support VCCR fault: triggered at tick {t} "
              f"(duration={args.life_support_co2_fault_duration}, "
              f"intensity={args.life_support_co2_fault_intensity})")
        trigger_life_support_vccr_fault(sim_id, _malf_intensity(args.life_support_co2_fault_intensity))
        life_support_co2_timer.start(args.life_support_co2_fault_duration)
        applied_faults.append({"type": "life_support_vccr_fault", "tick": t,
                                "duration": args.life_support_co2_fault_duration,
                                "intensity": _malf_intensity(args.life_support_co2_fault_intensity)})
    if life_support_co2_timer.tick():
        print(f"      >>> life support VCCR fault: repaired at tick {t}")
        end_life_support_vccr_fault(sim_id)

    if args.fusarium_shutdown and t == args.fusarium_shutdown_tick:
        print(f"      >>> fusarium shutdown: triggered at tick {t} "
              f"(duration={args.fusarium_shutdown_duration}, intensity={args.fusarium_shutdown_intensity})")
        # Unlike earth-supply/leak/life-support-co2 (no Python class of
        # their own), Fusarium_Fermenter DOES have one - fusarium.py - and
        # its apply() needs to know it's down so it doesn't call set_flow
        # meanwhile (see FusariumFermenter._shutdown_fault). That's why it's
        # triggered through the object, not a loose FaultTimer here in the
        # driver like the others.
        fusarium.trigger_shutdown(sim_id, args.fusarium_shutdown_duration,
                                   _malf_intensity(args.fusarium_shutdown_intensity))
        applied_faults.append({"type": "fusarium_shutdown", "tick": t,
                                "duration": args.fusarium_shutdown_duration,
                                "intensity": _malf_intensity(args.fusarium_shutdown_intensity)})

    if args.incinerator_shutdown and t == args.incinerator_shutdown_tick:
        print(f"      >>> incinerator shutdown: triggered at tick {t} "
              f"(duration={args.incinerator_shutdown_duration}, intensity={args.incinerator_shutdown_intensity})")
        trigger_incinerator_shutdown(sim_id, _malf_intensity(args.incinerator_shutdown_intensity))
        incinerator_shutdown_timer.start(args.incinerator_shutdown_duration)
        applied_faults.append({"type": "incinerator_shutdown", "tick": t,
                                "duration": args.incinerator_shutdown_duration,
                                "intensity": _malf_intensity(args.incinerator_shutdown_intensity)})
    if incinerator_shutdown_timer.tick():
        print(f"      >>> incinerator shutdown: repaired at tick {t}")
        end_incinerator_shutdown(sim_id)

    for entry in random_schedule:
        if entry["tick"] == t:
            label = FAULT_LABELS.get(entry["type"], entry["type"])
            extra = ", ".join(f"{k}={v}" for k, v in entry.items() if k not in ("type", "tick"))
            print(f"      >>> {label}: triggered at tick {t}" + (f" ({extra})" if extra else ""))
            dispatch_scheduled_fault(sim_id, entry, mods, FERMENTERS_BY_TARGET, random_fault_timers)
            applied_faults.append(entry)
    for key in [k for k, (timer, _, _) in random_fault_timers.items() if timer.tick()]:
        _, end_fn, entry = random_fault_timers.pop(key)
        end_fn()
        print(f"      >>> {FAULT_LABELS.get(entry['type'], entry['type'])}: repaired at tick {t}")

    cleaning_before = capturer.ticks_since_cleaning
    maintenance_before = compressor.ticks_since_maintenance
    filter_cleaning_before = compressor.ticks_since_filter_cleaning
    nozzle_before = printer.ticks_since_maintenance
    for module in ACTIVE_MODULES:
        module.apply(sim_id, state)
    if cleaning_before >= args.clean_every:
        maintenance_counts["cleaning"] += 1
    if maintenance_before >= args.service_every:
        maintenance_counts["maintenance"] += 1
    if filter_cleaning_before >= args.filter_clean_every:
        maintenance_counts["filter_cleaning"] += 1
    # nozzle_before >= threshold no longer implies a real repair happened
    # this tick - a jam (--nozzle-jam without --nozzle-jam-duration, or with
    # a duration that hasn't expired yet) SUSPENDS the routine trigger (see
    # trigger_nozzle_jam in printer_3d.py), so the threshold can be met tick
    # after tick without anything happening. Checking instead that the
    # counter actually dropped relative to the start of the tick catches a
    # real repair via any of its three paths (routine, its own duration, or
    # a manual call) - CAUTION: a routine repair inside apply() leaves it at
    # 1 (the reset to 0 happens BEFORE that same tick's unconditional
    # increment), not at 0 like the duration/manual path (which happens
    # AFTER) - that's why it compares "dropped" instead of "equals 0", which
    # would miss the routine case.
    if printer.ticks_since_maintenance < nozzle_before:
        maintenance_counts["nozzle"] += 1

    advance_tick(sim_id)
    state = read_simulation_state(sim_id)

    crew_alive_now, crew_total = crew_alive_count(state)
    if crew_alive_now < crew_alive_before:
        print(f"      >>> CREW MEMBER(S) DIED at tick {t}: "
              f"{crew_alive_now}/{crew_total} alive (before {crew_alive_before}/{crew_total})")
    crew_alive_before = crew_alive_now

    for module in ACTIVE_MODULES:
        module.record_result(state)

    print_this_tick = t % args.print_every == 0 or t == args.ticks

    if selected:
        if widths is None:
            widths = print_module_header(selected)
        if print_this_tick:
            print_module_row(t, selected, widths)

        if print_this_tick and any(maintenance_counts.values()):
            events = []
            if maintenance_counts["cleaning"]:
                events.append(f"CO2 capturer cleaned x{maintenance_counts['cleaning']}")
            if maintenance_counts["maintenance"]:
                events.append(f"compressor serviced x{maintenance_counts['maintenance']}")
            if maintenance_counts["filter_cleaning"]:
                events.append(f"filter-compressor's filter cleaned x{maintenance_counts['filter_cleaning']}")
            if maintenance_counts["nozzle"]:
                events.append(f"3D printer nozzle serviced x{maintenance_counts['nozzle']}")
            print(f"      >>> since last report: {', '.join(events)}")
            maintenance_counts = {k: 0 for k in maintenance_counts}
    else:
        row = mission_row(t, state)
        # food_liof/food_impr arrive as this tick's instantaneous flow;
        # they're turned here into a running total since mission start
        # before saving/printing the row (see the CUMULATIVE_COLUMNS
        # comment in src/reporting.py). food_consumed, by contrast, ALREADY
        # arrives accumulated from BioSim (see mission_row's comment in
        # reporting.py) - nothing to add here, it's saved as-is.
        food_liof_total += row["food_liof"]
        food_impr_total += row["food_impr"]
        row["food_liof"] = food_liof_total
        row["food_impr"] = food_impr_total
        row["food_earth"], row["food_prod"] = split_reserve(
            food_store_initial_level, food_liof_total, food_impr_total, row["food"])
        # co2_vccr/co2_incinerador: same accumulation pattern as food_liof/
        # food_impr above - see mission_row's comment in src/reporting.py
        # (only needed for success_metrics(), not printed in the mission
        # table).
        co2_vccr_total += row["co2_vccr"]
        co2_incinerador_total += row["co2_incinerador"]
        row["co2_vccr"] = co2_vccr_total
        row["co2_incinerador"] = co2_incinerador_total
        rows.append(row)

        if widths is None:
            widths = print_header(MISSION_COLUMNS, groups=MISSION_COLUMN_GROUPS)
        if print_this_tick:
            print_row(row, widths, groups=MISSION_COLUMN_GROUPS)

    if print_this_tick:
        # CAUTION order: columns() first, reset_window() after - the other
        # way around (as it was before), module_series (the source for the
        # HTML report's per-module tables) read columns() already reset, so
        # "prod"/"reject"/"dish" always came out empty/0 in the HTML even
        # though the console (print_module_row, which calls columns()
        # before the reset) showed them correctly.
        for module in ALL_MODULES:
            module_series[module.NAME].append({"tick": t, **module.columns()})
        printer.reset_window()

if not selected:
    wellbeing_risk = wellbeing.risk
    last = rows[-1]
    print(f"Crew: {last['crew']} alive")
    print(f"Food: {last['food']:.1f} kg  (Earth reserve: {last['food_earth']:.1f}, "
          f"produced: {last['food_prod']:.1f})")
    print(f"Wellbeing risk (CrewWellbeing): {wellbeing_risk:.1f}%")

    metrics = success_metrics(module_series, rows)
    print_section_title("SUCCESS CRITERIA (ISRU chain)")
    for label, key, unit in [
        ("CO2->food conversion efficiency", "co2_conversion_efficiency", "kg bioink / mol CO2"),
        ("Energy autonomy (martian CO2/energy)", "martian_energy", "mol CO2 / Wh"),
        ("CO2 cycle closure ratio (F1<->F2)", "co2_cycle", "%"),
    ]:
        value = metrics[key]
        if value is None:
            print(f"  {label:<44} n/a (0 in --baseline, the ISRU chain doesn't run)")
        elif unit == "%":
            print(f"  {label:<44} {value * 100:.1f}%")
        else:
            print(f"  {label:<44} {value:.4f} {unit}")
    if metrics["co2_efficiency_diverging"]:
        print("  /!\\ CO2->food efficiency is rising recently while bioink output is "
              "falling - a suppressed CO2 source is shrinking the ratio's denominator, "
              "not real gains. Read it alongside absolute food totals, not instead of them.")

    meta = {"ticks": args.ticks, "dias": f"{args.ticks / 24:.1f}", "baseline": args.baseline}
    write_report(args.report, meta, rows, module_series,
                 extra_legends={Printer3D.NAME: dish_name_legend()},
                 fault_schedule=applied_faults)
    print(f"Full report (tables + trend charts): {args.report}")

print(f"Simulation finished: {args.ticks} ticks.")
