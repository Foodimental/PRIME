import pytest

from src.biosim_client import advance_tick, read_simulation_state, set_flow, read_actual_flow
from src.modulos.co2_capturer import CO2Capturer, MODULE, MIN_EFFICIENCY, DEGRADATION_PER_ACTIVE_TICK
from src.modulos.malfunctions import trigger_co2_capturer_fault, end_co2_capturer_fault


def _buffer_state(level):
    return {"modules": {"CO2_Compressed_Store": {"properties": {"currentLevel": level}}}}


def _co2_flow_state(value):
    return {"modules": {MODULE: {"producers": [{"type": "CO2", "rates": {"actualFlowRates": [value]}}]}}}


# --- demand-based control (unit, no server) ---
# note: CO2Capturer's demand control looks at CO2_Compressed_Store, the
# buffer it directly feeds - not the final CO2_Store (see FilterCompressor).

def test_max_power_when_buffer_low():
    c = CO2Capturer(max_power=1000.0, min_threshold=5000.0, max_threshold=80000.0)
    assert c._demand_power(0.0) == 1000.0
    assert c._demand_power(4999.0) == 1000.0


def test_off_when_buffer_above_max_threshold():
    c = CO2Capturer(max_threshold=80000.0)
    assert c._demand_power(80001.0) == 0.0


def test_proportional_power_in_middle_range():
    c = CO2Capturer(max_power=1000.0, min_threshold=5000.0, max_threshold=100000.0)
    assert c._demand_power(50000.0) == pytest.approx(1000.0 * (1 - 50000.0 / 100000.0))


# --- emergency mode ---

def test_emergency_ignores_dirty_filter(monkeypatch):
    monkeypatch.setattr("src.modulos.co2_capturer.set_flow", lambda *a, **k: None)
    c = CO2Capturer(max_power=1000.0, critical_threshold=1000.0)
    c.filter_efficiency = 0.3
    power = c.apply(sim_id=1, state=_buffer_state(500.0))
    assert c.emergency_mode is True
    assert power == 1000.0


def test_without_emergency_applies_filter(monkeypatch):
    monkeypatch.setattr("src.modulos.co2_capturer.set_flow", lambda *a, **k: None)
    c = CO2Capturer(max_power=1000.0, min_threshold=5000.0, critical_threshold=0.0)
    c.filter_efficiency = 0.5
    power = c.apply(sim_id=1, state=_buffer_state(0.0))
    assert c.emergency_mode is False
    assert power == pytest.approx(1000.0 * 0.5)


# --- filter: degradation and cleaning ---

def test_filter_degrades_with_use():
    c = CO2Capturer()
    initial_efficiency = c.filter_efficiency
    c._degrade_filter(active=True)
    assert c.filter_efficiency < initial_efficiency
    assert c.ticks_since_cleaning == 1


def test_filter_does_not_degrade_when_inactive():
    c = CO2Capturer()
    c._degrade_filter(active=False)
    assert c.filter_efficiency == 1.0
    assert c.ticks_since_cleaning == 0


def test_clean_filter_restores_efficiency():
    c = CO2Capturer()
    for _ in range(10):
        c._degrade_filter(active=True)
    assert c.filter_efficiency < 1.0
    c.clean_filter()
    assert c.filter_efficiency == 1.0
    assert c.ticks_since_cleaning == 0


def test_efficiency_does_not_go_below_minimum():
    c = CO2Capturer()
    for _ in range(1000):
        c._degrade_filter(active=True)
    assert c.filter_efficiency == pytest.approx(MIN_EFFICIENCY)


# --- cleaning rule (efficiency threshold and/or age) ---

def test_needs_cleaning_by_efficiency_threshold():
    c = CO2Capturer(filter_cleaning_threshold=0.9)
    assert c.needs_cleaning() is False
    c.filter_efficiency = 0.9
    assert c.needs_cleaning() is True


def test_needs_cleaning_by_age():
    c = CO2Capturer(max_ticks_without_cleaning=5)
    for _ in range(4):
        c._degrade_filter(active=True)
    assert c.needs_cleaning() is False
    c._degrade_filter(active=True)
    assert c.needs_cleaning() is True


def test_without_configured_rule_never_needs_cleaning():
    c = CO2Capturer()
    for _ in range(1000):
        c._degrade_filter(active=True)
    assert c.needs_cleaning() is False


def test_auto_cleaning_applies_itself_in_apply(monkeypatch):
    monkeypatch.setattr("src.modulos.co2_capturer.set_flow", lambda *a, **k: None)

    c = CO2Capturer(critical_threshold=0.0, max_ticks_without_cleaning=3, auto_cleaning=True)
    for _ in range(3):
        c._degrade_filter(active=True)
    assert c.needs_cleaning() is True

    c.apply(sim_id=1, state=_buffer_state(50000.0))

    # cleaned at the start of apply(), then this same tick degrades it one
    # more step (the capturer keeps running), hence 0.99 and not 1.0
    assert c.filter_efficiency == pytest.approx(1.0 - DEGRADATION_PER_ACTIVE_TICK)
    assert c.ticks_since_cleaning == 1


def test_without_auto_cleaning_apply_does_not_clean_on_its_own(monkeypatch):
    monkeypatch.setattr("src.modulos.co2_capturer.set_flow", lambda *a, **k: None)

    c = CO2Capturer(critical_threshold=0.0, max_ticks_without_cleaning=3, auto_cleaning=False)
    for _ in range(3):
        c._degrade_filter(active=True)
    assert c.needs_cleaning() is True

    c.apply(sim_id=1, state=_buffer_state(50000.0))

    assert c.filter_efficiency < 1.0  # only cleans if you call it (or query needs_cleaning())


# --- production metrics ---

def test_record_result_accumulates_metrics():
    c = CO2Capturer()
    co2 = c.record_result(_co2_flow_state(500.0))
    assert co2 == 500.0
    assert c.total_co2_captured == 500.0
    assert c.active_ticks == 1

    c.record_result(_co2_flow_state(0.0))
    assert c.total_co2_captured == 500.0
    assert c.active_ticks == 1  # doesn't increment when the actual flow is 0


# --- VCCR fault (native BioSim malfunction, see malfunctions.py) ---
# unlike FilterCompressor's Injector dust storm, a VCCR malfunction never
# zeroes connector flows - apply() must keep calling set_flow normally
# while the fault is active.

def test_trigger_fault_starts_the_timer_and_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modulos.co2_capturer.trigger_co2_capturer_fault",
        lambda sim_id, intensity: calls.append((sim_id, intensity)),
    )
    c = CO2Capturer()
    c.trigger_fault(sim_id=7, duration=5, intensity="SEVERE_MALF")

    assert c._vccr_fault.active is True
    assert c._vccr_fault.ticks_remaining == 5
    assert calls == [(7, "SEVERE_MALF")]


def test_fault_ends_and_clears_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.co2_capturer.set_flow", lambda *a, **k: None)
    monkeypatch.setattr(
        "src.modulos.co2_capturer.end_co2_capturer_fault",
        lambda sim_id: calls.append(("end", sim_id)),
    )
    c = CO2Capturer(critical_threshold=0.0)
    c._vccr_fault.start(1)  # ends on this very call

    c.apply(sim_id=42, state=_buffer_state(50000.0))

    assert c._vccr_fault.active is False
    assert calls == [("end", 42)]


def test_apply_still_calls_set_flow_while_fault_active(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.co2_capturer.set_flow", lambda *a, **k: calls.append(a))
    c = CO2Capturer(max_power=1000.0, critical_threshold=0.0)
    c._vccr_fault.start(10)

    c.apply(sim_id=1, state=_buffer_state(0.0))

    # opposite discipline from the dust storm: set_flow keeps firing
    assert len(calls) == 1


def test_columns_report_fault_state():
    c = CO2Capturer()
    assert c.columns()["fault"] is False
    c._vccr_fault.start(5)
    assert c.columns()["fault"] is True


# --- real integration against the BioSim server ---

def test_apply_and_advance_tick_increases_buffer(sim_id):
    # a critical_threshold of -1 never triggers emergency, keeping this
    # deterministic regardless of the buffer's starting level
    capturer = CO2Capturer(max_power=1000.0, critical_threshold=-1.0)
    state = read_simulation_state(sim_id)
    buffer_before = state["modules"]["CO2_Compressed_Store"]["properties"]["currentLevel"]

    power = capturer.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    co2_tick = capturer.record_result(state_after)
    buffer_after = state_after["modules"]["CO2_Compressed_Store"]["properties"]["currentLevel"]

    assert power == 1000.0
    assert co2_tick > 0
    assert buffer_after > buffer_before
    assert capturer.active_ticks == 1
    assert capturer.total_co2_captured == pytest.approx(co2_tick)


def test_fault_degrades_output_gradually_via_desired_flow_not_by_zeroing_it(sim_id):
    """Integration: VCCRLinear.gatherPower() computes
    requestedPower = desiredFlowRate * operationalEfficiency - the
    malfunction never touches the connector's desired/max flow rate
    itself (unlike the Injector dust storm, which zeroes the connector
    definition and would corrupt it if set_flow kept being called), it
    just scales what's actually drawn. A MEDIUM fault (efficiency 0.25)
    should show a proportionally reduced, non-zero power draw and CO2
    output - not a hard cutoff."""
    capturer = CO2Capturer(max_power=1000.0, critical_threshold=-1.0)

    state = read_simulation_state(sim_id)
    capturer.apply(sim_id, state)
    advance_tick(sim_id)
    state = read_simulation_state(sim_id)
    power_before = read_actual_flow(state, MODULE, "consumers", "Power")
    co2_before = capturer.record_result(state)
    assert power_before > 0

    trigger_co2_capturer_fault(sim_id, "MEDIUM_MALF")
    capturer.apply(sim_id, state)
    advance_tick(sim_id)
    state_during = read_simulation_state(sim_id)
    power_during = read_actual_flow(state_during, MODULE, "consumers", "Power")
    co2_during = capturer.record_result(state_during)

    # degraded but NOT zeroed - a graded reduction, unlike the Injector case
    assert 0 < power_during < power_before
    assert 0 < co2_during < co2_before

    end_co2_capturer_fault(sim_id)
    capturer.apply(sim_id, state_during)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    co2_after = capturer.record_result(state_after)
    assert co2_after > 0
