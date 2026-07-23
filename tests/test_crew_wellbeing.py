import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modulos.crew_wellbeing import CrewWellbeing, RESERVE_WEIGHT, DIET_WEIGHT
from src.modulos.printer_3d import Printer3D
from src.modulos.bioink_processing import BioinkProcessing
from src.modulos.bioink_blend import BioinkBlend
from src.modulos.fusarium_fermenter import FusariumFermenter
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter


class _StubImpresora:
    """Stand-in for Printer3D exposing just what CrewWellbeing
    reads from it, so these tests don't need to run the upstream chain."""
    def __init__(self, total_food_producido=0.0, fidelidad_acumulada=0.0, diversidad=0, aceptabilidad=0.0):
        self.total_food_produced = total_food_producido
        self.accumulated_fidelity = fidelidad_acumulada
        self._diversidad = diversidad
        self._aceptabilidad = aceptabilidad

    def menu_diversity(self):
        return self._diversidad

    def crew_acceptability(self):
        return self._aceptabilidad


def _state(food_actual=0.0):
    return {
        "modules": {
            "Crew_Quarters_Environment": {"properties": {"totalMoles": 100.0, "o2Moles": 21.0, "co2Moles": 0.04}},
            "Food_Store": {"properties": {"currentLevel": 10000.0}},
            "Dirty_Water_Store": {"properties": {"currentLevel": 0.0}},
            "Grey_Water_Store": {"properties": {"currentLevel": 50000.0}},
            "General_Power_Store": {"properties": {"currentLevel": 90000.0}},
            "Dry_Waste_Store": {"properties": {"currentLevel": 0.0}},
            "CO2_Store": {"properties": {"currentLevel": 20000.0}},
            "O2_Store": {"properties": {"currentLevel": 30000.0}},
            "Potable_Water_Store": {"properties": {"currentLevel": 40000.0}},
            "O22GasConcentrationSensor": {"properties": {"value": 0.21}},
            "Co2GasConcentrationSensor": {"properties": {"value": 0.0004}},
            "CrewProductivitySensor": {"properties": {"value": 1.0}},
            "Crew_Quarters_Group": {
                "properties": {"crewPeople": []},
                "consumers": [
                    {"type": "Food", "rates": {"actualFlowRates": [food_actual], "desiredFlowRates": [75.0]}},
                    {"type": "PotableWater", "rates": {"actualFlowRates": [45.0], "desiredFlowRates": [45.0]}},
                ],
            },
            "globals": {},
        },
        "globals": {"simulationEnded": False, "ticksGoneBy": 1},
    }


# --- indice de riesgo (unit, no server) ---

def test_riesgo_is_maximal_when_nothing_produced_and_no_diet_variety():
    imp = _StubImpresora(total_food_producido=0.0, aceptabilidad=0.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=500.0))
    assert b.self_sufficiency_ratio == 0.0
    assert b.risk == pytest.approx(100.0)


def test_riesgo_is_zero_when_fully_self_sufficient_and_perfect_diet():
    imp = _StubImpresora(total_food_producido=1000.0, aceptabilidad=1.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=500.0))  # produced > consumed
    assert b.self_sufficiency_ratio == pytest.approx(2.0)
    assert b.risk == pytest.approx(0.0)


def test_riesgo_combines_reserva_and_dieta_with_documented_weights():
    imp = _StubImpresora(total_food_producido=250.0, aceptabilidad=0.5)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=500.0))
    ratio = 250.0 / 500.0
    reserve_risk = 1 - ratio
    diet_risk = 1 - 0.5
    expected = 100 * (RESERVE_WEIGHT * reserve_risk + DIET_WEIGHT * diet_risk)
    assert b.risk == pytest.approx(expected)


def test_riesgo_never_negative_when_surplus_is_large():
    imp = _StubImpresora(total_food_producido=100000.0, aceptabilidad=1.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=1.0))
    assert b.risk == pytest.approx(0.0)


def test_ratio_autosuficiencia_zero_when_nothing_consumed_yet():
    imp = _StubImpresora(total_food_producido=0.0, aceptabilidad=0.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=0.0))
    assert b.self_sufficiency_ratio == 0.0


# --- columns() / apply() ---

def test_apply_is_a_no_op_with_no_biosim_side_effects():
    b = CrewWellbeing(_StubImpresora())
    assert b.apply(sim_id=1, state=_state()) == 0.0


def test_columns_reuses_impresora_diet_metrics():
    imp = _StubImpresora(total_food_producido=100.0, fidelidad_acumulada=0.8, diversidad=3, aceptabilidad=0.6)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=200.0))
    cols = b.columns()
    assert cols["fidel_med"] == 0.8
    assert cols["divers"] == 3
    assert cols["accept"] == 0.6
    assert cols["selfsuf"] == pytest.approx(50.0)
    assert cols["risk"] == pytest.approx(b.risk)


# --- real integration against the BioSim server ---

def test_riesgo_drops_as_the_full_chain_produces_and_diversifies(sim_id):
    f1 = CupriavidusFermenter(ticks_per_batch=1)
    state = read_simulation_state(sim_id)
    for _ in range(5):
        f1.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f1.record_result(state)

    f2 = FusariumFermenter()
    p = BioinkProcessing()
    m = BioinkBlend(p)
    imp = Printer3D(p, auto_maintenance=True, max_ticks_without_maintenance=20)
    b = CrewWellbeing(imp)

    riesgo_inicial = None
    for i in range(500):
        for mod in (f2, p, m, imp, b):
            mod.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        for mod in (f2, p, m, imp, b):
            mod.record_result(state)
        if i == 0:
            riesgo_inicial = b.risk

    assert riesgo_inicial == pytest.approx(100.0)  # nada producido/servido todavia
    assert b.risk < riesgo_inicial  # deberia haber bajado con produccion+variedad real
