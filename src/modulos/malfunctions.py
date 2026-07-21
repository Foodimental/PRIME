# src/modulos/malfunctions.py
"""
Faults/malfunctions applied via BioSim's native malfunctions API (same
convention as the previous project: they don't touch the affected module's
code, they act from the outside via trigger_immediate_malfunction /
repair_module) - plus a couple of pure-Python faults (culture contamination)
where there's no BioSim connector that maps cleanly onto the thing being
broken (a bioreactor's own culture health), so the "act from the outside"
convention is applied to the Python object itself instead of via a REST call.

FaultTimer is the shared duration-tracking helper: every fault in this
project that isn't a single instantaneous hit (store leaks, the CO2
capturer's VCCR fault, procesado_biotinta's sterilization window) uses one
instead of hand-rolling its own "_ticks_remaining" countdown (the pattern
FilterCompressor's dust storm originated and that would otherwise get
copy-pasted for every new timed fault).
"""
from src.biosim_client import trigger_immediate_malfunction, repair_module


class FaultTimer:
    """Generic tick countdown for a timed fault - deliberately knows nothing
    about BioSim or sim_id, so both native-malfunction faults (which need to
    call repair_module when the window closes) and pure-Python faults (which
    just need to restore some attribute) can share it. Call tick() once per
    simulation tick; it returns True on the exact tick the fault expires (so
    the caller knows to run its own cleanup), False every other tick
    (including all ticks while inactive - a no-op)."""

    def __init__(self):
        self.active = False
        self.ticks_remaining = 0

    def start(self, duration):
        self.active = True
        self.ticks_remaining = duration

    def tick(self):
        if not self.active:
            return False
        self.ticks_remaining -= 1
        if self.ticks_remaining <= 0:
            self.active = False
            return True
        return False


def trigger_filter_compressor_dust_storm(sim_id, intensity="MEDIUM_MALF"):
    """Martian dust storm over CompresorFiltro_Injector (dust clogging the
    filter is a better physical fit here than on the atmospheric intake).
    CompresorFiltro_Injector is a plain Injector, not a VCCR: any malfunction
    intensity zeroes ALL of its flows (Power, CO2 in, CO2 out) at once -
    there is no graded 0.75/0.25/0.0 efficiency reduction like on a VCCR
    (see trigger_immediate_malfunction). It doesn't expire on its own: call
    end_filter_compressor_dust_storm() to end it."""
    return trigger_immediate_malfunction(sim_id, "CompresorFiltro_Injector", intensity, "TEMPORARY_MALF")


def end_filter_compressor_dust_storm(sim_id):
    """Ends the storm over CompresorFiltro_Injector. Clearing the
    malfunction resets the module back to its XML-declared initial flow
    rates (all 0); FilterCompressor.apply() re-asserts its own desired flows
    on the very next tick regardless."""
    return repair_module(sim_id, "CompresorFiltro_Injector")


def trigger_earth_supply_cutoff(sim_id, intensity="MEDIUM_MALF"):
    """Corta el goteo de comida liofilizada desde la Tierra
    (Comida_Liofilizada_Injector -> Food_Store) - la unica fuente de comida
    que sigue funcionando en modo --baseline (no depende de ningun modulo
    Python de este proyecto, es un Injector nativo del XML). Mismo caso que
    CompresorFiltro_Injector: es un Injector generico, no un VCCR, asi que
    cualquier intensidad pone TODOS sus flujos a cero de golpe mientras esta
    activo - no hay degradacion graduada. No expira sola: hay que llamar a
    end_earth_supply_cutoff(). No pertenece a ningun modulo Python de este
    proyecto (Comida_Liofilizada_Injector no tiene una clase propia como
    CO2Capturer o FilterCompressor), asi que su FaultTimer vive en el driver
    (simulation.py), igual que el de la fuga de stores."""
    return trigger_immediate_malfunction(sim_id, "Comida_Liofilizada_Injector", intensity, "TEMPORARY_MALF")


def end_earth_supply_cutoff(sim_id):
    """Repara Comida_Liofilizada_Injector - vuelve a su flujo fijo del XML
    (0.5 kg/tick), sin necesidad de que ningun modulo Python lo reafirme
    (a diferencia de FilterCompressor.apply(), no hay una clase que lo
    reafirme por si sola cada tick porque no hay clase en absoluto)."""
    return repair_module(sim_id, "Comida_Liofilizada_Injector")


def trigger_co2_capturer_fault(sim_id, intensity="MEDIUM_MALF"):
    """Fault on captador_CO2_marciano (a VCCR, NOT a plain Injector like the
    filter-compressor above): verified against BioSim's own Java source
    (VCCRLinear.performMalfunctions()/gatherPower()) that a VCCR malfunction
    only sets an internal operationalEfficiency (0.75/0.25/0.0 for LOW/
    MEDIUM/SEVERE), re-evaluated every active tick - it never zeroes the
    module's connector flow rates the way ResourceMover does for a plain
    Injector. That means CO2Capturer.apply() must keep calling set_flow
    normally while this fault is active (the opposite discipline from the
    dust storm's "don't touch it" rule) - the graded degradation is only
    observable if power keeps getting requested and the engine keeps capping
    the resulting CO2 output by efficiency. Doesn't expire on its own: call
    end_co2_capturer_fault() to end it (or let CO2Capturer's own FaultTimer
    do it automatically after a duration)."""
    return trigger_immediate_malfunction(sim_id, "captador_CO2_marciano", intensity, "TEMPORARY_MALF")


def end_co2_capturer_fault(sim_id):
    """Ends the fault on captador_CO2_marciano."""
    return repair_module(sim_id, "captador_CO2_marciano")


def trigger_life_support_vccr_fault(sim_id, intensity="MEDIUM_MALF"):
    """Fault on VCCR (moduleName="VCCR" in the XML) - NOT captador_CO2_marciano:
    this is the native cabin-air CO2 scrubber (recycles crew-exhaled CO2 from
    Crew_Quarters_Environment into CO2_Store, up to 15000/tick, always open,
    no Python module controls it). Turns out to be the store F1/Cupriavidus
    actually depends on in practice - verified live that a 3000-tick outage
    of the OTHER CO2 path (captador_CO2_marciano -> CompresorFiltro_Injector)
    never dents CO2_Store or F1's biomass growth at all, because this VCCR's
    15000/tick cabin recycling dwarfs it. Same VCCR mechanism as
    trigger_co2_capturer_fault (graded operationalEfficiency 0.75/0.25/0.0,
    connector flow rates never zeroed - no set_flow discipline needed since
    nothing in this project calls set_flow on "VCCR" at all). Doesn't expire
    on its own: call end_life_support_vccr_fault() to end it."""
    return trigger_immediate_malfunction(sim_id, "VCCR", intensity, "TEMPORARY_MALF")


def end_life_support_vccr_fault(sim_id):
    """Ends the fault on VCCR (the cabin-air CO2 scrubber)."""
    return repair_module(sim_id, "VCCR")


def trigger_fusarium_shutdown(sim_id, intensity="MEDIUM_MALF"):
    """Fault on Fermentador_Fusarium (F2) - a plain Injector, same all-or-
    nothing behaviour as CompresorFiltro_Injector (any intensity zeroes
    EVERY connector at once: biomass, O2, grey water, dry waste AND its
    CO2Producer). Not a CO2-only fault - this stops F2's fermentation
    entirely, not just its CO2 respiration back into CO2_Store (there's no
    native way to target only the CO2 side of a single module). Useful
    combined with trigger_co2_capturer_fault/trigger_life_support_vccr_fault
    to test what happens when literally nothing feeds CO2_Store - verified
    live this session that F2's own respiration (~10-40/tick) alone keeps
    CO2_Store topped up regardless of the other two sources, so this is the
    only way to actually take it out of the equation. Doesn't expire on its
    own: call end_fusarium_shutdown() to end it."""
    return trigger_immediate_malfunction(sim_id, "Fermentador_Fusarium", intensity, "TEMPORARY_MALF")


def end_fusarium_shutdown(sim_id):
    """Ends the fault on Fermentador_Fusarium (F2 resumes fermenting)."""
    return repair_module(sim_id, "Fermentador_Fusarium")


def trigger_incinerator_shutdown(sim_id, intensity="MEDIUM_MALF"):
    """Fault on Incinerador_Residuos - a plain Injector (Power/O2/DryWaste
    consumers + CO2Producer, all zeroed together). Its contribution to
    CO2_Store is deliberately tiny (~0.0145-0.02/tick measured, see the
    comment on Incinerador_Residuos in the XML), so on its own this fault
    changes nothing observable - it only matters combined with the other
    three CO2-source faults (trigger_co2_capturer_fault/
    trigger_life_support_vccr_fault/trigger_fusarium_shutdown), to remove
    every single inflow into CO2_Store at once. Doesn't expire on its own:
    call end_incinerator_shutdown() to end it."""
    return trigger_immediate_malfunction(sim_id, "Incinerador_Residuos", intensity, "TEMPORARY_MALF")


def end_incinerator_shutdown(sim_id):
    """Ends the fault on Incinerador_Residuos."""
    return repair_module(sim_id, "Incinerador_Residuos")


def trigger_culture_contamination(fermenter, viability_floor=0.05, biomass_kill_fraction=0.5):
    """A competing microorganism/infection event on a bioreactor culture
    (CupriavidusFermenter or FusariumFermenter - both expose the same
    culture_biomass/viability attributes, so this one function targets
    either). There's no BioSim connector for "culture health" to attack via
    a native malfunction, so this mutates the Python object directly - same
    "act from the outside, don't touch the module's own apply() logic"
    convention as the rest of this file, just applied to the object instead
    of a REST call.

    A single hit, not a timed window: kills a chunk of the standing culture
    immediately and craters viability, then lets the fermenter's OWN
    existing recovery machinery (logistic regrowth, viability_backup
    reinoculation below REINOCULATION_THRESHOLD) do the rest - that
    machinery reacting realistically is the actual point of this fault, not
    a bespoke recovery script here.

    Deliberately does NOT touch viability_backup. Both CupriavidusFermenter
    (F1) and FusariumFermenter (F2) now regenerate their backup slowly on
    their own when it isn't actively rescuing (aligned this session - F1's
    backup used to be single-use with no regeneration, which left it with
    zero safety net for the rest of the mission after one bad stretch
    drained it). Even so, draining it here on top of the contamination would
    stack two hits into one and mask what the contamination does on its
    own - the biomass kill alone already guarantees a visible multi-tick
    recovery story on both fermenters, and repeated contamination events
    still show a real F1-vs-F2 contrast (different regen rates/thresholds)
    without any special-casing here."""
    fermenter.culture_biomass *= (1 - biomass_kill_fraction)
    fermenter.viability = min(fermenter.viability, viability_floor)


# --- fugas/perdidas de capacidad genericas sobre stores de recursos ---
#
# REAL_STORES es una lista VALIDADA EN VIVO, no derivada solo de leer el
# fuente Java. El catalogo original (18 stores "reales" del XML, excluyendo
# los dummies *_Input_Store y los inertes MethaneStore/NitrogenStore) se
# redujo a estos 8 tras verificar empiricamente cada uno: se corrio la
# mision completa 300-600 ticks dos veces (con y sin trigger_store_leak
# SEVERE sobre ese store) y se comparo el nivel resultante. Solo estos 8
# mostraron una diferencia real y consistente:
#
#   CO2_Store, CO2_Comprimido_Store, H2_Store, O2_Store,
#   Potable_Water_Store, Grey_Water_Store, General_Power_Store,
#   Dry_Waste_Store
#
# Los otros 10 (Food_Store, Comida_Liofilizada_Store, PHB_Store,
# Biomasa_Cupriavidus_Store, Biomasa_Fusarium_Store, Biotinta_Insitu_Store,
# Biotinta_Tierra_Store, Biotinta_Final_Store, Dirty_Water_Store,
# Acetato_Store) NO mostraron ningun efecto pese a que
# trigger_immediate_malfunction() se registra correctamente en el servidor
# (respuesta 200, aparece en el campo "malfunctions" del modulo) - la misma
# familia de limitacion ya descubierta esta sesion con el resupply nativo
# ("Store.tick() nunca se llama para stores pasivos"): performMalfunctions()
# tambien vive dentro de tick(), y para estos 10 stores concretos ese tick()
# nunca se invoca, malfuncion registrada o no. Esto incluye, sorprendentemente,
# a Food_Store (el propio comedor de la tripulacion) - el override de
# FoodStore.performMalfunctions() (nivel+capacidad a 0, confirmado leyendo
# FoodStore.java) esta ahi en el codigo pero JAMAS se ejecuta en la practica
# en ninguno de los tres stores de tipo FoodStore de esta mision. No se
# encontro una regla limpia por tipo de store XML que explique la diferencia
# (Biotinta_Final_Store es un BiomassStore que NO funciona, pero
# CO2_Comprimido_Store, tambien un store "intermedio" simple, SI funciona) -
# por eso esto es una lista fija verificada, no una regla derivada: no
# anadir un store nuevo aqui sin repetir la comparacion en vivo primero.
#
# Backup_Power_Store (backup de energia, ver src/modulos/power_backup.py)
# verificado en vivo esta misma sesion tras anadirlo al XML: leak SEVERE
# (TEMPORARY_MALF) le baja el nivel real en 10 ticks, capacity loss SEVERE
# (PERMANENT_MALF) le pone nivel Y capacidad a 0 - mismo comportamiento que
# el resto de esta lista.
REAL_STORES = frozenset({
    "CO2_Store", "CO2_Comprimido_Store", "H2_Store", "O2_Store",
    "Potable_Water_Store", "Grey_Water_Store", "General_Power_Store",
    "Dry_Waste_Store", "Backup_Power_Store",
})


def trigger_store_leak(sim_id, store, intensity="MEDIUM_MALF"):
    """Fuga continua sobre `store` (TEMPORARY_MALF en un Store generico,
    verificado en Store.java): cada tick que quede activa,
    currentLevel -= currentLevel * rate, con rate = 0.05/0.10/0.20 para
    LOW/MEDIUM/SEVERE - nunca toca la capacidad, y NUNCA expira sola (a
    diferencia de lo que sugeria el docstring previo de
    trigger_immediate_malfunction). Hay que llamar a end_store_fault() para
    pararla."""
    if store not in REAL_STORES:
        raise ValueError(f"'{store}' no es un store valido para una fuga - ver REAL_STORES")
    return trigger_immediate_malfunction(sim_id, store, intensity, "TEMPORARY_MALF")


def trigger_store_capacity_loss(sim_id, store, intensity="MEDIUM_MALF"):
    """Perdida de capacidad de un solo golpe sobre `store` (PERMANENT_MALF
    en un Store generico, verificado en Store.java): currentCapacity se
    recorta a x0/x0.25/x0.5 para SEVERE/MEDIUM/LOW, y currentLevel se
    reescala para mantener el mismo % de llenado que tenia justo antes.
    Ocurre una sola vez (BioSim no lo repite en ticks siguientes) - para
    repararla hace falta end_store_fault() (a mano, o con una duracion via
    simulation.py's --capacity-loss-duration).

    Con SEVERE, la capacidad queda en 0 pase lo que pase intente meter
    cualquier otro modulo ahi dentro mientras tanto - a diferencia de
    trigger_store_leak (que drena lo que ya hay, pero un productor externo
    con suficiente caudal puede seguir rellenando el store por detras y
    enmascarar el efecto), esta es la unica forma FIABLE de garantizar una
    escasez real, verificado esta sesion con CO2_Store: F1/Cupriavidus
    consume muy poco CO2 (~0.25-2.5/tick) frente a lo que F2/Fusarium
    respira de vuelta al mismo store (~10-40/tick) - cortar el compresor/
    VCCR (ver trigger_co2_capturer_fault/trigger_life_support_vccr_fault)
    nunca llega a notarse con F2 activo porque su propia respiracion ya
    mantiene el store lleno. `trigger_store_capacity_loss(sim_id,
    "CO2_Store", "SEVERE_MALF")` sostenido ~15-25 ticks (via
    --capacity-loss-duration) si golpea a F1 de verdad, incluso con F2
    corriendo, y se recupera solo - efecto modesto y real, no un
    aniquilamiento total (duraciones mas largas, tipo 100+ ticks, si
    llegan a matar la biomasa del todo)."""
    if store not in REAL_STORES:
        raise ValueError(f"'{store}' no es un store valido para una perdida de capacidad - ver REAL_STORES")
    return trigger_immediate_malfunction(sim_id, store, intensity, "PERMANENT_MALF")


def end_store_fault(sim_id, store):
    """Repara cualquier fallo activo sobre `store` (fuga o perdida de
    capacidad) - repair_module() hace reset(): vuelve nivel Y capacidad al
    valor INICIAL DEL XML, no al que hubiera justo antes del fallo."""
    return repair_module(sim_id, store)
