import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modules.crew_wellbeing import CrewWellbeing, RESERVE_WEIGHT, DIET_WEIGHT
from src.modules.printer_3d import Printer3D
from src.modules.bioink_processing import BioinkProcessing
from src.modules.bioink_blend import BioinkBlend
from src.modules.fusarium_fermenter import FusariumFermenter
from src.modules.cupriavidus_fermenter import CupriavidusFermenter


class _StubPrinter:
    """Stand-in for Printer3D exposing just what CrewWellbeing
    reads from it, so these tests don't need to run the upstream chain."""
    def __init__(self, total_food_produced=0.0, accumulated_fidelity=0.0, diversity=0, acceptability=0.0):
        self.total_food_produced = total_food_produced
        self.accumulated_fidelity = accumulated_fidelity
        self._diversity = diversity
        self._acceptability = acceptability

    def menu_diversity(self):
        return self._diversity

    def crew_acceptability(self):
        return self._acceptability


class _StubBackup:
    """Stand-in for PowerBackup/PotableWaterBackup exposing just the
    `backup_active` flag CrewWellbeing reads."""
    def __init__(self, active=False):
        self.backup_active = active


def _state(food_actual=0.0, food_level=10000.0):
    return {
        "modules": {
            "Crew_Quarters_Environment": {"properties": {"totalMoles": 100.0, "o2Moles": 21.0, "co2Moles": 0.04}},
            "Food_Store": {"properties": {"currentLevel": food_level}},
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


# --- risk index (unit, no server) ---

def test_risk_uses_diet_only_on_the_first_tick_with_no_production_yet():
    # Nothing produced yet means reserve_risk has no trajectory to measure
    # (this call sets the baseline reserve level itself, see
    # CrewWellbeing.record_result) - only diet_risk (DIET_WEIGHT=0.4) is live.
    imp = _StubPrinter(total_food_produced=0.0, acceptability=0.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=500.0))
    assert b.self_sufficiency_ratio == 0.0
    assert b.risk == pytest.approx(100 * DIET_WEIGHT)


def test_risk_rises_as_the_earth_reserve_depletes_with_no_local_production():
    # No local production yet (--baseline, or ISRU before ramp-up): reserve_risk
    # falls back to Earth reserve depletion instead of pinning at its worst
    # case regardless of what's actually happening - see record_result().
    imp = _StubPrinter(total_food_produced=0.0, acceptability=0.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=500.0, food_level=10000.0))  # sets the initial reserve
    b.record_result(_state(food_actual=500.0, food_level=2000.0))
    reserve_risk = 0.5 * (1 - 2000.0 / 10000.0)
    expected = 100 * (RESERVE_WEIGHT * reserve_risk + DIET_WEIGHT * 1.0)
    assert b.risk == pytest.approx(expected)


def test_risk_uses_backup_stress_with_no_local_production():
    # Same fallback, but from the OTHER signal: no reserve depletion, but
    # life-support has leaned on its backup stores every tick so far.
    imp = _StubPrinter(total_food_produced=0.0, acceptability=0.0)
    power = _StubBackup(active=True)
    water = _StubBackup(active=False)
    b = CrewWellbeing(imp, power, water)
    b.record_result(_state(food_actual=500.0))
    b.record_result(_state(food_actual=500.0))
    reserve_risk = 0.5 * 1.0  # backup_stress = 1.0 (power backup active on every tick)
    expected = 100 * (RESERVE_WEIGHT * reserve_risk + DIET_WEIGHT * 1.0)
    assert b.risk == pytest.approx(expected)


def test_risk_is_maximal_when_reserve_exhausted_backups_stressed_and_no_diet_variety():
    imp = _StubPrinter(total_food_produced=0.0, acceptability=0.0)
    power = _StubBackup(active=True)
    water = _StubBackup(active=True)
    b = CrewWellbeing(imp, power, water)
    b.record_result(_state(food_actual=500.0, food_level=10000.0))  # sets the initial reserve
    b.record_result(_state(food_actual=500.0, food_level=0.0))
    assert b.risk == pytest.approx(100.0)


def test_risk_is_zero_when_fully_self_sufficient_and_perfect_diet():
    imp = _StubPrinter(total_food_produced=1000.0, acceptability=1.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=500.0))  # produced > consumed
    assert b.self_sufficiency_ratio == pytest.approx(2.0)
    assert b.risk == pytest.approx(0.0)


def test_risk_combines_reserve_and_diet_with_documented_weights():
    imp = _StubPrinter(total_food_produced=250.0, acceptability=0.5)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=500.0))
    ratio = 250.0 / 500.0
    reserve_risk = 1 - ratio
    diet_risk = 1 - 0.5
    expected = 100 * (RESERVE_WEIGHT * reserve_risk + DIET_WEIGHT * diet_risk)
    assert b.risk == pytest.approx(expected)


def test_risk_never_negative_when_surplus_is_large():
    imp = _StubPrinter(total_food_produced=100000.0, acceptability=1.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=1.0))
    assert b.risk == pytest.approx(0.0)


def test_self_sufficiency_ratio_zero_when_nothing_consumed_yet():
    imp = _StubPrinter(total_food_produced=0.0, acceptability=0.0)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=0.0))
    assert b.self_sufficiency_ratio == 0.0


# --- columns() / apply() ---

def test_apply_is_a_no_op_with_no_biosim_side_effects():
    b = CrewWellbeing(_StubPrinter())
    assert b.apply(sim_id=1, state=_state()) == 0.0


def test_columns_reuses_printer_diet_metrics():
    imp = _StubPrinter(total_food_produced=100.0, accumulated_fidelity=0.8, diversity=3, acceptability=0.6)
    b = CrewWellbeing(imp)
    b.record_result(_state(food_actual=200.0))
    cols = b.columns()
    assert cols["fidel_med"] == 0.8
    assert cols["divers"] == 3
    assert cols["accept"] == 0.6
    assert cols["selfsuf"] == pytest.approx(50.0)
    assert cols["risk"] == pytest.approx(b.risk)


# --- real integration against the BioSim server ---

def test_risk_drops_as_the_full_chain_produces_and_diversifies(sim_id):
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

    initial_risk = None
    early_production_risk = None
    for i in range(500):
        for mod in (f2, p, m, imp, b):
            mod.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        for mod in (f2, p, m, imp, b):
            mod.record_result(state)
        if i == 0:
            initial_risk = b.risk
        if i == 25:
            early_production_risk = b.risk

    # nothing produced/served yet, and the reserve fallback hasn't shown any
    # depletion on this first tick (see record_result) - only diet_risk is live
    assert initial_risk == pytest.approx(100 * DIET_WEIGHT)
    # Once production starts, self_sufficiency_ratio takes over reserve_risk
    # (see record_result) and reads high while the ratio is still tiny -
    # legitimately worse than the "nothing produced yet, reserve untouched"
    # baseline above. What should still improve from there, as production
    # and diet variety build up, is risk relative to that early-production
    # point - not relative to the very first, pre-production tick.
    assert b.risk < early_production_risk
