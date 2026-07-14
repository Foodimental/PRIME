import pytest

from src.biosim_client import advance_tick, read_simulation_state, set_flow, read_actual_flow
from src.modulos.fusarium_fermenter import (
    FusariumFermenter, MODULE,
    TEMP_SETPOINT, TEMP_MIN, TEMP_OPT_MIN, TEMP_OPT_MAX, TEMP_MAX,
    REINOCULATION_THRESHOLD, YIELD_BIOMASS, CO2_PER_KG_SUBSTRATE,
    BACKUP_INITIAL_VIABILITY,
)
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter


def _state(biomasa_f1=10000.0, o2=30000.0, grey_water=50000.0, power=100000.0, cabin_temp=23.0):
    return {
        "modules": {
            "Biomasa_Cupriavidus_Store": {"properties": {"currentLevel": biomasa_f1}},
            "O2_Store": {"properties": {"currentLevel": o2}},
            "Grey_Water_Store": {"properties": {"currentLevel": grey_water}},
            "General_Power_Store": {"properties": {"currentLevel": power}},
            "Crew_Quarters_Environment": {"properties": {"temperature": cabin_temp}},
        }
    }


def _harvest_state(biomass=0.0, co2=0.0):
    return {
        "modules": {
            MODULE: {
                "producers": [
                    {"type": "Biomass", "rates": {"actualFlowRates": [biomass]}},
                    {"type": "CO2", "rates": {"actualFlowRates": [co2]}},
                ]
            },
        }
    }


# --- temperature efficiency (unit, no server) ---

def test_efficiency_is_full_at_setpoint():
    f = FusariumFermenter()
    f.temperature = TEMP_SETPOINT
    assert f._temperature_efficiency() == 1.0


def test_efficiency_is_zero_outside_tolerable_range():
    f = FusariumFermenter()
    f.temperature = TEMP_MIN - 1.0
    assert f._temperature_efficiency() == 0.0
    f.temperature = TEMP_MAX + 1.0
    assert f._temperature_efficiency() == 0.0


def test_efficiency_ramps_up_and_down_at_the_edges():
    f = FusariumFermenter()
    f.temperature = (TEMP_MIN + TEMP_OPT_MIN) / 2
    assert 0.0 < f._temperature_efficiency() < 1.0
    f.temperature = (TEMP_OPT_MAX + TEMP_MAX) / 2
    assert 0.0 < f._temperature_efficiency() < 1.0


# --- culture growth (logistic, gated by scale) ---

def test_culture_grows_when_well_fed():
    f = FusariumFermenter()
    initial = f.culture_biomass
    f._grow_culture(scale=1.0)
    assert f.culture_biomass > initial


def test_culture_does_not_grow_when_starved():
    f = FusariumFermenter()
    initial = f.culture_biomass
    f._grow_culture(scale=0.0)
    assert f.culture_biomass == pytest.approx(initial)


def test_culture_growth_saturates_near_capacity():
    f = FusariumFermenter(culture_capacity=10.0)
    f.culture_biomass = 9.999
    f._grow_culture(scale=1.0)
    assert f.culture_biomass < 10.0


# --- viability, starvation and backup reinoculation ---

def test_viability_grows_when_fed():
    f = FusariumFermenter()
    f.viability = 0.5
    f._update_viability(scale=1.0)
    assert f.viability > 0.5


def test_viability_decays_when_starved():
    f = FusariumFermenter()
    f._update_viability(scale=0.0)
    assert f.viability < 1.0


def test_starvation_below_threshold_kills_some_culture():
    f = FusariumFermenter()
    initial = f.culture_biomass
    f._update_viability(scale=0.1)  # below STARVATION_THRESHOLD
    assert f.culture_biomass < initial


def test_backup_reinoculates_when_viability_critical():
    f = FusariumFermenter()
    f.viability = REINOCULATION_THRESHOLD - 0.01
    backup_before = f.viability_backup
    f._update_viability(scale=0.0)
    assert f.viability > REINOCULATION_THRESHOLD - 0.01
    assert f.viability_backup < backup_before


def test_backup_untouched_when_viability_healthy():
    f = FusariumFermenter()
    f.viability = 0.9
    backup_before = f.viability_backup
    f._update_viability(scale=1.0)
    assert f.viability_backup == backup_before


def test_backup_regenerates_slowly_when_not_rescuing():
    # A diferencia de cupriavidus_fermenter, aqui el respaldo no es un
    # recurso de un solo uso: se regenera solo, despacio, mientras no haga
    # falta para rescatar al cultivo principal.
    f = FusariumFermenter()
    f.viability = 0.9
    f.viability_backup = 0.5
    f._update_viability(scale=1.0)
    assert f.viability_backup > 0.5
    assert f.viability_backup <= BACKUP_INITIAL_VIABILITY


def test_backup_regen_does_not_exceed_initial_viability():
    f = FusariumFermenter()
    f.viability = 0.9
    f.viability_backup = BACKUP_INITIAL_VIABILITY
    f._update_viability(scale=1.0)
    assert f.viability_backup == BACKUP_INITIAL_VIABILITY


# --- substrate-driven production (no batching, continuous export) ---

def test_production_scales_down_when_substrate_scarce(monkeypatch):
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f_rich = FusariumFermenter()
    f_rich.apply(sim_id=1, state=_state(biomasa_f1=10000.0))

    f_poor = FusariumFermenter()
    f_poor.apply(sim_id=1, state=_state(biomasa_f1=0.0))

    assert f_poor.culture_biomass < f_rich.culture_biomass


def test_no_production_when_substrate_is_empty(monkeypatch):
    # scale=0 falls below STARVATION_THRESHOLD, so the culture doesn't just
    # stay flat - it takes starvation mortality, same as cupriavidus_fermenter.
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    initial = f.culture_biomass
    f.apply(sim_id=1, state=_state(biomasa_f1=0.0))
    assert f.culture_biomass <= initial


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    f = FusariumFermenter()
    biomass, co2 = f.record_result(_harvest_state(biomass=5.0, co2=12.0))
    assert (biomass, co2) == (5.0, 12.0)
    assert f.total_biomass_produced == 5.0
    assert f.total_co2_produced == 12.0


# --- real integration against the BioSim server ---

def test_apply_and_advance_tick_consumes_f1_biomass_and_returns_co2(sim_id):
    # Biomasa_Cupriavidus_Store starts empty; seed it with a quick F1 harvest
    # first so there is actually substrate for F2 to consume.
    f1 = CupriavidusFermenter(ticks_per_batch=1)
    state = read_simulation_state(sim_id)
    for _ in range(2):
        f1.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f1.record_result(state)

    substrate_before = state["modules"]["Biomasa_Cupriavidus_Store"]["properties"]["currentLevel"]
    assert substrate_before > 0

    co2_store_before = state["modules"]["CO2_Store"]["properties"]["currentLevel"]

    f2 = FusariumFermenter()
    culture_before = f2.culture_biomass
    f2.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    f2.record_result(state_after)

    substrate_actual = read_actual_flow(state_after, MODULE, "consumers", "Biomass")
    biomass_actual = read_actual_flow(state_after, MODULE, "producers", "Biomass")
    co2_actual = read_actual_flow(state_after, MODULE, "producers", "CO2")

    assert substrate_actual > 0
    assert biomass_actual == pytest.approx(substrate_actual * YIELD_BIOMASS, rel=1e-3)
    assert co2_actual == pytest.approx(substrate_actual * CO2_PER_KG_SUBSTRATE, rel=1e-3)
    assert f2.culture_biomass > culture_before

    co2_store_after = state_after["modules"]["CO2_Store"]["properties"]["currentLevel"]
    assert co2_store_after > co2_store_before
