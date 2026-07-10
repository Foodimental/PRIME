# simulation.py
# General driver for the Mars-to-Table simulation: starts the simulation and
# applies, tick by tick, the active control modules (src/modulos/). To add a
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
from pathlib import Path

from src.biosim_client import start_simulation, advance_tick, read_simulation_state
from src.modulos.co2_capturer import CO2Capturer
from src.modulos.filter_compressor import FilterCompressor
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter
from src.modulos.fusarium_fermenter import FusariumFermenter
from src.modulos.procesado_biotinta import ProcesadoBiotinta
from src.modulos.mezcla_biotinta import MezclaBiotinta
from src.modulos.impresora_3d import Impresora3D
from src.modulos.higiene_grey_water import HigieneGreyWater
from src.reporting import (
    MISSION_COLUMNS, mission_row, print_mission_summary,
    print_header, print_row, print_module_header, print_module_row,
)

CONFIG_PATH = Path(__file__).resolve().parent / "configuration" / "prime_simulation.biosim"


def parse_arguments(module_names):
    parser = argparse.ArgumentParser(description="General driver for the Mars-to-Table simulation.")
    parser.add_argument("--ticks", type=int, default=80, help="Number of ticks to simulate (default: 80).")
    parser.add_argument("--modules", type=str, default=None,
                         help="Comma-separated module names to report instead of the mission overview "
                              f"(combines them into one table). Available: {', '.join(module_names)}.")
    parser.add_argument("--clean-every", type=int, default=30,
                         help="Ticks of use between automatic filter cleanings on the CO2 capturer (default: 30).")
    parser.add_argument("--service-every", type=int, default=30,
                         help="Ticks of use between automatic maintenance on the filter-compressor's compressor (default: 30).")
    parser.add_argument("--filter-clean-every", type=int, default=30,
                         help="Ticks of use between automatic cleanings on the filter-compressor's filter (default: 30).")
    parser.add_argument("--batch-ticks", type=int, default=72,
                         help="Ticks per Cupriavidus fermenter batch before harvest (default: 72, ~3 days).")
    parser.add_argument("--boquilla-service-every", type=int, default=20,
                         help="Active ticks between automatic nozzle maintenance on the 3D printer "
                              "(default: 20 - degradation is ~0.02/active tick, so this stays well "
                              "clear of CONTINGENCY_EFFICIENCY_THRESHOLD). Without this, the nozzle "
                              "only ever degrades and the printer gets stuck in contingencia mode "
                              "permanently.")
    # Injecting faults on a specific tick (see src/modulos/malfunctions.py).
    # More get added here as more modules/faults need to be triggered by hand.
    parser.add_argument("--dust-storm", action="store_true",
                         help="Triggers a Martian dust storm over the filter-compressor during the simulation.")
    parser.add_argument("--storm-tick", type=int, default=30,
                         help="Tick at which the storm starts if --dust-storm is passed (default: 30).")
    parser.add_argument("--storm-duration", type=int, default=10,
                         help="Storm duration in ticks if --dust-storm is passed (default: 10).")
    args = parser.parse_args()

    if args.modules:
        requested = args.modules.split(",")
        unknown = [name for name in requested if name not in module_names]
        if unknown:
            parser.error(f"unknown module(s): {', '.join(unknown)}. Available: {', '.join(module_names)}.")
        args.modules = requested
    return args


MODULE_NAMES = [CO2Capturer.NAME, FilterCompressor.NAME, CupriavidusFermenter.NAME,
                FusariumFermenter.NAME, ProcesadoBiotinta.NAME, MezclaBiotinta.NAME, Impresora3D.NAME,
                HigieneGreyWater.NAME]
args = parse_arguments(MODULE_NAMES)

capturer = CO2Capturer(auto_cleaning=True, max_ticks_without_cleaning=args.clean_every)
compressor = FilterCompressor(auto_maintenance=True, max_ticks_without_maintenance=args.service_every,
                               auto_filter_cleaning=True, max_ticks_without_filter_cleaning=args.filter_clean_every)
fermenter = CupriavidusFermenter(ticks_per_batch=args.batch_ticks)
fusarium = FusariumFermenter()
biotinta = ProcesadoBiotinta()
mezcla = MezclaBiotinta(biotinta)
impresora = Impresora3D(biotinta, auto_mantenimiento=True,
                         max_ticks_without_mantenimiento=args.boquilla_service_every)
higiene = HigieneGreyWater()
ACTIVE_MODULES = [capturer, compressor, fermenter, fusarium, biotinta, mezcla, impresora, higiene]
MODULES_BY_NAME = {module.NAME: module for module in ACTIVE_MODULES}

sim_id = start_simulation(str(CONFIG_PATH))
print(f"Simulation started: sim_id={sim_id}")

selected = [(name, MODULES_BY_NAME[name]) for name in args.modules] if args.modules else None

state = read_simulation_state(sim_id)
rows = []
widths = None

for t in range(1, args.ticks + 1):
    if args.dust_storm and t == args.storm_tick:
        print(f"      >>> dust storm: triggered at tick {t} (duration={args.storm_duration})")
        compressor.trigger_storm(sim_id, duration=args.storm_duration)

    cleaning_before = capturer.ticks_since_cleaning
    maintenance_before = compressor.ticks_since_maintenance
    filter_cleaning_before = compressor.ticks_since_filter_cleaning
    boquilla_before = impresora.ticks_desde_mantenimiento
    for module in ACTIVE_MODULES:
        module.apply(sim_id, state)
    if cleaning_before >= args.clean_every:
        print(f"      >>> CO2 capturer filter cleaned automatically after {cleaning_before} ticks of use")
    if maintenance_before >= args.service_every:
        print(f"      >>> filter-compressor's compressor serviced automatically after {maintenance_before} ticks of use")
    if filter_cleaning_before >= args.filter_clean_every:
        print(f"      >>> filter-compressor's filter cleaned automatically after {filter_cleaning_before} ticks of use")
    if boquilla_before >= args.boquilla_service_every:
        print(f"      >>> 3D printer nozzle serviced automatically after {boquilla_before} active ticks of use")

    advance_tick(sim_id)
    state = read_simulation_state(sim_id)

    for module in ACTIVE_MODULES:
        module.record_result(state)

    if selected:
        if widths is None:
            widths = print_module_header(selected)
        print_module_row(t, selected, widths)
    else:
        row = mission_row(t, state)
        if widths is None:
            widths = print_header(MISSION_COLUMNS)
        print_row(row, widths)
        rows.append(row)

if not selected:
    print_mission_summary(rows)

print(f"Simulation finished: {args.ticks} ticks.")
