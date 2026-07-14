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
    MISSION_COLUMNS, MISSION_COLUMN_GROUPS, mission_row, print_mission_summary,
    print_header, print_row, print_module_header, print_module_row, print_legend, split_reserve,
    autosuficiencia_stats, format_ritmo_reciente,
)

CONFIG_PATH = Path(__file__).resolve().parent / "configuration" / "prime_simulation.biosim"


def parse_arguments(module_names):
    parser = argparse.ArgumentParser(description="General driver for the Mars-to-Table simulation.")
    parser.add_argument("--ticks", type=int, default=80, help="Number of ticks to simulate (default: 80).")
    parser.add_argument("--print-every", type=int, default=500,
                         help="Print a row every N ticks instead of every tick, plus always the last "
                              "(default: 500). The mission summary at the end still uses every tick's "
                              "data regardless of this.")
    parser.add_argument("--modules", type=str, default=None,
                         help="Comma-separated module names to report instead of the mission overview "
                              f"(combines them into one table). Available: {', '.join(module_names)}.")
    parser.add_argument("--clean-every", type=int, default=30,
                         help="Ticks of use between automatic filter cleanings on the CO2 capturer (default: 30).")
    parser.add_argument("--service-every", type=int, default=30,
                         help="Ticks of use between automatic maintenance on the filter-compressor's compressor (default: 30).")
    parser.add_argument("--filter-clean-every", type=int, default=30,
                         help="Ticks of use between automatic cleanings on the filter-compressor's filter (default: 30).")
    parser.add_argument("--batch-ticks", type=int, default=24,
                         help="Ticks per Cupriavidus fermenter batch before harvest (default: 24, ~1 day). "
                              "Cosechas mas cortas y frecuentes mantienen Biomasa_Fusarium_Store por encima "
                              "del umbral de pausa del centrifugado mas tiempo, en vez de alternar entre "
                              "atracon (tras cada cosecha grande) y hambruna (los ~2 dias siguientes) - "
                              "medido en esta sesion: con 72 ticks la cadena F1->F2->biotinta->impresora "
                              "pasaba ~58% del tiempo en pausa (produced_rate ~0.46/tick); con 24 ticks baja "
                              "a ~42% en pausa y produced_rate sube a ~0.8/tick, superando el consumo real "
                              "de la tripulacion (~0.66/tick con los 15 vivos) en vez de quedarse por debajo.")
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
    parser.add_argument("--baseline", action="store_true",
                         help="Comparison mode: disables the ISRU food chain (F1/F2/biotinta/impresora) "
                              "entirely - life support (CO2 capturer, filter-compressor, higiene) keeps "
                              "running, but food comes ONLY from the pre-positioned Food_Store initial "
                              "level + Comida_Liofilizada_Injector's fixed drip (both already in the XML, "
                              "native/unaffected by which Python modules run). Models a 'traditional' "
                              "Mars mission with no in-situ production, for comparing against the full "
                              "system's self-sufficiency numbers.")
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
ALL_MODULES = [capturer, compressor, fermenter, fusarium, biotinta, mezcla, impresora, higiene]
MODULES_BY_NAME = {module.NAME: module for module in ALL_MODULES}
# --baseline: solo soporte vital (CO2/agua), sin la cadena ISRU de comida -
# ver el docstring del flag arriba. Comida_Liofilizada_Injector sigue
# funcionando igual (es nativo del XML, no depende de ningun modulo Python
# de ACTIVE_MODULES), asi que esto por si solo ya modela "sin nuestro
# sistema": Food_Store solo recibe el nivel inicial + ese goteo fijo.
ACTIVE_MODULES = [capturer, compressor, higiene] if args.baseline else ALL_MODULES

print("=== MARS TO TABLE: SIMULACION DE MISION ===")
if args.baseline:
    print("[MODO BASELINE: sin cadena ISRU F1->F2->biotinta->impresora, solo stock importado de la Tierra]")
print(f"Duracion mision: {args.ticks} ticks ({args.ticks / 24:.1f} dias terrestres, tickLength=1h)")

sim_id = start_simulation(str(CONFIG_PATH))
print(f"[DEBUG] sim_id: {sim_id}")

selected = [(name, MODULES_BY_NAME[name]) for name in args.modules] if args.modules else None

if selected:
    legend_columns = list(dict.fromkeys(key for _, module in selected for key in module.columns().keys()))
else:
    legend_columns = MISSION_COLUMNS
print_legend(legend_columns)

state = read_simulation_state(sim_id)
rows = []
widths = None
food_liof_total = 0.0
food_impr_total = 0.0
last_print_tick = 0
# Nivel real de Food_Store al arrancar (no hardcodeado a 10000, para no
# desincronizarse si el XML cambia) - "reserva Tierra" en split_reserve().
food_store_initial_level = state["modules"]["Food_Store"]["properties"]["currentLevel"]

# Cuenta eventos de mantenimiento automatico entre filas impresas en vez de
# imprimir uno por evento - con --print-every grande, imprimir cada evento
# (cada ~30 ticks por defecto) inunda la pantalla entre filas de datos.
maintenance_counts = {"cleaning": 0, "maintenance": 0, "filter_cleaning": 0, "boquilla": 0}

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
        maintenance_counts["cleaning"] += 1
    if maintenance_before >= args.service_every:
        maintenance_counts["maintenance"] += 1
    if filter_cleaning_before >= args.filter_clean_every:
        maintenance_counts["filter_cleaning"] += 1
    if boquilla_before >= args.boquilla_service_every:
        maintenance_counts["boquilla"] += 1

    advance_tick(sim_id)
    state = read_simulation_state(sim_id)

    for module in ACTIVE_MODULES:
        module.record_result(state)

    print_this_tick = t % args.print_every == 0 or t == args.ticks

    if selected:
        if widths is None:
            widths = print_module_header(selected)
        if print_this_tick:
            print_module_row(t, selected, widths)
    else:
        row = mission_row(t, state)
        # food_liof/food_impr llegan como flujo instantaneo de este tick;
        # se convierten aqui en acumulado desde el inicio de la mision antes
        # de guardar/imprimir la fila (ver comentario de CUMULATIVE_COLUMNS
        # en src/reporting.py). food_consumido, en cambio, YA llega acumulado
        # desde BioSim (ver el comentario de mission_row en reporting.py) -
        # nada que sumar aqui, solo se guarda tal cual.
        food_liof_total += row["food_liof"]
        food_impr_total += row["food_impr"]
        row["food_liof"] = food_liof_total
        row["food_impr"] = food_impr_total
        row["food_tierra"], row["food_prod"] = split_reserve(
            food_store_initial_level, food_liof_total, food_impr_total, row["food"])
        if widths is None:
            widths = print_header(MISSION_COLUMNS, groups=MISSION_COLUMN_GROUPS)
        if print_this_tick:
            print_row(row, widths, groups=MISSION_COLUMN_GROUPS)
        rows.append(row)

    if print_this_tick and any(maintenance_counts.values()):
        events = []
        if maintenance_counts["cleaning"]:
            events.append(f"CO2 capturer cleaned x{maintenance_counts['cleaning']}")
        if maintenance_counts["maintenance"]:
            events.append(f"compressor serviced x{maintenance_counts['maintenance']}")
        if maintenance_counts["filter_cleaning"]:
            events.append(f"filter-compressor's filter cleaned x{maintenance_counts['filter_cleaning']}")
        if maintenance_counts["boquilla"]:
            events.append(f"3D printer nozzle serviced x{maintenance_counts['boquilla']}")
        print(f"      >>> since last report: {', '.join(events)}")
        maintenance_counts = {k: 0 for k in maintenance_counts}

    if not selected and print_this_tick:
        # Ritmo de este intervalo (desde el ultimo print, no acumulado desde
        # el inicio) - la misma metrica que print_mission_summary() calcula
        # al final, pero aqui con window=intervalo para ver la tendencia
        # tick a tick durante la mision, no solo al terminar.
        print(format_ritmo_reciente(autosuficiencia_stats(rows, window=t - last_print_tick), t - last_print_tick))
        last_print_tick = t

if not selected:
    print_mission_summary(rows)

print(f"Simulation finished: {args.ticks} ticks.")
