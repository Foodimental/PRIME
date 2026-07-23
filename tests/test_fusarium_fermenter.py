import pytest

from src.biosim_client import advance_tick, read_simulation_state, set_flow, read_actual_flow
from src.modulos.fusarium_fermenter import (
    FusariumFermenter, MODULE,
    TEMP_SETPOINT, TEMP_MIN, TEMP_OPT_MIN, TEMP_OPT_MAX, TEMP_MAX,
    REINOCULATION_THRESHOLD, YIELD_BIOMASS, CO2_PER_KG_SUBSTRATE,
    YIELD_BIOMASS_ACETATE, CO2_PER_KG_ACETATE, ACETATE_PER_KG,
    YIELD_BIOMASS_PHB, CO2_PER_KG_PHB, PHB_PER_KG,
    BACKUP_INITIAL_VIABILITY, CULTURE_INOCULUM,
)
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter
from src.modulos.malfunctions import trigger_culture_contamination


def _state(biomasa_f1=10000.0, acetato=10000.0, phb=10000.0, o2=30000.0, grey_water=50000.0,
           power=100000.0, cabin_temp=23.0):
    return {
        "modules": {
            "Biomasa_Cupriavidus_Store": {"properties": {"currentLevel": biomasa_f1}},
            "Acetato_Store": {"properties": {"currentLevel": acetato}},
            "PHB_Store": {"properties": {"currentLevel": phb}},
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


def test_backup_reseeds_biomass_when_culture_has_gone_extinct():
    # Sin esto, STARVATION_MORTALITY compuesto (culture_biomass *= 0.99 cada
    # tick con scale=0) puede vaciar el cultivo a 0 - y el crecimiento
    # logistico de _grow_culture() es proporcional a la biomasa actual, asi
    # que una vez en 0 nunca podria volver a crecer, por muy sana que quede
    # la viabilidad (extincion permanente, verificado en vivo esta sesion
    # tras un fusarium-shutdown de 1500 ticks).
    f = FusariumFermenter()
    f.culture_biomass = 0.0
    f.viability = REINOCULATION_THRESHOLD - 0.01
    f._update_viability(scale=0.0)
    assert f.culture_biomass == pytest.approx(CULTURE_INOCULUM)


def test_backup_does_not_shrink_a_surviving_culture_on_reinoculation():
    # max(), no una reasignacion directa - la resiembra es solo un suelo de
    # emergencia, no debe recortar un cultivo que todavia tiene mas biomasa
    # que CULTURE_INOCULUM. (STARVATION_MORTALITY tambien se aplica en esta
    # misma llamada con scale=0.0, de ahi el *0.99 - no relacionado con la
    # resiembra en si.)
    f = FusariumFermenter()
    f.culture_biomass = 50.0
    f.viability = REINOCULATION_THRESHOLD - 0.01
    f._update_viability(scale=0.0)
    assert f.culture_biomass == pytest.approx(50.0 * 0.99)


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


# --- contaminacion de cultivo (fallo puro Python, ver malfunctions.py) ---

def test_contamination_kills_biomass_and_craters_viability():
    f = FusariumFermenter()
    biomass_before = f.culture_biomass
    trigger_culture_contamination(f, viability_floor=0.05, biomass_kill_fraction=0.5)
    assert f.culture_biomass == pytest.approx(biomass_before * 0.5)
    assert f.viability == pytest.approx(0.05)


def test_contamination_triggers_existing_reinoculation_machinery_via_update_viability():
    f = FusariumFermenter()
    backup_before = f.viability_backup
    trigger_culture_contamination(f, viability_floor=0.05)
    assert f.viability < REINOCULATION_THRESHOLD

    f._update_viability(scale=1.0)

    assert f.viability > 0.05
    assert f.viability_backup < backup_before


def test_repeated_contamination_lets_f2_backup_recover_between_hits():
    # A diferencia de F1 (backup de un solo uso, ver
    # test_repeated_contamination_depletes_f1_single_use_backup en
    # test_cupriavidus_fermenter.py), el respaldo de F2 se regenera solo -
    # varios eventos de contaminacion espaciados NO deberian agotarlo
    # monotonamente si hay ticks sanos de por medio para regenerar.
    f = FusariumFermenter()
    trigger_culture_contamination(f, viability_floor=0.05)
    f._update_viability(scale=1.0)
    backup_right_after_rescue = f.viability_backup

    for _ in range(50):  # ticks sanos: tiempo para que el respaldo regenere
        f._update_viability(scale=1.0)

    assert f.viability_backup > backup_right_after_rescue


# --- averia total (Injector generico, ver malfunctions.py) ---
# Fermentador_Fusarium es un Injector generico como CompresorFiltro_Injector:
# cualquier averia le pone TODOS los flujos a 0, y apply() DEBE evitar
# set_flow por completo mientras dura (llamarlo corrompe initialFlowRates -
# ver el comentario en fusarium_fermenter.py.__init__ y el bug real que
# provoco esto: F2 crecia sin limite durante la propia averia en vez de
# quedarse parado, porque apply() seguia mandando set_flow sin saberlo).

def test_trigger_shutdown_starts_the_timer_and_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modulos.fusarium_fermenter.trigger_fusarium_shutdown",
        lambda sim_id, intensity: calls.append((sim_id, intensity)),
    )
    f = FusariumFermenter()
    f.trigger_shutdown(sim_id=7, duration=5, intensity="SEVERE_MALF")

    assert f._shutdown_fault.active is True
    assert f._shutdown_fault.ticks_remaining == 5
    assert calls == [(7, "SEVERE_MALF")]


def test_apply_never_calls_set_flow_while_shutdown_active(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow",
                         lambda sim_id, module, *a, **k: calls.append((module, a)))
    f = FusariumFermenter()
    f._shutdown_fault.start(10)

    f.apply(sim_id=1, state=_state())

    # Climate SI puede seguir llamando a set_flow (modulo XML distinto,
    # Fermentador_Fusarium_Climate, no afectado por esta averia) - lo que
    # NUNCA debe aparecer es una llamada sobre MODULE (Fermentador_Fusarium).
    assert all(module != MODULE for module, _ in calls)


def test_culture_does_not_grow_while_shutdown_active():
    f = FusariumFermenter()
    initial = f.culture_biomass
    f._shutdown_fault.start(10)

    f.apply(sim_id=1, state=_state())

    assert f.culture_biomass <= initial  # starved, not growing


def test_shutdown_ends_and_clears_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    monkeypatch.setattr(
        "src.modulos.fusarium_fermenter.end_fusarium_shutdown",
        lambda sim_id: calls.append(("end", sim_id)),
    )
    f = FusariumFermenter()
    f._shutdown_fault.start(1)  # ends on this very call

    f.apply(sim_id=42, state=_state())

    assert f._shutdown_fault.active is False
    assert calls == [("end", 42)]


def test_apply_resumes_calling_set_flow_after_shutdown_ends(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow",
                         lambda sim_id, module, *a, **k: calls.append(module))
    monkeypatch.setattr("src.modulos.fusarium_fermenter.end_fusarium_shutdown", lambda sim_id: None)
    f = FusariumFermenter()
    f._shutdown_fault.start(1)  # ends on this very call - normal operation resumes same tick

    f.apply(sim_id=1, state=_state())

    assert any(module == MODULE for module in calls)


def test_columns_report_shutdown_state():
    f = FusariumFermenter()
    assert f.columns()["shutdown"] is False
    f._shutdown_fault.start(5)
    assert f.columns()["shutdown"] is True


# --- power tracking (for reporting.success_metrics) ---

def test_apply_accumulates_total_power_including_climate(monkeypatch):
    sent = {}
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow",
                         lambda sim_id, module, connector, value: sent.setdefault(module, {}).update({connector: value}))
    f = FusariumFermenter()
    f.apply(sim_id=1, state=_state(power=100000.0))
    main_power = sent[MODULE]["consumers/Power"]
    climate_power = sent["Fermentador_Fusarium_Climate"]["consumers/Power"]
    assert f.total_power_consumed == pytest.approx(main_power + climate_power)
    assert f.total_power_consumed > 0
    assert f.columns()["power_tot"] == pytest.approx(f.total_power_consumed)


def test_climate_power_still_accumulates_while_shutdown_active(monkeypatch):
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    f._shutdown_fault.start(5)
    f.apply(sim_id=1, state=_state(power=100000.0))
    # Solo la climatizacion sigue funcionando durante el shutdown - ver el
    # comentario en apply(); el total no debe quedarse en 0.
    assert f.total_power_consumed > 0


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


# --- acetate: secondary, non-blocking carbon source ---

def test_acetate_consumed_when_available(monkeypatch):
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, acetato=10000.0))
    assert f.total_acetate_consumed > 0


def test_no_acetate_consumed_when_store_is_empty(monkeypatch):
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, acetato=0.0))
    assert f.total_acetate_consumed == 0.0


def test_acetate_uptake_independent_of_primary_substrate_scarcity(monkeypatch):
    # Acetato es una via secundaria NO bloqueante: aunque no haya nada de
    # Biomasa_F1 (sustrato principal escaso/vacio), F2 debe seguir pudiendo
    # aprovechar el acetato disponible - no comparten el mismo scale.
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    f.apply(sim_id=1, state=_state(biomasa_f1=0.0, acetato=10000.0))
    assert f.total_acetate_consumed > 0


def test_acetate_capped_by_its_own_availability(monkeypatch):
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    tiny_acetate = 0.001
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, acetato=tiny_acetate))
    assert f.total_acetate_consumed <= tiny_acetate


# --- PHB (fuente de carbono terciaria) ---

def test_phb_consumed_when_available(monkeypatch):
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, phb=10000.0))
    assert f.total_phb_consumed > 0


def test_no_phb_consumed_when_store_is_empty(monkeypatch):
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, phb=0.0))
    assert f.total_phb_consumed == 0.0


def test_phb_uptake_independent_of_primary_substrate_scarcity(monkeypatch):
    # PHB es una via terciaria NO bloqueante: aunque no haya nada de
    # Biomasa_F1 (sustrato principal escaso/vacio), F2 debe seguir pudiendo
    # aprovechar el PHB disponible - no comparten el mismo scale.
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    f.apply(sim_id=1, state=_state(biomasa_f1=0.0, phb=10000.0))
    assert f.total_phb_consumed > 0


def test_phb_capped_by_its_own_availability(monkeypatch):
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    tiny_phb = 0.001
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, phb=tiny_phb))
    assert f.total_phb_consumed <= tiny_phb


def test_phb_consumption_does_not_block_primary_substrate_when_empty(monkeypatch):
    # PHB_Store puede estar bajo en una mision real (lo disputa
    # ProcesadoBiotinta_Centrifugado, ver modulo docstring) - no deberia
    # estrangular la produccion principal de F2 solo porque la via terciaria
    # todavia no tiene nada.
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    culture_before = f.culture_biomass
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, phb=0.0))
    assert f.culture_biomass > culture_before


def test_phb_uptake_is_smaller_than_acetate_for_the_same_culture_size(monkeypatch):
    # PHB es deliberadamente la fuente mas pequena/menos prioritaria de las
    # tres (ver PHB_PER_KG < ACETATE_PER_KG en el modulo) - con las dos
    # disponibles de sobra, debe tirar menos PHB que acetato.
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, acetato=10000.0, phb=10000.0))
    assert f.total_phb_consumed < f.total_acetate_consumed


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
    acetate_actual = read_actual_flow(state_after, MODULE, "consumers", "DryWaste")
    phb_actual = read_actual_flow(state_after, MODULE, "consumers", "Food")
    biomass_actual = read_actual_flow(state_after, MODULE, "producers", "Biomass")
    co2_actual = read_actual_flow(state_after, MODULE, "producers", "CO2")

    assert substrate_actual > 0
    # biomasa/CO2 ahora combinan las tres vias (sustrato principal + acetato
    # secundario + PHB terciario, ver ACETATE_PER_KG/YIELD_BIOMASS_ACETATE/
    # CO2_PER_KG_ACETATE y PHB_PER_KG/YIELD_BIOMASS_PHB/CO2_PER_KG_PHB en
    # fusarium_fermenter.py) - acetate_actual/phb_actual pueden ser 0 o muy
    # pequenos en este test (Acetato_Store/PHB_Store solo llevan 2 cosechas
    # de F1), pero se incluyen igualmente para que la igualdad se cumpla
    # exactamente.
    assert biomass_actual == pytest.approx(
        substrate_actual * YIELD_BIOMASS + acetate_actual * YIELD_BIOMASS_ACETATE
        + phb_actual * YIELD_BIOMASS_PHB, rel=1e-3)
    # co2_actual esta topado a proposito por el maxFlowRates del XML (3.0) -
    # solo una fraccion del CO2 real de la respiracion de F2 se conduce al
    # tanque compartido con F1 (ver el comentario junto al conector en el
    # XML: la respiracion en si no cambia, solo cuanto llega a CO2_Store),
    # asi que el valor sin restringir de la formula ya no es el esperado
    # directamente - se compara contra el minimo con ese tope.
    co2_sin_restringir = (substrate_actual * CO2_PER_KG_SUBSTRATE + acetate_actual * CO2_PER_KG_ACETATE
                           + phb_actual * CO2_PER_KG_PHB)
    assert co2_actual == pytest.approx(min(1.0, co2_sin_restringir), rel=1e-3)
    assert f2.culture_biomass > culture_before


def test_shutdown_does_not_corrupt_the_module_and_resumes_after_repair(sim_id):
    """Regression test: apply() must not call set_flow while _shutdown_fault
    is active. Calling it corrupts this Injector's "initial" flow rates
    (BioSim's own malfunction handling has already zeroed the current values
    by then, and the REST setter re-captures whatever it reads back as the
    new initial value - same mechanism as FilterCompressor's dust storm,
    ver test_filter_compressor.py). Seed some F1 substrate, run a real
    shutdown+repair cycle through apply(), and confirm production resumes
    afterwards instead of the module staying broken."""
    f1 = CupriavidusFermenter(ticks_per_batch=1)
    state = read_simulation_state(sim_id)
    for _ in range(3):
        f1.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f1.record_result(state)

    f2 = FusariumFermenter()
    for t in range(1, 6):
        if t == 3:
            f2.trigger_shutdown(sim_id, duration=2)
        f2.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f2.record_result(state)

    assert f2._shutdown_fault.active is False

    substrate_actual = read_actual_flow(state, MODULE, "consumers", "Biomass")
    assert substrate_actual > 0  # produccion real, no un modulo corrompido a 0 para siempre


def test_acetate_consumption_does_not_block_primary_substrate_when_empty(monkeypatch):
    # Acetato_Store empieza vacio en una mision real (solo lo alimentan las
    # cosechas de F1) - no deberia estrangular la produccion principal de F2
    # solo porque el acetato (fuente secundaria) todavia no tiene nada.
    monkeypatch.setattr("src.modulos.fusarium_fermenter.set_flow", lambda *a, **k: None)
    f = FusariumFermenter()
    culture_before = f.culture_biomass
    f.apply(sim_id=1, state=_state(biomasa_f1=10000.0, acetato=0.0))
    assert f.culture_biomass > culture_before
