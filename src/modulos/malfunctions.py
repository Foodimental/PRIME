# src/modulos/malfunctions.py
"""
Faults/malfunctions applied via BioSim's native malfunctions API (same
convention as the previous project: they don't touch the affected module's
code, they act from the outside via trigger_immediate_malfunction /
repair_module).
"""
from src.biosim_client import trigger_immediate_malfunction, repair_module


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
