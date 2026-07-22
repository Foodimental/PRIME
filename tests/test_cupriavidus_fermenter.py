import pytest

from src.biosim_client import advance_tick, read_simulation_state, set_flow, read_actual_flow
from src.modulos.cupriavidus_fermenter import (
    CupriavidusFermenter, MODULE, H2_TAP_MODULE,
    TEMP_SETPOINT, TEMP_MIN, TEMP_OPT_MIN, TEMP_OPT_MAX, TEMP_MAX,
    REINOCULATION_THRESHOLD, RATIO_PHB, RATIO_ACETATE, CRS_H2_PER_CO2,
    CULTURE_INOCULUM,
)
from src.modulos.malfunctions import trigger_culture_contamination


def _state(co2=100000.0, o2=30000.0, grey_water=50000.0, power=100000.0, h2=10000.0, cabin_temp=23.0):
    return {
        "modules": {
            "CO2_Store": {"properties": {"currentLevel": co2}},
            "O2_Store": {"properties": {"currentLevel": o2}},
            "Grey_Water_Store": {"properties": {"currentLevel": grey_water}},
            "General_Power_Store": {"properties": {"currentLevel": power}},
            "H2_Store": {"properties": {"currentLevel": h2}},
            "Crew_Quarters_Environment": {"properties": {"temperature": cabin_temp}},
        }
    }


def _harvest_state(biomass=0.0, phb=0.0, acetate=0.0):
    return {
        "modules": {
            MODULE: {
                "producers": [
                    {"type": "Biomass", "rates": {"actualFlowRates": [biomass]}},
                    {"type": "Food", "rates": {"actualFlowRates": [phb]}},
                    {"type": "DryWaste", "rates": {"actualFlowRates": [acetate]}},
                ]
            },
            H2_TAP_MODULE: {
                "producers": [{"type": "Methane", "rates": {"actualFlowRates": [0.0]}}]
            },
        }
    }


# --- temperature efficiency (unit, no server) ---

def test_efficiency_is_full_at_setpoint():
    f = CupriavidusFermenter()
    f.temperature = TEMP_SETPOINT
    assert f._temperature_efficiency() == 1.0


def test_efficiency_is_zero_outside_tolerable_range():
    f = CupriavidusFermenter()
    f.temperature = TEMP_MIN - 1.0
    assert f._temperature_efficiency() == 0.0
    f.temperature = TEMP_MAX + 1.0
    assert f._temperature_efficiency() == 0.0


def test_efficiency_ramps_up_and_down_at_the_edges():
    f = CupriavidusFermenter()
    f.temperature = (TEMP_MIN + TEMP_OPT_MIN) / 2
    assert 0.0 < f._temperature_efficiency() < 1.0
    f.temperature = (TEMP_OPT_MAX + TEMP_MAX) / 2
    assert 0.0 < f._temperature_efficiency() < 1.0


# --- culture growth (logistic, gated by scale) ---

def test_culture_grows_when_well_fed():
    f = CupriavidusFermenter()
    initial = f.culture_biomass
    f._grow_culture(scale=1.0)
    assert f.culture_biomass > initial


def test_culture_does_not_grow_when_starved():
    f = CupriavidusFermenter()
    initial = f.culture_biomass
    f._grow_culture(scale=0.0)
    assert f.culture_biomass == pytest.approx(initial)


def test_culture_growth_saturates_near_capacity():
    f = CupriavidusFermenter(culture_capacity=10.0)
    f.culture_biomass = 9.999
    f._grow_culture(scale=1.0)
    assert f.culture_biomass < 10.0


# --- viability, starvation and backup reinoculation ---

def test_viability_grows_when_fed():
    f = CupriavidusFermenter()
    f.viability = 0.5
    f._update_viability(scale=1.0)
    assert f.viability > 0.5


def test_viability_decays_when_starved():
    f = CupriavidusFermenter()
    f._update_viability(scale=0.0)
    assert f.viability < 1.0


def test_starvation_below_threshold_kills_some_culture():
    f = CupriavidusFermenter()
    initial = f.culture_biomass
    f._update_viability(scale=0.1)  # below STARVATION_THRESHOLD
    assert f.culture_biomass < initial


def test_backup_reinoculates_when_viability_critical():
    f = CupriavidusFermenter()
    f.viability = REINOCULATION_THRESHOLD - 0.01
    backup_before = f.viability_backup
    f._update_viability(scale=0.0)
    assert f.viability > REINOCULATION_THRESHOLD - 0.01
    assert f.viability_backup < backup_before


def test_backup_reseeds_biomass_when_culture_has_gone_extinct():
    # Sin esto, STARVATION_MORTALITY compuesto (culture_biomass *= 0.99 cada
    # tick con scale=0) puede vaciar el cultivo a 0 - y el crecimiento
    # logistico de _grow_culture() es proporcional a la biomasa actual, asi
    # que una vez en 0 nunca podria volver a crecer, por muy sana que quede
    # la viabilidad (extincion permanente, verificado en vivo esta sesion).
    f = CupriavidusFermenter()
    f.culture_biomass = 0.0
    f.viability = REINOCULATION_THRESHOLD - 0.01
    f._update_viability(scale=0.0)
    assert f.culture_biomass == pytest.approx(CULTURE_INOCULUM)


def test_backup_does_not_shrink_a_surviving_culture_on_reinoculation():
    # max(), no una reasignacion directa - la resiembra es solo un suelo de
    # emergencia, no debe recortar un cultivo que todavia tiene mas biomasa
    # que CULTURE_INOCULUM. (STARVATION_MORTALITY tambien se aplica en esta
    # misma llamada con scale=0.0, de ahi el *0.99 - no relacionado con la
    # resiembra en si, ver test_starvation_below_threshold_kills_some_culture.)
    f = CupriavidusFermenter()
    f.culture_biomass = 50.0
    f.viability = REINOCULATION_THRESHOLD - 0.01
    f._update_viability(scale=0.0)
    assert f.culture_biomass == pytest.approx(50.0 * 0.99)


def test_backup_untouched_when_viability_healthy():
    f = CupriavidusFermenter()
    f.viability = 0.9
    backup_before = f.viability_backup
    f._update_viability(scale=1.0)
    assert f.viability_backup == backup_before


# --- contaminacion de cultivo (fallo puro Python, ver malfunctions.py) ---

def test_contamination_kills_biomass_and_craters_viability():
    f = CupriavidusFermenter()
    biomass_before = f.culture_biomass
    trigger_culture_contamination(f, viability_floor=0.05, biomass_kill_fraction=0.5)
    assert f.culture_biomass == pytest.approx(biomass_before * 0.5)
    assert f.viability == pytest.approx(0.05)


def test_contamination_does_not_touch_backup_directly():
    f = CupriavidusFermenter()
    backup_before = f.viability_backup
    trigger_culture_contamination(f)
    assert f.viability_backup == backup_before


def test_contamination_triggers_existing_reinoculation_machinery_via_update_viability():
    # F1's own recovery logic (no bespoke repair path for this fault): once
    # contamination craters viability below REINOCULATION_THRESHOLD, the
    # next _update_viability() call should fire the same backup-reinoculation
    # rescue that starvation already exercises.
    f = CupriavidusFermenter()
    backup_before = f.viability_backup
    trigger_culture_contamination(f, viability_floor=0.05)
    assert f.viability < REINOCULATION_THRESHOLD

    f._update_viability(scale=1.0)

    assert f.viability > 0.05
    assert f.viability_backup < backup_before


def test_repeated_contamination_back_to_back_drains_the_backup():
    # F1's backup DOES regenerate now (aligned with F2 this session), but
    # only when it isn't actively rescuing (see the elif branch in
    # _update_viability). Contaminating again immediately after each rescue
    # crashes viability right back below REINOCULATION_THRESHOLD before any
    # tick of regen can happen, so back-to-back hits with no recovery time
    # between them should still show the backup draining, not replenishing.
    f = CupriavidusFermenter()
    backups = []
    for _ in range(5):
        trigger_culture_contamination(f, viability_floor=0.05)
        f._update_viability(scale=1.0)
        backups.append(f.viability_backup)
    assert backups == sorted(backups, reverse=True)  # monotonically non-increasing


def test_backup_regenerates_between_contamination_events_given_recovery_time():
    # A diferencia del test de arriba (golpes seguidos, sin tiempo de
    # recuperacion) - con ticks sanos de por medio SI debe regenerarse.
    f = CupriavidusFermenter()
    trigger_culture_contamination(f, viability_floor=0.05)
    f._update_viability(scale=1.0)
    backup_after_rescue = f.viability_backup
    for _ in range(100):
        f._update_viability(scale=1.0)  # viability sana, no dispara reinoculacion
    assert f.viability_backup > backup_after_rescue


# --- batch harvest ---

def test_no_harvest_before_batch_completes(monkeypatch):
    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow", lambda *a, **k: None)
    f = CupriavidusFermenter(ticks_per_batch=5)
    for _ in range(4):
        f.apply(sim_id=1, state=_state())
    assert f.batches_harvested == 0
    assert f.ticks_in_batch == 4


def test_harvest_on_schedule_resets_batch_pools(monkeypatch):
    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow", lambda *a, **k: None)
    f = CupriavidusFermenter(ticks_per_batch=5)
    for _ in range(5):
        f.apply(sim_id=1, state=_state())
    assert f.batches_harvested == 1
    assert f.ticks_in_batch == 0
    assert f.batch_phb == 0.0
    assert f.batch_acetate == 0.0


def test_harvested_products_keep_the_configured_ratio(monkeypatch):
    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow", lambda *a, **k: None)
    f = CupriavidusFermenter(ticks_per_batch=10)
    for _ in range(9):
        f.apply(sim_id=1, state=_state())
    phb_before_harvest = f.batch_phb
    acetate_before_harvest = f.batch_acetate
    assert acetate_before_harvest > 0
    assert phb_before_harvest / acetate_before_harvest == pytest.approx(RATIO_PHB / RATIO_ACETATE, rel=1e-6)


# --- power tracking (for reporting.success_metrics) ---

def test_apply_accumulates_total_power_including_climate_and_h2_tap(monkeypatch):
    sent = {}
    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow",
                         lambda sim_id, module, connector, value: sent.setdefault(module, {}).update({connector: value}))
    f = CupriavidusFermenter()
    f.apply(sim_id=1, state=_state(power=100000.0))
    main_power = sent[MODULE]["consumers/Power"]
    climate_power = sent["Fermentador_Cupriavidus_Climate"]["consumers/Power"]
    h2_power = sent[H2_TAP_MODULE]["consumers/Power"]
    assert f.total_power_consumed == pytest.approx(main_power + climate_power + h2_power)
    assert f.total_power_consumed > 0


def test_h2_scarcity_limits_scale_and_throttles_real_growth(monkeypatch):
    sent_healthy, sent_scarce = {}, {}

    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow",
                         lambda sim_id, module, connector, value: sent_healthy.setdefault(module, {}).update({connector: value}))
    CupriavidusFermenter().apply(sim_id=1, state=_state(h2=10000.0))
    co2_actual_healthy = sent_healthy[MODULE]["consumers/CO2"]

    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow",
                         lambda sim_id, module, connector, value: sent_scarce.setdefault(module, {}).update({connector: value}))
    CupriavidusFermenter().apply(sim_id=1, state=_state(h2=0.0))
    co2_actual_scarce = sent_scarce[MODULE]["consumers/CO2"]

    assert co2_actual_healthy > 0
    assert co2_actual_scarce == pytest.approx(0.0)


def test_h2_tap_power_scales_with_overall_scale_not_the_unrestricted_target(monkeypatch):
    # co2=0 fuerza scale=0 aunque H2_Store este sano - el grifo del CRS
    # deberia pedir 0 potencia (h2_actual = h2_target*scale = 0), no la
    # cantidad sin restringir que pediria si siguiera usando h2_target a
    # secas (el bug que se acaba de corregir).
    sent = {}
    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow",
                         lambda sim_id, module, connector, value: sent.setdefault(module, {}).update({connector: value}))
    CupriavidusFermenter().apply(sim_id=1, state=_state(co2=0.0, h2=10000.0))
    assert sent[H2_TAP_MODULE]["consumers/Power"] == pytest.approx(0.0)


def test_columns_expose_power_total_and_combined_martian_co2(monkeypatch):
    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow", lambda *a, **k: None)
    f = CupriavidusFermenter()
    f.apply(sim_id=1, state=_state())
    f.total_co2_consumed_by_h2_tap = 2.0  # simula lo que record_result() derivaria del Methane
    columns = f.columns()
    assert columns["power_tot"] == pytest.approx(f.total_power_consumed)
    assert columns["co2_marc"] == pytest.approx(f.total_co2_consumed + 2.0)


def test_columns_expose_current_h2_store_level(monkeypatch):
    monkeypatch.setattr("src.modulos.cupriavidus_fermenter.set_flow", lambda *a, **k: None)
    f = CupriavidusFermenter()
    f.apply(sim_id=1, state=_state(h2=1234.5))
    assert f.columns()["h2_lvl"] == pytest.approx(1234.5)


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    f = CupriavidusFermenter()
    biomass, phb, acetate = f.record_result(_harvest_state(biomass=5.0, phb=3.0, acetate=1.0))
    assert (biomass, phb, acetate) == (5.0, 3.0, 1.0)
    assert f.total_biomass_produced == 5.0
    assert f.total_phb_produced == 3.0
    assert f.total_acetate_produced == 1.0


def test_h2_tap_metrics_derived_from_methane_not_h2_actual():
    # CRS overwrites its own H2/CO2 actualFlowRates via an internal refund
    # step, so record_result must derive both from Methane, not read them
    # directly - this test locks in that derivation.
    f = CupriavidusFermenter()
    state = _harvest_state()
    state["modules"][H2_TAP_MODULE]["producers"][0]["rates"]["actualFlowRates"] = [2.5]
    f.record_result(state)
    assert f.total_co2_consumed_by_h2_tap == pytest.approx(2.5)
    assert f.total_h2_consumed_by_h2_tap == pytest.approx(2.5 * CRS_H2_PER_CO2)


# --- real integration against the BioSim server ---

def test_apply_and_advance_tick_grows_culture_and_consumes_gas(sim_id):
    # CO2_Store starts empty in a fresh simulation; seed it via the capture
    # pipeline first so there is actually something for the fermenter to fix.
    set_flow(sim_id, "captador_CO2_marciano", "consumers/Power", 1000.0)
    set_flow(sim_id, "CompresorFiltro_Injector", "consumers/Power", 2000.0)
    advance_tick(sim_id)

    fermenter = CupriavidusFermenter()
    state = read_simulation_state(sim_id)

    culture_before = fermenter.culture_biomass
    fermenter.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    fermenter.record_result(state_after)

    co2_actual = read_actual_flow(state_after, MODULE, "consumers", "CO2")
    o2_actual = read_actual_flow(state_after, MODULE, "consumers", "O2")

    assert co2_actual > 0
    assert o2_actual > 0
    assert o2_actual == pytest.approx(co2_actual * fermenter.o2_per_co2, rel=1e-3)
    assert fermenter.culture_biomass > culture_before


def test_batch_harvest_reaches_real_output_stores(sim_id):
    fermenter = CupriavidusFermenter(ticks_per_batch=3)
    state = read_simulation_state(sim_id)

    biomass_store_before = state["modules"]["Biomasa_Cupriavidus_Store"]["properties"]["currentLevel"]
    phb_store_before = state["modules"]["PHB_Store"]["properties"]["currentLevel"]

    for _ in range(3):
        fermenter.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        fermenter.record_result(state)

    assert fermenter.batches_harvested == 1
    assert state["modules"]["Biomasa_Cupriavidus_Store"]["properties"]["currentLevel"] > biomass_store_before
    assert state["modules"]["PHB_Store"]["properties"]["currentLevel"] > phb_store_before


def test_h2_tap_really_consumes_h2_store(sim_id):
    # H2_Store also gets refilled by OGS every tick (independent of our tap),
    # so isolate the tap's effect by comparing one tick with it off vs on.
    state = read_simulation_state(sim_id)
    set_flow(sim_id, H2_TAP_MODULE, "consumers/Power", 0.0)
    advance_tick(sim_id)
    state = read_simulation_state(sim_id)
    h2_before_on = state["modules"]["H2_Store"]["properties"]["currentLevel"]
    advance_tick(sim_id)
    h2_growth_without_tap = read_simulation_state(sim_id)["modules"]["H2_Store"]["properties"]["currentLevel"] - h2_before_on

    state = read_simulation_state(sim_id)
    h2_before = state["modules"]["H2_Store"]["properties"]["currentLevel"]
    set_flow(sim_id, H2_TAP_MODULE, "consumers/Power", 900.0)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    h2_growth_with_tap = state_after["modules"]["H2_Store"]["properties"]["currentLevel"] - h2_before

    methane_out = read_actual_flow(state_after, H2_TAP_MODULE, "producers", "Methane")
    assert methane_out > 0
    assert h2_growth_with_tap < h2_growth_without_tap - methane_out * CRS_H2_PER_CO2 * 0.5
