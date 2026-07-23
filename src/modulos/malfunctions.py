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
capturer's VCCR fault, bioink_processing's sterilization window) uses one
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
    """Martian dust storm over FilterCompressor_Injector (dust clogging the
    filter is a better physical fit here than on the atmospheric intake).
    FilterCompressor_Injector is a plain Injector, not a VCCR: any malfunction
    intensity zeroes ALL of its flows (Power, CO2 in, CO2 out) at once -
    there is no graded 0.75/0.25/0.0 efficiency reduction like on a VCCR
    (see trigger_immediate_malfunction). It doesn't expire on its own: call
    end_filter_compressor_dust_storm() to end it."""
    return trigger_immediate_malfunction(sim_id, "FilterCompressor_Injector", intensity, "TEMPORARY_MALF")


def end_filter_compressor_dust_storm(sim_id):
    """Ends the storm over FilterCompressor_Injector. Clearing the
    malfunction resets the module back to its XML-declared initial flow
    rates (all 0); FilterCompressor.apply() re-asserts its own desired flows
    on the very next tick regardless."""
    return repair_module(sim_id, "FilterCompressor_Injector")


def trigger_earth_supply_cutoff(sim_id, intensity="MEDIUM_MALF"):
    """Cuts the freeze-dried food drip from Earth (FreezeDried_Food_Injector
    -> Food_Store) - the only food source that still works in --baseline
    mode (doesn't depend on any Python module in this project, it's a
    native XML Injector). Same case as FilterCompressor_Injector: a plain
    Injector, not a VCCR, so any intensity zeroes ALL of its flows at once
    while active - no graded degradation. Doesn't expire on its own: call
    end_earth_supply_cutoff(). Doesn't belong to any Python module in this
    project (FreezeDried_Food_Injector has no class of its own like
    CO2Capturer or FilterCompressor), so its FaultTimer lives in the driver
    (simulation.py), same as the store-leak one."""
    return trigger_immediate_malfunction(sim_id, "FreezeDried_Food_Injector", intensity, "TEMPORARY_MALF")


def end_earth_supply_cutoff(sim_id):
    """Repairs FreezeDried_Food_Injector - back to its fixed XML flow
    (0.5 kg/tick), with no Python module needing to re-assert it (unlike
    FilterCompressor.apply(), there's no class to reassert it every tick
    on its own because there's no class at all)."""
    return repair_module(sim_id, "FreezeDried_Food_Injector")


def trigger_co2_capturer_fault(sim_id, intensity="MEDIUM_MALF"):
    """Fault on martian_CO2_capturer (a VCCR, NOT a plain Injector like the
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
    return trigger_immediate_malfunction(sim_id, "martian_CO2_capturer", intensity, "TEMPORARY_MALF")


def end_co2_capturer_fault(sim_id):
    """Ends the fault on martian_CO2_capturer."""
    return repair_module(sim_id, "martian_CO2_capturer")


def trigger_life_support_vccr_fault(sim_id, intensity="MEDIUM_MALF"):
    """Fault on VCCR (moduleName="VCCR" in the XML) - NOT martian_CO2_capturer:
    this is the native cabin-air CO2 scrubber (recycles crew-exhaled CO2 from
    Crew_Quarters_Environment into CO2_Store, up to 15000/tick, always open,
    no Python module controls it). Turns out to be the store F1/Cupriavidus
    actually depends on in practice - verified live that a 3000-tick outage
    of the OTHER CO2 path (martian_CO2_capturer -> FilterCompressor_Injector)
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
    """Fault on Fusarium_Fermenter (F2) - a plain Injector, same all-or-
    nothing behaviour as FilterCompressor_Injector (any intensity zeroes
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
    return trigger_immediate_malfunction(sim_id, "Fusarium_Fermenter", intensity, "TEMPORARY_MALF")


def end_fusarium_shutdown(sim_id):
    """Ends the fault on Fusarium_Fermenter (F2 resumes fermenting)."""
    return repair_module(sim_id, "Fusarium_Fermenter")


def trigger_incinerator_shutdown(sim_id, intensity="MEDIUM_MALF"):
    """Fault on Waste_Incinerator - a plain Injector (Power/O2/DryWaste
    consumers + CO2Producer, all zeroed together). Its contribution to
    CO2_Store is deliberately tiny (~0.0145-0.02/tick measured, see the
    comment on Waste_Incinerator in the XML), so on its own this fault
    changes nothing observable - it only matters combined with the other
    three CO2-source faults (trigger_co2_capturer_fault/
    trigger_life_support_vccr_fault/trigger_fusarium_shutdown), to remove
    every single inflow into CO2_Store at once. Doesn't expire on its own:
    call end_incinerator_shutdown() to end it."""
    return trigger_immediate_malfunction(sim_id, "Waste_Incinerator", intensity, "TEMPORARY_MALF")


def end_incinerator_shutdown(sim_id):
    """Ends the fault on Waste_Incinerator."""
    return repair_module(sim_id, "Waste_Incinerator")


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


# --- generic leaks/capacity losses on resource stores ---
#
# REAL_STORES is a list VALIDATED LIVE, not just derived from reading the
# Java source. The original catalog (18 "real" stores from the XML,
# excluding the *_Input_Store dummies and the inert MethaneStore/
# NitrogenStore) was narrowed down to these 8 after empirically checking
# each one: the full mission was run for 300-600 ticks twice (with and
# without a SEVERE trigger_store_leak on that store) and the resulting
# level compared. Only these 8 showed a real, consistent difference:
#
#   CO2_Store, CO2_Compressed_Store, H2_Store, O2_Store,
#   Potable_Water_Store, Grey_Water_Store, General_Power_Store,
#   Dry_Waste_Store
#
# The other 10 (Food_Store, FreezeDried_Food_Store, PHB_Store,
# Cupriavidus_Biomass_Store, Fusarium_Biomass_Store, Insitu_Bioink_Store,
# Earth_Bioink_Store, Final_Bioink_Store, Dirty_Water_Store, Acetate_Store)
# showed NO effect at all despite trigger_immediate_malfunction() being
# correctly registered on the server (200 response, shows up in the
# module's "malfunctions" field) - the same family of limitation already
# found this session with native resupply ("Store.tick() is never called
# for passive stores"): performMalfunctions() also lives inside tick(), and
# for these 10 specific stores that tick() never gets invoked, malfunction
# registered or not. This surprisingly includes Food_Store (the crew's own
# pantry) - the FoodStore.performMalfunctions() override (level+capacity to
# 0, confirmed by reading FoodStore.java) is right there in the code but
# NEVER actually runs for any of the three FoodStore-type stores in this
# mission. No clean rule based on the XML store type was found to explain
# the difference (Final_Bioink_Store is a BiomassStore that does NOT work,
# but CO2_Compressed_Store, also a simple "intermediate" store, DOES work) -
# that's why this is a fixed, verified list rather than a derived rule: do
# not add a new store here without repeating the live comparison first.
#
# Backup_Power_Store (the power backup, see src/modulos/power_backup.py)
# verified live this same session after adding it to the XML: a SEVERE leak
# (TEMPORARY_MALF) drains its real level over 10 ticks, a SEVERE capacity
# loss (PERMANENT_MALF) sets both level AND capacity to 0 - same behavior
# as the rest of this list.
REAL_STORES = frozenset({
    "CO2_Store", "CO2_Compressed_Store", "H2_Store", "O2_Store",
    "Potable_Water_Store", "Grey_Water_Store", "General_Power_Store",
    "Dry_Waste_Store", "Backup_Power_Store",
})


def trigger_store_leak(sim_id, store, intensity="MEDIUM_MALF"):
    """Continuous leak on `store` (TEMPORARY_MALF on a generic Store,
    verified in Store.java): every tick it stays active,
    currentLevel -= currentLevel * rate, with rate = 0.05/0.10/0.20 for
    LOW/MEDIUM/SEVERE - never touches capacity, and NEVER expires on its
    own (unlike what trigger_immediate_malfunction's previous docstring
    suggested). Call end_store_fault() to stop it."""
    if store not in REAL_STORES:
        raise ValueError(f"'{store}' is not a valid store for a leak - see REAL_STORES")
    return trigger_immediate_malfunction(sim_id, store, intensity, "TEMPORARY_MALF")


def trigger_store_capacity_loss(sim_id, store, intensity="MEDIUM_MALF"):
    """One-time capacity loss on `store` (PERMANENT_MALF on a generic
    Store, verified in Store.java): currentCapacity gets cut to
    x0/x0.25/x0.5 for SEVERE/MEDIUM/LOW, and currentLevel is rescaled to
    keep the same fill % it had right before. Happens once (BioSim doesn't
    repeat it on later ticks) - repairing it needs end_store_fault() (by
    hand, or with a duration via simulation.py's --capacity-loss-duration).

    With SEVERE, capacity stays at 0 no matter what any other module tries
    to push in there in the meantime - unlike trigger_store_leak (which
    drains what's already there, but an external producer with enough
    flow can keep refilling the store behind it and mask the effect), this
    is the only RELIABLE way to guarantee a real shortage, verified this
    session with CO2_Store: F1/Cupriavidus consumes very little CO2
    (~0.25-2.5/tick) compared to what F2/Fusarium respires back into the
    same store (~10-40/tick) - cutting the compressor/VCCR (see
    trigger_co2_capturer_fault/trigger_life_support_vccr_fault) never
    actually shows up with F2 active because its own respiration already
    keeps the store full. `trigger_store_capacity_loss(sim_id, "CO2_Store",
    "SEVERE_MALF")` sustained for ~15-25 ticks (via
    --capacity-loss-duration) does genuinely hit F1, even with F2 running,
    and recovers on its own - a modest, real effect, not total annihilation
    (longer durations, like 100+ ticks, do kill the biomass entirely)."""
    if store not in REAL_STORES:
        raise ValueError(f"'{store}' is not a valid store for a capacity loss - see REAL_STORES")
    return trigger_immediate_malfunction(sim_id, store, intensity, "PERMANENT_MALF")


def end_store_fault(sim_id, store):
    """Repairs any active fault on `store` (leak or capacity loss) -
    repair_module() calls reset(): restores both level AND capacity to the
    XML's INITIAL value, not whatever it was right before the fault."""
    return repair_module(sim_id, store)
