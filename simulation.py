# simulation.py
# General driver for the Mars-to-Table simulation: starts the simulation and
# applies, tick by tick, the active control modules (src/modulos/). To add a
# new module, instantiate it and add it to ACTIVE_MODULES - it must expose
# apply(sim_id, state), record_result(state) and __repr__, same as
# CO2Capturer/FilterCompressor.
# Run: python3 simulation.py
# Requires the BioSim server to be up (docker compose up in /srv/bioinformatica/nasa/biosim).
import argparse
from pathlib import Path

from src.biosim_client import start_simulation, advance_tick, read_simulation_state
from src.modulos.co2_capturer import CO2Capturer
from src.modulos.filter_compressor import FilterCompressor
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter

CONFIG_PATH = Path(__file__).resolve().parent / "configuration" / "prime_simulation.biosim"


def parse_arguments():
    parser = argparse.ArgumentParser(description="General driver for the Mars-to-Table simulation.")
    parser.add_argument("--ticks", type=int, default=80, help="Number of ticks to simulate (default: 80).")
    parser.add_argument("--clean-every", type=int, default=30,
                         help="Ticks of use between automatic filter cleanings on the CO2 capturer (default: 30).")
    parser.add_argument("--service-every", type=int, default=30,
                         help="Ticks of use between automatic maintenance on the filter-compressor's compressor (default: 30).")
    parser.add_argument("--filter-clean-every", type=int, default=30,
                         help="Ticks of use between automatic cleanings on the filter-compressor's filter (default: 30).")
    parser.add_argument("--batch-ticks", type=int, default=72,
                         help="Ticks per Cupriavidus fermenter batch before harvest (default: 72, ~3 days).")
    # Injecting faults on a specific tick (see src/modulos/malfunctions.py).
    # More get added here as more modules/faults need to be triggered by hand.
    parser.add_argument("--dust-storm", action="store_true",
                         help="Triggers a Martian dust storm over the filter-compressor during the simulation.")
    parser.add_argument("--storm-tick", type=int, default=30,
                         help="Tick at which the storm starts if --dust-storm is passed (default: 30).")
    parser.add_argument("--storm-duration", type=int, default=10,
                         help="Storm duration in ticks if --dust-storm is passed (default: 10).")
    return parser.parse_args()


args = parse_arguments()

capturer = CO2Capturer(auto_cleaning=True, max_ticks_without_cleaning=args.clean_every)
compressor = FilterCompressor(auto_maintenance=True, max_ticks_without_maintenance=args.service_every,
                               auto_filter_cleaning=True, max_ticks_without_filter_cleaning=args.filter_clean_every)
fermenter = CupriavidusFermenter(ticks_per_batch=args.batch_ticks)
ACTIVE_MODULES = [capturer, compressor, fermenter]

sim_id = start_simulation(str(CONFIG_PATH))
print(f"Simulation started: sim_id={sim_id}")

state = read_simulation_state(sim_id)

for t in range(1, args.ticks + 1):
    if args.dust_storm and t == args.storm_tick:
        print(f"      >>> dust storm: triggered at tick {t} (duration={args.storm_duration})")
        compressor.trigger_storm(sim_id, duration=args.storm_duration)

    cleaning_before = capturer.ticks_since_cleaning
    maintenance_before = compressor.ticks_since_maintenance
    filter_cleaning_before = compressor.ticks_since_filter_cleaning
    for module in ACTIVE_MODULES:
        module.apply(sim_id, state)
    if cleaning_before >= args.clean_every:
        print(f"      >>> CO2 capturer filter cleaned automatically after {cleaning_before} ticks of use")
    if maintenance_before >= args.service_every:
        print(f"      >>> filter-compressor's compressor serviced automatically after {maintenance_before} ticks of use")
    if filter_cleaning_before >= args.filter_clean_every:
        print(f"      >>> filter-compressor's filter cleaned automatically after {filter_cleaning_before} ticks of use")

    advance_tick(sim_id)
    state = read_simulation_state(sim_id)

    for module in ACTIVE_MODULES:
        module.record_result(state)

    # generic per-tick line: each module decides what to show about itself
    # (via __repr__), this driver doesn't know its fields.
    modules_state = " | ".join(repr(module) for module in ACTIVE_MODULES)
    print(f"tick {t:>4}  {modules_state}")

print(f"Simulation finished: {args.ticks} ticks.")
