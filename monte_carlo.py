# monte_carlo.py
# Comparacion Monte Carlo pareada: misma tanda de fallos aleatorios aplicada
# tanto al escenario --baseline (solo reserva de comida importada de la
# Tierra) como al sistema ISRU completo (F1->F2->biotinta->impresora), para
# ver si el ISRU aguanta mejor el estres que el baseline.
#
# simulation.py no es importable como libreria (todo corre a nivel de
# modulo, sin funcion run_mission()) - este script sigue el mismo patron que
# ya usan varios scripts de depuracion de esta sesion: importa las clases de
# modulo directamente y monta el bucle de ticks a mano con
# start_simulation/advance_tick/read_simulation_state.
#
# Diseno pareado: para cada trial se sortea UN guion de fallos (con
# random.Random(seed) para que sea reproducible) y se aplica IDENTICO a los
# dos escenarios - asi la diferencia de resultado se debe al sistema, no al
# azar de que fallos le tocaron a cada uno.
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
from src.modulos.procesado_biotinta import ProcesadoBiotinta
from src.modulos.mezcla_biotinta import MezclaBiotinta
from src.modulos.impresora_3d import Impresora3D
from src.modulos.higiene_grey_water import HigieneGreyWater
from src.modulos.bienestar_tripulacion import BienestarTripulacion
from src.modulos.power_backup import PowerBackup
from src.modulos.malfunctions import (
    FaultTimer, REAL_STORES,
    trigger_store_leak, trigger_store_capacity_loss, end_store_fault,
    trigger_culture_contamination,
    trigger_earth_supply_cutoff, end_earth_supply_cutoff,
    trigger_life_support_vccr_fault, end_life_support_vccr_fault,
    trigger_incinerator_shutdown, end_incinerator_shutdown,
)
from src.reporting import mission_row, autosuficiencia_stats, split_reserve, crew_alive_count
from src.monte_carlo_report import write_report

CONFIG_PATH = Path(__file__).resolve().parent / "configuration" / "prime_simulation.biosim"

# Relevantes en los dos escenarios (baseline tambien corre co2_capturer/
# filter_compressor/higiene/bienestar). earth_supply_cutoff va aqui: es
# nativo del XML, no depende de que modulos Python esten activos.
BOTH_RELEVANT = [
    "dust_storm", "co2_capturer_fault", "life_support_vccr_fault",
    "incinerator_shutdown", "store_leak", "store_capacity_loss",
    "earth_supply_cutoff",
]
# Solo tienen efecto en ISRU (no-op inofensivo en baseline, esos modulos ni
# se ejecutan alli) - se dejan en el catalogo a proposito: mas superficie de
# fallo posible en el sistema mas complejo es una comparacion honesta.
ISRU_ONLY = ["culture_contamination", "nozzle_jam", "under_sterilization", "fusarium_shutdown"]

INTENSITIES = ["LOW_MALF", "MEDIUM_MALF", "SEVERE_MALF"]


EARTH_SUPPLY_CUTOFF_WEIGHT = 0.8  # ver el comentario sobre por que va sobreponderado, abajo


def build_fault_schedule(rng, ticks):
    """Guion de fallos para UN trial: entre 3 y 6 tipos DISTINTOS (sin
    repetir tipo), ~70% del pool "ambos escenarios" y el resto del pool
    "solo ISRU". Cada entrada lleva su propio tick de disparo, duracion e
    intensidad (donde aplica).

    earth_supply_cutoff va sobreponderado (80% de probabilidad de aparecer,
    en vez del ~1/7 que le tocaria por sorteo uniforme): es el UNICO fallo
    del catalogo que toca la comida del baseline (el resto afecta CO2/agua/
    potencia, que el baseline no convierte en comida de ningun modo) - sin
    esto, la comida final del baseline apenas variaba de un trial a otro en
    el batch anterior (~7071 kg en casi todos), porque la inmensa mayoria de
    trials no tocaban su unica fuente de comida en absoluto."""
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
    """Mismo juego de 9 modulos que simulation.py, siempre instanciados
    completos (incluso en modo baseline) - asi los fallos "solo ISRU" tienen
    un objeto real sobre el que disparar (no hacen nada util si el modulo no
    esta en active_modules, pero no revientan). auto_mantenimiento=True en
    la impresora es imprescindible: es la UNICA forma de que nozzle_jam se
    recupere solo dentro de la ventana del trial (no tiene su propio
    end_*)."""
    capturer = CO2Capturer(auto_cleaning=True, max_ticks_without_cleaning=30)
    # auto_storms=False a proposito: por defecto FilterCompressor puede
    # disparar tormentas de polvo espontaneas via random.random() global, sin
    # pasar por nuestro rng con seed - eso rompe la reproducibilidad del
    # diseno pareado (mismo seed, mismo guion de fallos, pero el compresor de
    # baseline y el de ISRU tirarian dados de forma independiente e
    # incontrolada). Todas las tormentas de este Monte Carlo vienen SOLO del
    # schedule sorteado en build_fault_schedule().
    compressor = FilterCompressor(auto_maintenance=True, max_ticks_without_maintenance=30,
                                   auto_filter_cleaning=True, max_ticks_without_filter_cleaning=30,
                                   auto_storms=False)
    fermenter = CupriavidusFermenter(ticks_per_batch=24)
    fusarium = FusariumFermenter()
    biotinta = ProcesadoBiotinta()
    mezcla = MezclaBiotinta(biotinta)
    impresora = Impresora3D(biotinta, auto_mantenimiento=True, max_ticks_without_mantenimiento=20)
    higiene = HigieneGreyWater()
    bienestar = BienestarTripulacion(impresora)
    power_backup = PowerBackup()
    all_modules = [capturer, compressor, fermenter, fusarium, biotinta, mezcla, impresora, higiene,
                   bienestar, power_backup]
    return {
        "capturer": capturer, "compressor": compressor, "fermenter": fermenter,
        "fusarium": fusarium, "biotinta": biotinta, "mezcla": mezcla,
        "impresora": impresora, "higiene": higiene, "bienestar": bienestar,
        "power_backup": power_backup,
        "all": all_modules,
    }


def _trigger_fault(sim_id, entry, mods, fermenters_by_target, timers):
    """Despacha un fallo programado al objeto/funcion correspondiente.
    Autorreparables (dust_storm/co2_capturer_fault/fusarium_shutdown/
    under_sterilization) llevan su propio FaultTimer interno, no hace falta
    rastrear nada aqui. Un solo golpe sin duracion (culture_contamination,
    nozzle_jam) tampoco necesita timer. El resto son "sueltos": no tienen
    clase Python propia (o no la usan para esto), asi que necesitan un
    FaultTimer aqui en el driver + su end_* correspondiente cuando expire -
    mismo patron que simulation.py."""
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
        mods["biotinta"].trigger_under_sterilization(duration)
    elif ftype == "nozzle_jam":
        mods["impresora"].trigger_nozzle_jam()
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
        # SIEMPRE con duracion (a diferencia de simulation.py, donde es
        # opcional) - sin esto el store se queda roto el resto del trial,
        # un desenlace desproporcionado frente al resto de fallos.
        trigger_store_capacity_loss(sim_id, entry["store"], intensity)
        timer = FaultTimer()
        timer.start(duration)
        timers[id(entry)] = (timer, lambda store=entry["store"]: end_store_fault(sim_id, store))
    else:
        raise ValueError(f"unknown fault type: {ftype}")


SAMPLE_POINTS = 60  # nº de muestras por trial/escenario para los graficos de stores - independiente de `ticks`

# "NOMBRE ha muerto de CAUSA en el tick N" - la unica fuente de la causa REAL
# de muerte es este log SLF4J compartido por todo el contenedor (no esta en
# el estado estructurado por tick), sin sim_id en la propia linea. Se
# cruza por (nombre, tick) contra los eventos de muerte que cada trial ya
# registra por su cuenta - ver _parse_death_causes/_annotate_death_causes.
# " - " ancla al separador fijo que SLF4J siempre inserta entre el nombre
# de la clase del logger y el mensaje real - sin esto, el grupo del nombre
# (no goloso, pero sin nada mas corto a lo que enganchar antes del ' has
# died from' literal, que solo aparece una vez por linea) termina
# capturando toda la linea desde el nivel de log (INFO) para atras,
# incluyendo el paquete Java completo, en vez de solo el nombre.
_DEATH_LOG_RE = re.compile(r" - ([A-Z][\w .'-]*?) has died from ([a-z0-9 ]+?) on tick (\d+)")


def run_scenario(schedule, ticks, scenario, sample_points=SAMPLE_POINTS):
    """Corre una simulacion fresca de `ticks` ticks, aplicando `schedule`,
    con el juego de modulos de `scenario` ("baseline" o "isru"). Corta el
    bucle en cuanto muere toda la tripulacion (crew_alive==0): ademas de
    ahorrar computo en trials con extincion temprana, evita que
    autosuficiencia_stats() se calcule sobre ticks posteriores a la muerte,
    donde food_consumido se congela (nadie que coma) pero food_impr sigue
    acumulando produccion "fantasma" - eso inflaba el ratio de autosuficiencia
    justo en los trials mas graves.

    Devuelve un dict: rows, crew_alive/crew_total (del ultimo estado leido),
    death_events (lista de {name, tick} en el orden en que fueron muriendo -
    la causa se rellena despues, en run_batch, con un unico pase por los
    logs), min_food (nivel minimo de Food_Store alcanzado) y series (~60
    muestras por tick de food/water/power/produccion acumulada/tripulacion
    viva, para los graficos comparativos del informe)."""
    sim_id = start_simulation(str(CONFIG_PATH))
    mods = instantiate_modules()
    active_modules = (
        [mods["capturer"], mods["compressor"], mods["higiene"], mods["bienestar"], mods["power_backup"]]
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
        row["food_tierra"], row["food_prod"] = split_reserve(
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

    # Score de autosuficiencia comparable entre escenarios (a diferencia de
    # ratio_total = producido/consumido, que en baseline es SIEMPRE 0% por
    # construccion - la impresora nunca corre alli, no hay nada que arreglar
    # ahi, es un hecho, no un bug): que fraccion de la reserva Tierra (stock
    # inicial de Food_Store + todo el liofilizado reabastecido durante la
    # mision - la unica masa finita/no renovable de la mision) sigue intacta
    # al final. En baseline el 100% del consumo sale de esa reserva, asi que
    # decae de forma natural con la duracion de la mision (y mas rapido si
    # earth_supply_cutoff corta el reabastecimiento) - nunca es 0 salvo que
    # la reserva se agote del todo. En ISRU la comida impresa cubre el
    # consumo primero (ver split_reserve), protegiendo la reserva Tierra, asi
    # que decae mucho menos para la misma duracion de mision.
    tierra_total = food_store_initial_level + food_liof_total
    reserva_protegida_pct = (rows[-1]["food_tierra"] / tierra_total * 100) if tierra_total else 0.0

    return {
        "rows": rows, "crew_alive": alive, "crew_total": total,
        "death_events": death_events, "min_food": min_food, "series": series,
        "reserva_protegida_pct": reserva_protegida_pct,
    }


def run_trial(seed, trial_id, ticks):
    rng = random.Random(seed)
    schedule = build_fault_schedule(rng, ticks)

    baseline = run_scenario(schedule, ticks, "baseline")
    isru = run_scenario(schedule, ticks, "isru")

    baseline_stats = autosuficiencia_stats(baseline["rows"])
    isru_stats = autosuficiencia_stats(isru["rows"])

    return {
        "trial_id": trial_id,
        "seed": seed,
        "n_faults": len(schedule),
        "fault_types": ",".join(e["type"] for e in schedule),
        "schedule": schedule,  # detalle completo (tick/duration/intensity/store/target) - para el informe
        "crew_total": baseline["crew_total"],
        "baseline_crew_alive": baseline["crew_alive"],
        "baseline_food_final": baseline["rows"][-1]["food"],
        "baseline_min_food": baseline["min_food"],
        "baseline_ratio_total": baseline_stats["ratio_total"],
        "baseline_produced_total": baseline_stats["produced_total"],
        "baseline_buffer_ticks": baseline_stats["buffer_ticks"],
        "baseline_ticks_to_self_sufficiency": baseline_stats["ticks_to_self_sufficiency"],
        "baseline_reserva_protegida_pct": baseline["reserva_protegida_pct"],
        "baseline_death_events": baseline["death_events"],
        "baseline_series": baseline["series"],
        "isru_crew_alive": isru["crew_alive"],
        "isru_food_final": isru["rows"][-1]["food"],
        "isru_min_food": isru["min_food"],
        "isru_ratio_total": isru_stats["ratio_total"],
        "isru_produced_total": isru_stats["produced_total"],
        "isru_buffer_ticks": isru_stats["buffer_ticks"],
        "isru_ticks_to_self_sufficiency": isru_stats["ticks_to_self_sufficiency"],
        "isru_reserva_protegida_pct": isru["reserva_protegida_pct"],
        "isru_death_events": isru["death_events"],
        "isru_series": isru["series"],
    }


def _parse_death_causes(container="biosim-biosim-server-1"):
    """Un unico pase por `docker logs` (no por trial, para no releer un log
    que solo crece durante todo el batch) que construye un lookup
    (nombre, tick) -> {causas vistas}. Varios trials concurrentes comparten
    este mismo stream sin sim_id en la linea, asi que una colision (mismo
    nombre muriendo en el mismo tick en dos trials distintos, con causas
    distintas) es posible aunque rara - se marca como ambigua en vez de
    adivinar, ver _annotate_death_causes."""
    try:
        proc = subprocess.run(["docker", "logs", container], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"      >>> aviso: no se pudo leer 'docker logs {container}' para causas de muerte: {exc}")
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
                    event["cause"] = f"ambigua ({'/'.join(sorted(matches))})"
                else:
                    event["cause"] = "desconocida"


def run_batch(n_trials, ticks, seed0, max_workers):
    """Un trial que falle (p.ej. advance_tick agota sus reintentos ante un
    corte de conexion real - ver biosim_client._request) no debe tirar todo
    el batch: se registra y se sigue con el resto, para no perder horas de
    computo ya hechas por un solo fallo puntual."""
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
                print(f"      >>> trial {trial_id} fallo y se descarta: {exc}")
    if failed:
        print(f"AVISO: {len(failed)}/{n_trials} trials fallaron y se excluyen del informe: {sorted(failed)}")
    results.sort(key=lambda r: r["trial_id"])

    if results:
        _annotate_death_causes(results, _parse_death_causes())
    return results


def print_summary_table(results, ticks):
    n = len(results)
    if n == 0:
        print("Ningun trial completado con exito - nada que resumir.")
        return
    baseline_survival = sum(1 for r in results if r["baseline_crew_alive"] == r["crew_total"]) / n * 100
    isru_survival = sum(1 for r in results if r["isru_crew_alive"] == r["crew_total"]) / n * 100
    baseline_ratio = statistics.mean(r["baseline_ratio_total"] for r in results)
    isru_ratio = statistics.mean(r["isru_ratio_total"] for r in results)
    baseline_food = statistics.mean(r["baseline_food_final"] for r in results)
    isru_food = statistics.mean(r["isru_food_final"] for r in results)
    isru_wins = sum(1 for r in results if r["isru_food_final"] > r["baseline_food_final"])

    print()
    print(f"=== RESUMEN MONTE CARLO ({n} trials pareados, {ticks} ticks cada uno) ===")
    print(f"{'metrica':<32}{'baseline':>14}{'ISRU':>14}")
    print(f"{'tripulacion superviviente %':<32}{baseline_survival:>14.1f}{isru_survival:>14.1f}")
    print(f"{'autosuficiencia media %':<32}{baseline_ratio:>14.1f}{isru_ratio:>14.1f}")
    print(f"{'comida final media (kg)':<32}{baseline_food:>14.1f}{isru_food:>14.1f}")
    print(f"ISRU produjo mas comida final que baseline en {isru_wins}/{n} trials ({isru_wins/n*100:.1f}%)")


def main():
    parser = argparse.ArgumentParser(description="Monte Carlo pareado baseline vs ISRU bajo fallos aleatorios.")
    parser.add_argument("--trials", type=int, default=12)
    parser.add_argument("--ticks", type=int, default=500)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--workers", type=int, default=3,
                         help="menos presion concurrente sobre el servidor BioSim en tandas largas")
    parser.add_argument("--report", type=str, default="reports/reporte_monte_carlo.html",
                         help="ruta del informe HTML (metricas de exito + desglose de fallos, "
                              "carpeta creada si no existe)")
    args = parser.parse_args()

    print(f"Corriendo {args.trials} trials pareados x {args.ticks} ticks, "
          f"seed base={args.seed}, {args.workers} hilos...")
    t0 = time.time()
    results = run_batch(args.trials, args.ticks, args.seed, args.workers)
    elapsed = time.time() - t0
    print(f"Terminado en {elapsed:.1f}s ({elapsed / args.trials:.1f}s/trial de media).")

    print_summary_table(results, args.ticks)

    meta = {"trials": args.trials, "ticks": args.ticks, "seed": args.seed}
    write_report(args.report, meta, results)
    print(f"Informe completo (metricas de exito + desglose de fallos): {args.report}")


if __name__ == "__main__":
    main()
