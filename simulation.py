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
from src.modulos.impresora_3d import Impresora3D, dish_name_legend
from src.modulos.higiene_grey_water import HigieneGreyWater
from src.modulos.bienestar_tripulacion import BienestarTripulacion
from src.modulos.power_backup import PowerBackup
from src.modulos.potable_water_backup import PotableWaterBackup
from src.modulos.malfunctions import (
    FaultTimer, trigger_store_leak, trigger_store_capacity_loss,
    end_store_fault, trigger_culture_contamination, REAL_STORES,
    trigger_earth_supply_cutoff, end_earth_supply_cutoff,
    trigger_life_support_vccr_fault, end_life_support_vccr_fault,
    trigger_incinerator_shutdown, end_incinerator_shutdown,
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

    sim = parser.add_argument_group("simulacion y reporte")
    sim.add_argument("--ticks", type=int, default=80, help="numero de ticks a simular")
    sim.add_argument("--print-every", type=int, default=500,
                      help="imprime una fila cada N ticks (mas siempre la ultima); "
                           "el resumen final usa todos los ticks igualmente")
    sim.add_argument("--modules", type=str, default=None,
                      help="lista separada por comas: muestra la tabla detallada de esos modulos "
                           f"en vez del resumen de mision. Disponibles: {', '.join(module_names)}")
    sim.add_argument("--report", type=str, default="reports/reporte_mision.html",
                      help="ruta del informe HTML final (con graficas, carpeta creada si no existe); "
                           "se omite en modo --modules")
    sim.add_argument("--baseline", action="store_true",
                      help="desactiva la cadena ISRU de comida (F1/F2/biotinta/impresora); solo queda "
                           "el soporte vital + la comida pre-posicionada del XML, para comparar "
                           "autosuficiencia con vs. sin el sistema")

    maint = parser.add_argument_group("mantenimiento automatico", "cada N ticks de uso, el propio "
                                       "modulo se auto-repara solo (sin intervencion manual)")
    maint.add_argument("--clean-every", type=int, default=30,
                        help="ticks entre limpiezas automaticas del filtro del captador de CO2")
    maint.add_argument("--service-every", type=int, default=30,
                        help="ticks entre mantenimientos automaticos del compresor")
    maint.add_argument("--filter-clean-every", type=int, default=30,
                        help="ticks entre limpiezas automaticas del filtro del compresor")
    maint.add_argument("--boquilla-service-every", type=int, default=20,
                        help="ticks activos entre mantenimientos automaticos de la boquilla de la "
                             "impresora 3D (sin esto, se degrada sin fin y queda en contingencia)")
    maint.add_argument("--batch-ticks", type=int, default=24,
                        help="ticks por lote del fermentador Cupriavidus antes de cosechar (~1 dia); "
                             "lotes mas cortos evitan el ciclo atracon/hambruna de F2 rio abajo")

    # --- fallos: uno por cada tipo, mismo patron de trio de flags:
    # --<fallo> lo activa, --<fallo>-tick cuando dispara, --<fallo>-duration/
    # -intensity como se comporta mientras esta activo. Todos via BioSim
    # nativo o mutacion directa de estado Python - ver src/modulos/malfunctions.py.
    storm = parser.add_argument_group("fallo: tormenta de polvo (compresor)")
    storm.add_argument("--dust-storm", action="store_true",
                        help="tormenta marciana sobre el filtro-compresor: corta TODOS sus flujos de "
                             "golpe mientras dura (todo o nada, no graduado)")
    storm.add_argument("--storm-tick", type=int, default=30, help="tick en que empieza la tormenta")
    storm.add_argument("--storm-duration", type=int, default=10, help="duracion de la tormenta en ticks")

    co2f = parser.add_argument_group("fallo: captador de CO2 marciano (VCCR)")
    co2f.add_argument("--co2-fault", action="store_true",
                       help="degradacion SOSTENIDA y GRADUADA de eficiencia (0.75/0.25/0.0 para "
                            "LOW/MEDIUM/SEVERE) - a diferencia de la tormenta, no corta el flujo de golpe")
    co2f.add_argument("--co2-fault-tick", type=int, default=30, help="tick en que empieza el fallo")
    co2f.add_argument("--co2-fault-duration", type=int, default=50,
                       help="ticks que dura antes de autorepararse")
    co2f.add_argument("--co2-fault-intensity", choices=("LOW", "MEDIUM", "SEVERE"), default="MEDIUM",
                       help="severidad del fallo")

    ls_vccr = parser.add_argument_group(
        "fallo: VCCR de soporte vital (reciclador de CO2 de cabina)",
        "El VCCR nativo que recicla el CO2 exhalado por la tripulacion hacia CO2_Store "
        "(hasta 15000/tick) - DISTINTO de --co2-fault (que ataca captador_CO2_marciano, la via "
        "ISRU marciana). CO2_Store tiene 4 fuentes en total (este VCCR, el compresor de "
        "--dust-storm, la respiracion de F2/Fusarium y el incinerador - ver --fusarium-shutdown/ "
        "--incinerator-shutdown mas abajo); cortar solo una nunca basta para que F1 note falta "
        "de CO2, porque las demas la cubren de sobra - verificado en vivo esta sesion. Para "
        "amenazar la comida via CO2 de forma fiable, usa --capacity-loss-store CO2_Store en vez "
        "de intentar cortar fuentes de inflow.",
    )
    ls_vccr.add_argument("--life-support-co2-fault", action="store_true",
                          help="misma degradacion graduada 0.75/0.25/0.0 que --co2-fault, pero sobre "
                               "el reciclador de CO2 de cabina")
    ls_vccr.add_argument("--life-support-co2-fault-tick", type=int, default=30,
                          help="tick en que empieza el fallo")
    ls_vccr.add_argument("--life-support-co2-fault-duration", type=int, default=50,
                          help="ticks que dura antes de autorepararse")
    ls_vccr.add_argument("--life-support-co2-fault-intensity", choices=("LOW", "MEDIUM", "SEVERE"),
                          default="MEDIUM", help="severidad del fallo")

    fus_shut = parser.add_argument_group(
        "fallo: parada de Fermentador_Fusarium (F2)",
        "Injector generico - la averia le para TODOS los flujos a la vez (biomasa, O2, agua "
        "gris, residuo solido Y su CO2Producer), no solo la respiracion de CO2. F2 deja de "
        "fermentar del todo mientras dura, no es un fallo quirurgico solo sobre el CO2.",
    )
    fus_shut.add_argument("--fusarium-shutdown", action="store_true",
                           help="para Fermentador_Fusarium por completo (todo o nada, como --dust-storm)")
    fus_shut.add_argument("--fusarium-shutdown-tick", type=int, default=30, help="tick en que ocurre")
    fus_shut.add_argument("--fusarium-shutdown-duration", type=int, default=50,
                           help="ticks que dura antes de autorepararse")
    fus_shut.add_argument("--fusarium-shutdown-intensity", choices=("LOW", "MEDIUM", "SEVERE"),
                           default="SEVERE", help="severidad del fallo")

    inc_shut = parser.add_argument_group(
        "fallo: parada del incinerador de residuos",
        "Su aporte a CO2_Store es minusculo a proposito (~0.0145-0.02/tick medido) - por si solo "
        "este fallo no cambia nada observable, solo importa combinado con los otros tres.",
    )
    inc_shut.add_argument("--incinerator-shutdown", action="store_true",
                           help="para Incinerador_Residuos por completo")
    inc_shut.add_argument("--incinerator-shutdown-tick", type=int, default=30, help="tick en que ocurre")
    inc_shut.add_argument("--incinerator-shutdown-duration", type=int, default=50,
                           help="ticks que dura antes de autorepararse")
    inc_shut.add_argument("--incinerator-shutdown-intensity", choices=("LOW", "MEDIUM", "SEVERE"),
                           default="SEVERE", help="severidad del fallo")

    ster = parser.add_argument_group("fallo: esterilizacion (procesado de biotinta)")
    ster.add_argument("--under-sterilization", action="store_true",
                       help="pone un techo a la viscosidad durante una ventana de ticks - degrada "
                            "la calidad de los lotes y, rio abajo, sube el rechazo de platos")
    ster.add_argument("--under-sterilization-tick", type=int, default=30, help="tick en que empieza")
    ster.add_argument("--under-sterilization-duration", type=int, default=50,
                       help="ticks que dura el techo antes de levantarse solo")

    nozzle = parser.add_argument_group("fallo: atasco de boquilla (impresora 3D)")
    nozzle.add_argument("--nozzle-jam", action="store_true",
                         help="caida instantanea de eficiencia (a diferencia del desgaste gradual por "
                              "plato) - fuerza contingencia de inmediato y SUSPENDE el mantenimiento "
                              "automatico rutinario mientras dure (si no, se repararia solo en <=20 "
                              "ticks sin importar --nozzle-jam-duration)")
    nozzle.add_argument("--nozzle-jam-tick", type=int, default=30, help="tick en que se atasca")
    nozzle.add_argument("--nozzle-jam-duration", type=int, default=None,
                         help="ticks que dura el atasco antes de repararse solo; sin este flag, el "
                              "atasco NO se repara nunca por si solo (mismo comportamiento que un "
                              "store leak/capacity loss sin duracion)")

    contam = parser.add_argument_group("fallo: contaminacion de cultivo (fermentadores)")
    contam.add_argument("--contaminate", type=str, default=None,
                         help="lista separada por comas de fermentadores a contaminar (mata mitad de "
                              "la biomasa, hunde la viabilidad) - valores: f1,f2")
    contam.add_argument("--contaminate-tick", type=int, default=30, help="tick en que ocurre")

    earth = parser.add_argument_group(
        "fallo: corte del suministro liofilizado desde la Tierra",
        "Comida_Liofilizada_Injector no depende de ningun modulo Python (ni del ISRU F1/F2/"
        "biotinta/impresora) - es la UNICA fuente de comida que sigue funcionando en --baseline. "
        "Cortarlo es la forma de comparar inanicion: en --baseline, Food_Store se queda sin "
        "ninguna entrada; en el sistema completo, la impresora sigue produciendo comida via ISRU.",
    )
    earth.add_argument("--cut-earth-supply", action="store_true",
                        help="corta TODO el flujo del goteo liofilizado mientras esta activo "
                             "(todo o nada, mismo comportamiento que --dust-storm)")
    earth.add_argument("--cut-earth-supply-tick", type=int, default=30, help="tick en que se corta")
    earth.add_argument("--cut-earth-supply-duration", type=int, default=50,
                        help="ticks que dura el corte antes de repararse")

    stores = parser.add_argument_group(
        "fallo: stores de recursos",
        "solo sobre los 8 stores donde se verifico EN VIVO que el fallo tiene efecto real "
        "(el resto del catalogo del XML se registra en BioSim pero nunca hace nada - ver "
        "REAL_STORES en src/modulos/malfunctions.py)",
    )
    stores.add_argument("--leak-store", choices=sorted(REAL_STORES), default=None,
                         help="fuga continua: drena un %% del nivel cada tick (5/10/20%% para "
                              "LOW/MEDIUM/SEVERE) hasta --leak-duration; no se para sola")
    stores.add_argument("--leak-tick", type=int, default=30, help="tick en que empieza la fuga")
    stores.add_argument("--leak-duration", type=int, default=50, help="ticks activa antes de repararse")
    stores.add_argument("--leak-intensity", choices=("LOW", "MEDIUM", "SEVERE"), default="MEDIUM",
                         help="severidad de la fuga")
    stores.add_argument("--capacity-loss-store", choices=sorted(REAL_STORES), default=None,
                         help="corte de capacidad de un solo golpe (0/25/50%% para SEVERE/MEDIUM/LOW), "
                              "reescalando el nivel para mantener el mismo %% de llenado. Con SEVERE, "
                              "la capacidad queda a 0 pase lo que pase intente meter otro modulo ahi "
                              "dentro (util para forzar una escasez real que ningun productor pueda "
                              "enmascarar - p.ej. CO2_Store con SEVERE y duracion ~15-25 ticks es la "
                              "forma fiable de hacer que falte CO2 a F1/Cupriavidus, incluso con F2 "
                              "respirando CO2 de vuelta al mismo store)")
    stores.add_argument("--capacity-loss-tick", type=int, default=30, help="tick en que ocurre")
    stores.add_argument("--capacity-loss-intensity", choices=("LOW", "MEDIUM", "SEVERE"), default="MEDIUM",
                         help="severidad del corte")
    stores.add_argument("--capacity-loss-duration", type=int, default=None,
                         help="si se indica, repara solo tras estos ticks (por defecto, no se repara "
                              "sola - queda rota el resto de la mision, como el comportamiento nativo "
                              "de BioSim)")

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
                FusariumFermenter.NAME, ProcesadoBiotinta.NAME, MezclaBiotinta.NAME, Impresora3D.NAME,
                HigieneGreyWater.NAME, BienestarTripulacion.NAME, PowerBackup.NAME, PotableWaterBackup.NAME]
args = parse_arguments(MODULE_NAMES)

capturer = CO2Capturer(auto_cleaning=True, max_ticks_without_cleaning=args.clean_every)
# auto_storms=False a proposito: por defecto FilterCompressor puede disparar
# tormentas de polvo espontaneas via random.random() global, sin relacion
# con --dust-storm ni con ninguna semilla - eso hacia que dos tiradas con
# los mismos flags dieran resultados distintos (verificado en vivo esta
# sesion: 17448 vs 17450 kg de comida en dos tiradas identicas). Todas las
# tormentas de una mision via simulation.py vienen ahora SOLO de
# --dust-storm; monte_carlo.py ya hacia lo mismo por el mismo motivo.
compressor = FilterCompressor(auto_maintenance=True, max_ticks_without_maintenance=args.service_every,
                               auto_filter_cleaning=True, max_ticks_without_filter_cleaning=args.filter_clean_every,
                               auto_storms=False)
fermenter = CupriavidusFermenter(ticks_per_batch=args.batch_ticks)
fusarium = FusariumFermenter()
biotinta = ProcesadoBiotinta()
mezcla = MezclaBiotinta(biotinta)
impresora = Impresora3D(biotinta, auto_mantenimiento=True,
                         max_ticks_without_mantenimiento=args.boquilla_service_every)
higiene = HigieneGreyWater()
bienestar = BienestarTripulacion(impresora)
power_backup = PowerBackup()
water_backup = PotableWaterBackup()
ALL_MODULES = [capturer, compressor, fermenter, fusarium, biotinta, mezcla, impresora, higiene, bienestar,
               power_backup, water_backup]
MODULES_BY_NAME = {module.NAME: module for module in ALL_MODULES}
# --baseline: solo soporte vital (CO2/agua), sin la cadena ISRU de comida -
# ver el docstring del flag arriba. Comida_Liofilizada_Injector sigue
# funcionando igual (es nativo del XML, no depende de ningun modulo Python
# de ACTIVE_MODULES), asi que esto por si solo ya modela "sin nuestro
# sistema": Food_Store solo recibe el nivel inicial + ese goteo fijo.
# bienestar SIEMPRE esta activo (tambien en baseline): es justo la
# comparacion que queremos ver - con impresora nunca ticked en baseline, sus
# atributos se quedan en los valores iniciales (aceptabilidad=0, produccion
# total=0), asi que record_result() de bienestar refleja el peor caso solo,
# sin necesitar ningun caso especial aqui. power_backup TAMBIEN siempre
# activo (tambien en baseline): es resiliencia de soporte vital (energia),
# no parte de la cadena ISRU de comida que --baseline apaga.
ACTIVE_MODULES = [capturer, compressor, higiene, bienestar, power_backup, water_backup] if args.baseline else ALL_MODULES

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

# Decodifica los nombres cortos que aparecen en la columna "plato" (ver
# resumen_platos_ventana() en impresora_3d.py) - solo tiene sentido cuando
# esa columna realmente va a aparecer en la tabla de consola, es decir en
# modo --modules con impresora_3d entre los seleccionados (el modo mision
# no muestra columnas por modulo en absoluto).
if selected and any(name == Impresora3D.NAME for name, _ in selected):
    print_section_title("LEYENDA DE PLATOS (nombre corto -> nombre)")
    for short, full in sorted(dish_name_legend().items()):
        print(f"  {short:<10} {full}")
    print("-" * len("LEYENDA DE PLATOS (nombre corto -> nombre)"))

state = read_simulation_state(sim_id)
rows = []
widths = None
food_liof_total = 0.0
food_impr_total = 0.0
co2_vccr_total = 0.0
co2_incinerador_total = 0.0
# Nivel real de Food_Store al arrancar (no hardcodeado a 10000, para no
# desincronizarse si el XML cambia) - "reserva Tierra" en split_reserve().
food_store_initial_level = state["modules"]["Food_Store"]["properties"]["currentLevel"]

# Cuenta eventos de mantenimiento automatico entre filas impresas en vez de
# imprimir uno por evento - con --print-every grande, imprimir cada evento
# (cada ~30 ticks por defecto) inunda la pantalla entre filas de datos. Solo
# se imprimen en modo --modules (vista detallada en vivo); en la vista de
# mision por defecto, esta informacion vive en el reporte HTML final.
maintenance_counts = {"cleaning": 0, "maintenance": 0, "filter_cleaning": 0, "boquilla": 0}

# Serie temporal de TODOS los modulos (no solo los seleccionados con
# --modules), muestreada cada --print-every ticks, para el reporte HTML
# final - ver src/html_report.py. Se recoge siempre (incluso en modo
# --modules, aunque solo se use si no hay --modules) porque es barato
# (columns() no toca BioSim, es puro estado Python) y mantiene el codigo
# simple en vez de tener dos caminos de recoleccion distintos.
module_series = {module.NAME: [] for module in ALL_MODULES}

# La fuga de store no pertenece a ningun modulo concreto (puede apuntar a
# cualquiera de los 8 stores de REAL_STORES), asi que su FaultTimer vive aqui
# en el driver en vez de dentro de una clase - ver src/modulos/malfunctions.py.
leak_timer = FaultTimer()

# Mismo motivo: Comida_Liofilizada_Injector no tiene una clase Python propia
# (no hay ningun modulo de este proyecto que lo controle), asi que tambien
# vive en el driver.
earth_supply_timer = FaultTimer()

# Mismo motivo otra vez: VCCR (el reciclador de CO2 de cabina, nativo, always-
# open) tampoco tiene clase Python propia - no confundir con co2_capturer's
# _vccr_fault, que es sobre captador_CO2_marciano.
life_support_co2_timer = FaultTimer()

# Incinerador_Residuos no tiene clase Python propia (nadie llama a set_flow
# sobre el desde este proyecto), asi que su FaultTimer vive aqui en el
# driver, igual que earth_supply_timer/life_support_co2_timer arriba.
# Fermentador_Fusarium (F2) es distinto: SI tiene clase propia
# (fusarium_fermenter.py) que llama a set_flow cada tick, asi que su
# FaultTimer vive DENTRO de esa clase (ver FusariumFermenter._shutdown_fault)
# - dispararlo desde fuera sin que la clase lo sepa corrompe el modulo (ver
# el comentario en fusarium_fermenter.py.__init__).
incinerator_shutdown_timer = FaultTimer()

# Duracion OPCIONAL para la perdida de capacidad (por defecto, sin
# --capacity-loss-duration, no se repara sola - mismo comportamiento nativo
# que ya tenia). Solo se usa si el usuario pide una duracion.
capacity_loss_timer = FaultTimer()

FERMENTERS_BY_TARGET = {"f1": fermenter, "f2": fusarium}

# Comprobado cada tick (no solo en las filas impresas cada --print-every, y
# no solo en modo mision - mission_row() ni se llama en --modules) para que
# una muerte se vea en el momento exacto en que ocurre, sin depender de que
# coincida con una fila impresa.
crew_alive_before, crew_total = crew_alive_count(state)

for t in range(1, args.ticks + 1):
    if args.dust_storm and t == args.storm_tick:
        print(f"      >>> dust storm: triggered at tick {t} (duration={args.storm_duration})")
        compressor.trigger_storm(sim_id, duration=args.storm_duration)

    if args.leak_store and t == args.leak_tick:
        print(f"      >>> store leak: triggered on {args.leak_store} at tick {t} "
              f"(duration={args.leak_duration}, intensity={args.leak_intensity})")
        trigger_store_leak(sim_id, args.leak_store, _malf_intensity(args.leak_intensity))
        leak_timer.start(args.leak_duration)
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
    if capacity_loss_timer.tick():
        print(f"      >>> capacity loss: repaired on {args.capacity_loss_store} at tick {t}")
        end_store_fault(sim_id, args.capacity_loss_store)

    if args.contaminate and t == args.contaminate_tick:
        for target in args.contaminate:
            print(f"      >>> culture contamination: triggered on {target} at tick {t}")
            trigger_culture_contamination(FERMENTERS_BY_TARGET[target])

    if args.cut_earth_supply and t == args.cut_earth_supply_tick:
        print(f"      >>> earth supply cutoff: triggered at tick {t} "
              f"(duration={args.cut_earth_supply_duration})")
        trigger_earth_supply_cutoff(sim_id)
        earth_supply_timer.start(args.cut_earth_supply_duration)
    if earth_supply_timer.tick():
        print(f"      >>> earth supply cutoff: repaired at tick {t}")
        end_earth_supply_cutoff(sim_id)

    if args.nozzle_jam and t == args.nozzle_jam_tick:
        print(f"      >>> nozzle jam: triggered at tick {t}"
              + (f" (duration={args.nozzle_jam_duration})" if args.nozzle_jam_duration else ""))
        impresora.trigger_nozzle_jam(duration=args.nozzle_jam_duration)

    if args.under_sterilization and t == args.under_sterilization_tick:
        print(f"      >>> under-sterilization: triggered at tick {t} "
              f"(duration={args.under_sterilization_duration})")
        biotinta.trigger_under_sterilization(args.under_sterilization_duration)

    if args.co2_fault and t == args.co2_fault_tick:
        print(f"      >>> co2 capturer fault: triggered at tick {t} "
              f"(duration={args.co2_fault_duration}, intensity={args.co2_fault_intensity})")
        capturer.trigger_fault(sim_id, args.co2_fault_duration, _malf_intensity(args.co2_fault_intensity))

    if args.life_support_co2_fault and t == args.life_support_co2_fault_tick:
        print(f"      >>> life support VCCR fault: triggered at tick {t} "
              f"(duration={args.life_support_co2_fault_duration}, "
              f"intensity={args.life_support_co2_fault_intensity})")
        trigger_life_support_vccr_fault(sim_id, _malf_intensity(args.life_support_co2_fault_intensity))
        life_support_co2_timer.start(args.life_support_co2_fault_duration)
    if life_support_co2_timer.tick():
        print(f"      >>> life support VCCR fault: repaired at tick {t}")
        end_life_support_vccr_fault(sim_id)

    if args.fusarium_shutdown and t == args.fusarium_shutdown_tick:
        print(f"      >>> fusarium shutdown: triggered at tick {t} "
              f"(duration={args.fusarium_shutdown_duration}, intensity={args.fusarium_shutdown_intensity})")
        # A diferencia de earth-supply/leak/life-support-co2 (sin clase
        # Python propia), Fermentador_Fusarium SI tiene una - fusarium.py -
        # y su apply() necesita saber que esta averiado para no llamar a
        # set_flow mientras tanto (ver FusariumFermenter._shutdown_fault).
        # Por eso se dispara a traves del objeto, no de un FaultTimer suelto
        # aqui en el driver como los demas.
        fusarium.trigger_shutdown(sim_id, args.fusarium_shutdown_duration,
                                   _malf_intensity(args.fusarium_shutdown_intensity))

    if args.incinerator_shutdown and t == args.incinerator_shutdown_tick:
        print(f"      >>> incinerator shutdown: triggered at tick {t} "
              f"(duration={args.incinerator_shutdown_duration}, intensity={args.incinerator_shutdown_intensity})")
        trigger_incinerator_shutdown(sim_id, _malf_intensity(args.incinerator_shutdown_intensity))
        incinerator_shutdown_timer.start(args.incinerator_shutdown_duration)
    if incinerator_shutdown_timer.tick():
        print(f"      >>> incinerator shutdown: repaired at tick {t}")
        end_incinerator_shutdown(sim_id)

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
    # boquilla_before >= threshold ya NO implica que se haya reparado de
    # verdad este tick - un atasco (--nozzle-jam sin --nozzle-jam-duration,
    # o con duration mientras no expire) SUSPENDE el disparo rutinario (ver
    # trigger_nozzle_jam en impresora_3d.py), asi que el umbral puede
    # cumplirse tick tras tick sin que pase nada. Comprobar en su lugar que
    # el contador realmente bajo respecto al inicio del tick detecta una
    # reparacion real por cualquiera de sus tres vias (rutina, duration
    # propia, o llamada manual) - OJO, una reparacion rutinaria dentro de
    # apply() lo deja en 1 (el reset a 0 ocurre ANTES del incremento
    # incondicional de ese mismo tick), no en 0 como la via de duration/
    # manual (que ocurre DESPUES) - por eso se compara "bajo" en vez de
    # "igual a 0", que se perderia el caso rutinario.
    if impresora.ticks_desde_mantenimiento < boquilla_before:
        maintenance_counts["boquilla"] += 1

    advance_tick(sim_id)
    state = read_simulation_state(sim_id)

    crew_alive_now, crew_total = crew_alive_count(state)
    if crew_alive_now < crew_alive_before:
        print(f"      >>> TRIPULANTE(S) FALLECIDO(S) en tick {t}: "
              f"{crew_alive_now}/{crew_total} vivos (antes {crew_alive_before}/{crew_total})")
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
            if maintenance_counts["boquilla"]:
                events.append(f"3D printer nozzle serviced x{maintenance_counts['boquilla']}")
            print(f"      >>> since last report: {', '.join(events)}")
            maintenance_counts = {k: 0 for k in maintenance_counts}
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
        # co2_vccr/co2_incinerador: mismo patron de acumulado que food_liof/
        # food_impr arriba - ver el comentario de mission_row en
        # src/reporting.py (solo hace falta para success_metrics(), no se
        # imprimen en la tabla de mision).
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
        # OJO orden: columns() primero, reset_ventana() despues - al reves
        # (como estaba antes), module_series (la fuente de las tablas por
        # modulo del reporte HTML) leia columns() ya reseteado, asi que
        # "prod"/"rechaz"/"plato" salian siempre vacios/0 en el HTML aunque
        # la consola (print_module_row, que si llama a columns() antes del
        # reset) los mostrara bien.
        for module in ALL_MODULES:
            module_series[module.NAME].append({"tick": t, **module.columns()})
        impresora.reset_ventana()

if not selected:
    bienestar_riesgo = bienestar.riesgo
    last = rows[-1]
    print(f"Tripulacion: {last['crew']} vivos")
    print(f"Comida: {last['food']:.1f} kg  (reserva Tierra: {last['food_tierra']:.1f}, "
          f"producido: {last['food_prod']:.1f})")
    print(f"Riesgo bienestar (BienestarTripulacion): {bienestar_riesgo:.1f}%")

    metrics = success_metrics(module_series, rows)
    print_section_title("CRITERIOS DE EXITO (cadena ISRU)")
    for label, key, unit in [
        ("Eficiencia conversion CO2->alimento", "co2_conversion_efficiency", "kg biotinta / mol CO2"),
        ("Autonomia energetica (CO2 marciano/energia)", "energia_marciana", "mol CO2 / Wh"),
        ("Ratio de cierre del ciclo CO2 (F1<->F2)", "ciclo_co2", "%"),
    ]:
        value = metrics[key]
        if value is None:
            print(f"  {label:<44} n/a (0 en --baseline, la cadena ISRU no corre)")
        elif unit == "%":
            print(f"  {label:<44} {value * 100:.1f}%")
        else:
            print(f"  {label:<44} {value:.4f} {unit}")

    meta = {"ticks": args.ticks, "dias": f"{args.ticks / 24:.1f}", "baseline": args.baseline}
    write_report(args.report, meta, rows, module_series,
                 extra_legends={Impresora3D.NAME: dish_name_legend()})
    print(f"Reporte completo (tablas + graficas de tendencia): {args.report}")

print(f"Simulation finished: {args.ticks} ticks.")
