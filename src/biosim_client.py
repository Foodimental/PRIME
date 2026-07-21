# src/biosim_client.py
import requests
import subprocess
import sys
import threading
import time

BASE = "http://localhost:8009/api"

_session = requests.Session()

# El servidor BioSim reutiliza una instancia de parser XML no reentrante
# para /simulation/start (verificado en vivo: 4 arranques concurrentes
# devuelven 1 exito y 3 SAXException/NullPointerException server-side,
# "parse may not be called while parsing" - un bug de concurrencia real de
# BioSim, no de este cliente). start_simulation() es la UNICA llamada que
# toca ese parser, asi que basta con serializar ESA llamada - el resto de
# peticiones (set_flow, advance_tick, lecturas...) de simulaciones ya
# arrancadas no comparten ese estado y siguen corriendo en paralelo.
_start_lock = threading.Lock()

_RETRY_ATTEMPTS = 3
_RETRY_BACKOFF = 0.5  # segundos, x(intento) - crece linealmente entre reintentos


def _request(method, url, retry=True, **kwargs):
    """Envoltorio fino sobre _session.request() con reintento manual ante
    ConnectionError (el tipo de fallo real que ya vimos esta sesion con el
    servidor bajo carga concurrente: "Remote end closed connection without
    response"). retry=False para advance_tick UNICAMENTE: si la peticion SI
    llego a avanzar el tick server-side pero la respuesta se perdio,
    reintentar duplicaria el avance sin ningun error visible, desincroni-
    zando el guion de fallos de un Monte Carlo trial de la simulacion real
    sin que nadie se entere. El resto de llamadas (set_flow, start_
    simulation, trigger_immediate_malfunction, repair_module, lecturas GET)
    son idempotentes en efecto - mismo valor deseado, mismos parametros de
    disparo, misma lectura - asi que repetirlas tras un fallo de conexion es
    seguro."""
    attempt = 0
    while True:
        try:
            return _session.request(method, url, **kwargs)
        except requests.exceptions.ConnectionError:
            attempt += 1
            if not retry or attempt > _RETRY_ATTEMPTS:
                raise
            time.sleep(_RETRY_BACKOFF * attempt)


class _Tee:
    """Duplicates writes to several streams (used for console + file)."""

    def __init__(self, *streams):
        self._streams = streams

    def write(self, data):
        for s in self._streams:
            s.write(data)

    def flush(self):
        for s in self._streams:
            s.flush()


def duplicate_output_to_file(file_name):
    """Redirects everything printed to stdout to both the console and the
    given file (overwriting it), without needing `tee` when invoking the
    script. Line-buffered (buffering=1) so the file stays complete even if
    the simulation is interrupted before finishing."""
    log_file = open(file_name, "w", buffering=1)
    sys.stdout = _Tee(sys.stdout, log_file)

def start_simulation(config_path):
    with open(config_path, "rb") as f:
        config = f.read()
    with _start_lock:
        response = _request(
            "POST", f"{BASE}/simulation/start",
            data=config,
            headers={"Content-Type": "application/xml; charset=UTF-8"},
        )
        return response.json()["simId"]

def read_simulation_state(sim_id):
    return _request("GET", f"{BASE}/simulation/{sim_id}").json()

def advance_tick(sim_id):
    # retry=False a proposito - ver el docstring de _request().
    return _request("POST", f"{BASE}/simulation/{sim_id}/tick", retry=False).json()

def set_flow(sim_id, module, connection_type, new_flow):
    url = f"{BASE}/simulation/{sim_id}/modules/{module}/{connection_type}"
    response = _request("POST", url, json={"desiredFlowRates": [new_flow]})
    return response.json()

def trigger_immediate_malfunction(sim_id, module, intensity="MEDIUM_MALF", duration="TEMPORARY_MALF"):
    """Triggers a native BioSim malfunction on `module`. The effect depends
    on BOTH the module's type AND `duration` (verified directly in the
    server's Java source - Store.java/FoodStore.java/VCCRLinear.java/
    ResourceMover.java, not just inferred from behavior):

    - Plain Store (CO2/O2/H2/Power/DryWaste/Biomass/water-family stores):
        * TEMPORARY_MALF = a CONTINUOUS LEAK, re-applied every tick with no
          auto-expiry: currentLevel -= currentLevel * rate, rate =
          0.05/0.10/0.20 (LOW/MEDIUM/SEVERE) x tickLength. Never touches
          capacity.
        * PERMANENT_MALF = a ONE-OFF CAPACITY CUT, fires exactly once:
          currentCapacity -> x0/x0.25/x0.5 (SEVERE/MEDIUM/LOW), then
          currentLevel is rescaled to preserve the pre-cut fill percentage.
      IMPORTANT CAVEAT, found by live A/B testing (not just reading source):
      this only actually happens for stores whose own tick() gets invoked by
      BioSim's engine - which turns out to be a small subset of this
      project's stores (see src/modulos/malfunctions.py's REAL_STORES,
      empirically verified by comparing baseline vs. triggered-fault runs
      for all 18 candidate stores - only 8 showed any real effect). The
      malfunction still registers successfully server-side (POST returns
      200, shows up in the module's "malfunctions" list) even on a store
      where it silently never fires - the REST layer gives no indication of
      this. Same root cause as this session's earlier finding that a
      Store's native resupply logic never fires for passive stores.
    - FoodStore (Food_Store, Comida_Liofilizada_Store, PHB_Store): source
      code (FoodStore.java) has a COMPLETE OVERRIDE that should ignore
      intensity/duration entirely and instantly zero BOTH currentLevel AND
      currentCapacity - but empirically, on THIS project's build/config,
      none of the three FoodStore-typed stores ever actually exhibit this:
      same "tick() never invoked for this store" issue as above. Don't rely
      on this override actually happening; there is no working wrapper for
      it in src/modulos/malfunctions.py (a trigger_foodstore_wipeout was
      tried and removed after live testing showed it never has any effect).
    - VCCR (e.g. captador_CO2_marciano): SUSTAINED and GRADED -
      VCCRLinear.performMalfunctions() re-evaluates operationalEfficiency
      (0.75/0.25/0.0 for LOW/MEDIUM/SEVERE) every tick while active,
      continuously reducing power (and therefore CO2 captured) - but it
      does NOT zero the module's connector flow rates the way a plain
      Injector does, so calling set_flow on it while active is safe (in
      fact required for the degradation to be observable at all).
    - Plain Injector/ResourceMover (every other module - fermenters,
      biotinta processing, the 3D printer, CompresorFiltro_Injector): ALL-
      OR-NOTHING - any intensity zeroes every connector's flow rates each
      tick while active, regardless of `duration`. Calling set_flow on such
      a module while a malfunction is active corrupts its post-repair reset
      baseline - see FilterCompressor's dust storm for the "don't touch it
      while active" discipline this requires.

    intensity: "LOW_MALF" | "MEDIUM_MALF" | "SEVERE_MALF"
    duration:  "TEMPORARY_MALF" | "PERMANENT_MALF" - despite the name, this
               is NOT ticks-based repairability alone; on a plain Store it
               picks between two entirely different effects (leak vs
               capacity cut, see above). The malfunction never expires on
               its own regardless of this value - the only way to end it is
               to explicitly clear it, see repair_module() (BioSim's crew
               RepairActivity exists but is dead code: nothing invokes it,
               and it repairs the CrewGroup instead of the named module
               anyway). repair_module() calls the module's reset(), which
               restores BOTH level AND capacity to the ORIGINAL XML-declared
               initial values - not to whatever was accumulated right
               before the fault.
    """
    url = f"{BASE}/simulation/{sim_id}/modules/{module}/malfunctions"
    payload = {"intensity": intensity, "length": duration}
    return _request("POST", url, json=payload).json()

def repair_module(sim_id, module):
    """Clears all active malfunctions on `module`. Needed because BioSim
    never expires them on its own (see trigger_immediate_malfunction)."""
    url = f"{BASE}/simulation/{sim_id}/modules/{module}/malfunctions"
    return _request("DELETE", url).json()

def read_simulation_log(sim_id):
    url = f"{BASE}/simulation/{sim_id}/log"
    response = _request("GET", url)
    return response.json()

def read_biosim_logs(tail=200):
    """Reads Docker logs and returns the relevant lines."""
    result = subprocess.run(
        ["docker", "logs", "--tail", str(tail), "biosim-biosim-server-1"],
        capture_output=True, text=True
    )
    lines = (result.stdout + result.stderr).split("\n")
    return [l for l in lines if any(x in l for x in [
        "died", "killed", "starvation", "oxygen", "water",
        "Harvested", "crops have died", "low CO2", "low water", "low light",
        "Shelf", "Plant"
    ])]

def read_metrics(state):
    """Extracts all the relevant metrics from the BioSim state."""
    m = state["modules"]

    cabin       = m["Crew_Quarters_Environment"]["properties"]
    total_moles = cabin["totalMoles"]

    crew          = m["Crew_Quarters_Group"]
    food_actual   = next(c["rates"]["actualFlowRates"][0] for c in crew["consumers"] if c["type"] == "Food")
    food_desired  = next(c["rates"]["desiredFlowRates"][0] for c in crew["consumers"] if c["type"] == "Food")
    water_actual  = next(c["rates"]["actualFlowRates"][0] for c in crew["consumers"] if c["type"] == "PotableWater")
    water_desired = next(c["rates"]["desiredFlowRates"][0] for c in crew["consumers"] if c["type"] == "PotableWater")

    return {
        "food":             m["Food_Store"]["properties"]["currentLevel"],
        "dirty_water":      m["Dirty_Water_Store"]["properties"]["currentLevel"],
        "grey_water":       m["Grey_Water_Store"]["properties"]["currentLevel"],
        "power":            m["General_Power_Store"]["properties"]["currentLevel"],
        "dry_waste":        m["Dry_Waste_Store"]["properties"]["currentLevel"],
        "co2_store":        m["CO2_Store"]["properties"]["currentLevel"],
        "o2_store":         m["O2_Store"]["properties"]["currentLevel"],
        "potable":          m["Potable_Water_Store"]["properties"]["currentLevel"],
        "o2_cab_pct":       m["O22GasConcentrationSensor"]["properties"]["value"] * 100,
        "co2_cab_pct":      m["Co2GasConcentrationSensor"]["properties"]["value"] * 100,
        "o2_ratio":         cabin["o2Moles"] / total_moles if total_moles else 0,
        "co2_ratio":        cabin["co2Moles"] / total_moles if total_moles else 0,
        "food_actual":      food_actual,
        "food_desired":     food_desired,
        "water_actual":     water_actual,
        "water_desired":    water_desired,
        "food_flow_base":   next(c["rates"]["actualFlowRates"][0] for c in crew["consumers"] if c["type"] == "Food"),
        # float() in case BioSim serializes NaN/Infinity as a string (not
        # valid JSON literals) -e.g. if the crew dies and the sensor divides
        # by 0 crew members. float("NaN") is valid in Python.
        "productivity":     float(m["CrewProductivitySensor"]["properties"]["value"]),
        "sim_ended":        state["globals"].get("simulationEnded", False),
        "ticks_gone":       state["globals"].get("ticksGoneBy", 0),
    }

def print_death_report(tick, metrics):
    """Prints a detailed report when the crew dies."""
    days = metrics["ticks_gone"] / 24

    print(f"\n{'='*60}")
    print(f"  CREW DEAD — Tick {tick} ({days:.1f} mission days)")
    print(f"{'='*60}")
    print(f"  {'RESOURCE':<20} {'ACTUAL':>10}  {'DESIRED':>10}  {'%':>8}")
    print(f"  {'-'*52}")

    fa, fd = metrics["food_actual"], metrics["food_desired"]
    wa, wd = metrics["water_actual"], metrics["water_desired"]
    print(f"  {'Food (flow)':<20} {fa:>10.2f}  {fd:>10.2f}  {fa/fd*100 if fd else 0:>7.1f}%")
    print(f"  {'Water (flow)':<20} {wa:>10.2f}  {wd:>10.2f}  {wa/wd*100 if wd else 0:>7.1f}%")
    print(f"  {'O2 cabin':<20} {metrics['o2_ratio']:>10.4f}  {'> 0.10':>10}  {'OK' if metrics['o2_ratio'] > 0.10 else '⚠ LOW':>8}")
    print(f"  {'CO2 cabin':<20} {metrics['co2_ratio']:>10.4f}  {'< 0.06':>10}  {'OK' if metrics['co2_ratio'] < 0.06 else '⚠ HIGH':>8}")
    print(f"  {'-'*52}")

    print(f"  {'STORES':<20} {'LEVEL':>10}")
    print(f"  {'-'*34}")
    for name, key in [
        ("Food_Store",    "food"),
        ("Potable_Water", "potable"),
        ("Grey_Water",    "grey_water"),
        ("Dirty_Water",   "dirty_water"),
        ("Dry_Waste",     "dry_waste"),
        ("O2_Store",      "o2_store"),
        ("CO2_Store",     "co2_store"),
        ("Power_Store",   "power"),
    ]:
        print(f"  {name:<20} {metrics[key]:>10.2f}")
    print(f"{'='*60}")

    causes = []
    if fa < fd * 0.5:
        causes.append("STARVATION (food flow < 50% desired)")
    if wa < wd * 0.5:
        causes.append("DEHYDRATION (water flow < 50% desired)")
    if metrics["o2_ratio"] < 0.10:
        causes.append(f"HYPOXIA (O2 cabin={metrics['o2_ratio']:.4f} < 0.10)")
    if metrics["co2_ratio"] > 0.06:
        causes.append(f"HYPERCAPNIA (CO2 cabin={metrics['co2_ratio']:.4f} > 0.06)")
    if metrics["o2_store"] < 20.0:
        causes.append("O2_Store EMPTY (OGS not producing enough)")
    if causes:
        print(f"\n  ⚠ LIKELY CAUSE: {', '.join(causes)}")
    else:
        print(f"\n  ⚠ CAUSE: RNG (accumulated statistical risk)")

    logs = read_biosim_logs()
    if logs:
        crew_deaths  = [l for l in logs if any(x in l for x in ["died", "killed", "starvation", "oxygen"])]
        crop_events  = [l for l in logs if any(x in l for x in ["Harvested", "crops have died", "low CO2", "low water", "low light", "Shelf", "Plant"])]

        if crew_deaths:
            print(f"\n  CREW DEATHS:")
            print(f"  {'-'*56}")
            for l in crew_deaths[-10:]:
                msg = l.split(" INFO  ")[-1].strip()
                if msg:
                    print(f"  {msg}")

        if crop_events:
            print(f"\n  CROP EVENTS:")
            print(f"  {'-'*56}")
            for l in crop_events[-15:]:
                msg = l.split(" INFO  ")[-1].strip()
                if msg:
                    print(f"  {msg}")
    print()


def read_actual_flow(state, module, side, flow_type):
    """Reads the REAL flow (actualFlowRates) of a consumer/producer of a
    framework module. side: "consumers" or "producers". flow_type:
    "Biomass", "PotableWater", "DryWaste", "CO2", etc. (same PascalCase name
    as in set_flow). Returns 0.0 if the module or the type don't exist.
    """
    for x in state["modules"].get(module, {}).get(side, []):
        if x["type"] == flow_type:
            fr = x["rates"]["actualFlowRates"]
            return fr[0] if fr else 0.0
    return 0.0


def read_crop_pct(state):
    """Average % of occupied crop area in BiomassPS (cropAreaUsed/cropAreaTotal
    of each shelf, averaged). Proxy for crop occupancy/health.
    """
    shelves = state["modules"].get("BiomassPS", {}).get("properties", {}).get("shelves", [])
    if not shelves:
        return 0.0
    return sum(s["cropAreaUsed"] / s["cropAreaTotal"] for s in shelves) / len(shelves) * 100
