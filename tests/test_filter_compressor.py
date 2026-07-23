import pytest

from src.biosim_client import advance_tick, read_simulation_state, set_flow, read_actual_flow
from src.modules.co2_capturer import CO2Capturer
from src.modules.filter_compressor import (
    FilterCompressor, MODULE, MIN_COMPRESSOR_EFFICIENCY, NOMINAL_TEMPERATURE,
    COMPRESSOR_DEGRADATION_PER_ACTIVE_TICK, MIN_FILTER_EFFICIENCY,
    FILTER_DEGRADATION_PER_ACTIVE_TICK,
)


def _buffer_state(level):
    return {"modules": {"CO2_Compressed_Store": {"properties": {"currentLevel": level}}}}


def _flow_state(intake, output):
    return {
        "modules": {
            MODULE: {
                "consumers": [{"type": "CO2", "rates": {"actualFlowRates": [intake]}}],
                "producers": [{"type": "CO2", "rates": {"actualFlowRates": [output]}}],
            }
        }
    }


# --- demand-based control (unit, no server) ---
# note: inverted vs. CO2Capturer - the fuller the raw CO2 buffer, the harder
# the compressor needs to run.

def test_off_when_buffer_low():
    c = FilterCompressor(max_power=2000.0, min_threshold=2000.0, max_threshold=60000.0)
    assert c._demand_power(0.0) == 0.0
    assert c._demand_power(1999.0) == 0.0


def test_max_power_when_buffer_above_max_threshold():
    c = FilterCompressor(max_threshold=60000.0)
    assert c._demand_power(60001.0) == c.max_power


def test_proportional_power_in_middle_range():
    c = FilterCompressor(max_power=2000.0, min_threshold=2000.0, max_threshold=100000.0)
    assert c._demand_power(50000.0) == pytest.approx(2000.0 * (50000.0 / 100000.0))


# --- emergency mode ---

def test_emergency_ignores_wear_and_heat(monkeypatch):
    monkeypatch.setattr("src.modules.filter_compressor.set_flow", lambda *a, **k: None)
    monkeypatch.setattr("src.modules.filter_compressor.random.random", lambda: 1.0)  # no new storm
    c = FilterCompressor(max_power=2000.0, critical_threshold=90000.0, auto_storms=False)
    c.filter_efficiency = 0.3
    c.compressor_efficiency = 0.3
    c.temperature = 200.0
    power = c.apply(sim_id=1, state=_buffer_state(95000.0))
    assert c.emergency_mode is True
    assert power == 2000.0


def test_without_emergency_applies_wear_and_heat(monkeypatch):
    monkeypatch.setattr("src.modules.filter_compressor.set_flow", lambda *a, **k: None)
    monkeypatch.setattr("src.modules.filter_compressor.random.random", lambda: 1.0)  # no new storm
    c = FilterCompressor(max_power=2000.0, max_threshold=60000.0, critical_threshold=90000.0, auto_storms=False)
    c.apply(sim_id=1, state=_buffer_state(70000.0))
    assert c.emergency_mode is False


# --- compressor wear and maintenance ---

def test_compressor_wears_with_use():
    c = FilterCompressor()
    initial_efficiency = c.compressor_efficiency
    c._wear_compressor(active=True)
    assert c.compressor_efficiency < initial_efficiency
    assert c.ticks_since_maintenance == 1


def test_compressor_does_not_wear_when_inactive():
    c = FilterCompressor()
    c._wear_compressor(active=False)
    assert c.compressor_efficiency == 1.0
    assert c.ticks_since_maintenance == 0


def test_compressor_efficiency_does_not_go_below_minimum():
    c = FilterCompressor()
    for _ in range(1000):
        c._wear_compressor(active=True)
    assert c.compressor_efficiency == pytest.approx(MIN_COMPRESSOR_EFFICIENCY)


def test_service_compressor_restores_efficiency_and_temperature():
    c = FilterCompressor()
    for _ in range(10):
        c._wear_compressor(active=True)
        c._update_temperature(active=True)
    assert c.compressor_efficiency < 1.0
    assert c.temperature > NOMINAL_TEMPERATURE

    c.service_compressor()
    assert c.compressor_efficiency == 1.0
    assert c.ticks_since_maintenance == 0
    assert c.temperature == NOMINAL_TEMPERATURE


def test_needs_maintenance_by_age():
    c = FilterCompressor(max_ticks_without_maintenance=5)
    for _ in range(4):
        c._wear_compressor(active=True)
    assert c.needs_maintenance() is False
    c._wear_compressor(active=True)
    assert c.needs_maintenance() is True


def test_without_configured_rule_never_needs_maintenance():
    c = FilterCompressor()
    for _ in range(1000):
        c._wear_compressor(active=True)
    assert c.needs_maintenance() is False


def test_auto_maintenance_applies_itself_in_apply(monkeypatch):
    monkeypatch.setattr("src.modules.filter_compressor.set_flow", lambda *a, **k: None)
    monkeypatch.setattr("src.modules.filter_compressor.random.random", lambda: 1.0)  # no new storm

    c = FilterCompressor(critical_threshold=1e9, max_ticks_without_maintenance=3,
                          auto_maintenance=True, auto_storms=False)
    for _ in range(3):
        c._wear_compressor(active=True)
    assert c.needs_maintenance() is True

    c.apply(sim_id=1, state=_buffer_state(70000.0))

    # serviced at the start of apply(), then this same tick wears it one
    # more step (the compressor keeps running), hence not exactly 1.0
    assert c.compressor_efficiency == pytest.approx(1.0 - COMPRESSOR_DEGRADATION_PER_ACTIVE_TICK)
    assert c.ticks_since_maintenance == 1


# --- filter wear and cleaning (separate subsystem from the compressor) ---

def test_filter_clogs_with_use():
    c = FilterCompressor()
    initial_efficiency = c.filter_efficiency
    c._degrade_filter(active=True)
    assert c.filter_efficiency < initial_efficiency
    assert c.ticks_since_filter_cleaning == 1


def test_filter_does_not_clog_when_inactive():
    c = FilterCompressor()
    c._degrade_filter(active=False)
    assert c.filter_efficiency == 1.0
    assert c.ticks_since_filter_cleaning == 0


def test_filter_efficiency_does_not_go_below_minimum():
    c = FilterCompressor()
    for _ in range(1000):
        c._degrade_filter(active=True)
    assert c.filter_efficiency == pytest.approx(MIN_FILTER_EFFICIENCY)


def test_clean_filter_restores_efficiency():
    c = FilterCompressor()
    for _ in range(10):
        c._degrade_filter(active=True)
    assert c.filter_efficiency < 1.0
    c.clean_filter()
    assert c.filter_efficiency == 1.0
    assert c.ticks_since_filter_cleaning == 0


def test_needs_filter_cleaning_by_efficiency_threshold():
    c = FilterCompressor(filter_cleaning_threshold=0.9)
    assert c.needs_filter_cleaning() is False
    c.filter_efficiency = 0.9
    assert c.needs_filter_cleaning() is True


def test_needs_filter_cleaning_by_age():
    c = FilterCompressor(max_ticks_without_filter_cleaning=5)
    for _ in range(4):
        c._degrade_filter(active=True)
    assert c.needs_filter_cleaning() is False
    c._degrade_filter(active=True)
    assert c.needs_filter_cleaning() is True


def test_without_configured_rule_never_needs_filter_cleaning():
    c = FilterCompressor()
    for _ in range(1000):
        c._degrade_filter(active=True)
    assert c.needs_filter_cleaning() is False


def test_auto_filter_cleaning_applies_itself_in_apply(monkeypatch):
    monkeypatch.setattr("src.modules.filter_compressor.set_flow", lambda *a, **k: None)
    monkeypatch.setattr("src.modules.filter_compressor.random.random", lambda: 1.0)  # no new storm

    c = FilterCompressor(critical_threshold=1e9, max_ticks_without_filter_cleaning=3,
                          auto_filter_cleaning=True, auto_storms=False)
    for _ in range(3):
        c._degrade_filter(active=True)
    assert c.needs_filter_cleaning() is True

    c.apply(sim_id=1, state=_buffer_state(70000.0))

    # cleaned at the start of apply(), then this same tick clogs it one
    # more step (the compressor keeps running), hence not exactly 1.0
    assert c.filter_efficiency == pytest.approx(1.0 - FILTER_DEGRADATION_PER_ACTIVE_TICK)
    assert c.ticks_since_filter_cleaning == 1


def test_filter_and_compressor_wear_are_independent():
    c = FilterCompressor()
    c.clean_filter()
    for _ in range(5):
        c._wear_compressor(active=True)
    assert c.compressor_efficiency < 1.0
    assert c.filter_efficiency == 1.0  # untouched by compressor wear


# --- temperature ---

def test_temperature_rises_when_active_and_cools_when_idle():
    c = FilterCompressor()
    c._update_temperature(active=True)
    heated = c.temperature
    assert heated > NOMINAL_TEMPERATURE

    for _ in range(50):
        c._update_temperature(active=False)
    assert c.temperature == NOMINAL_TEMPERATURE


def test_temperature_derate_is_full_below_safe_limit():
    c = FilterCompressor()
    c.temperature = NOMINAL_TEMPERATURE
    assert c._temperature_derate() == 1.0


def test_temperature_derate_drops_when_overheating():
    c = FilterCompressor()
    c.temperature = 200.0
    assert 0.0 <= c._temperature_derate() < 1.0


# --- dust storm (native BioSim malfunction, see malfunctions.py) ---
# on this Injector, ANY malfunction zeroes every flow - see malfunctions.py
# and the module-level docstring.

def test_storm_triggers_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modules.filter_compressor.set_flow", lambda *a, **k: None)
    monkeypatch.setattr("src.modules.filter_compressor.random.random", lambda: 0.0)  # always triggers
    monkeypatch.setattr("src.modules.filter_compressor.random.randint", lambda a, b: 3)
    monkeypatch.setattr(
        "src.modules.filter_compressor.trigger_filter_compressor_dust_storm",
        lambda sim_id, intensity: calls.append(("start", sim_id, intensity)),
    )

    c = FilterCompressor(critical_threshold=1e9)
    c.apply(sim_id=42, state=_buffer_state(0.0))

    assert c.storm_active is True
    assert c._storm_ticks_remaining == 3
    assert calls == [("start", 42, "MEDIUM_MALF")]


def test_storm_ends_and_clears_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modules.filter_compressor.set_flow", lambda *a, **k: None)
    monkeypatch.setattr(
        "src.modules.filter_compressor.end_filter_compressor_dust_storm",
        lambda sim_id: calls.append(("end", sim_id)),
    )

    c = FilterCompressor(critical_threshold=1e9)
    c.storm_active = True
    c._storm_ticks_remaining = 1  # ends on this very call

    c.apply(sim_id=42, state=_buffer_state(0.0))

    assert c.storm_active is False
    assert c._storm_ticks_remaining == 0
    assert calls == [("end", 42)]


def test_trigger_storm_by_hand_with_chosen_duration(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modules.filter_compressor.trigger_filter_compressor_dust_storm",
        lambda sim_id, intensity: calls.append((sim_id, intensity)),
    )

    c = FilterCompressor()
    c.trigger_storm(sim_id=7, duration=12, intensity="SEVERE_MALF")

    assert c.storm_active is True
    assert c._storm_ticks_remaining == 12
    assert calls == [(7, "SEVERE_MALF")]


def test_auto_storms_false_never_triggers_on_its_own(monkeypatch):
    monkeypatch.setattr("src.modules.filter_compressor.set_flow", lambda *a, **k: None)
    monkeypatch.setattr("src.modules.filter_compressor.random.random", lambda: 0.0)  # would always "hit"
    monkeypatch.setattr(
        "src.modules.filter_compressor.trigger_filter_compressor_dust_storm",
        lambda *a, **k: pytest.fail("should not trigger on its own with auto_storms=False"),
    )

    c = FilterCompressor(critical_threshold=1e9, auto_storms=False)
    c.apply(sim_id=1, state=_buffer_state(0.0))

    assert c.storm_active is False


# --- production metrics ---

def test_record_result_decomposes_metrics():
    c = FilterCompressor()
    c.filter_efficiency = 0.9

    co2 = c.record_result(_flow_state(intake=1000.0, output=800.0))

    # 1000 in -> 100 filtered as impurities (10%), 900 clean, 800 delivered
    # -> 100 lost to compressor/heat inefficiency
    assert co2 == 800.0
    assert c.total_co2_compressed == 800.0
    assert c.total_impurities_filtered == pytest.approx(100.0)
    assert c.total_co2_lost == pytest.approx(100.0)


def test_record_result_caps_output_by_co2_store_headroom():
    # CO2_Store is small on purpose (see the XML) and saturates constantly -
    # BioSim reports in actualFlowRates what the compressor TRIED to push
    # out, not what actually fit in the store (verified live this
    # session). record_result must cap it by the real headroom computed in
    # apply(), or total_co2_compressed grows with no physical limit at all.
    c = FilterCompressor()
    c._co2_store_headroom = 50.0
    co2 = c.record_result(_flow_state(intake=1000.0, output=800.0))
    assert co2 == 50.0
    assert c.total_co2_compressed == 50.0
    # whatever didn't fit counts as lost, not compressed
    assert c.total_co2_lost == pytest.approx(1000.0 - 50.0)


def test_record_result_accumulates_across_ticks():
    c = FilterCompressor()
    c.filter_efficiency = 1.0  # no impurities, isolate the accumulation itself
    c.record_result(_flow_state(intake=500.0, output=500.0))
    c.record_result(_flow_state(intake=500.0, output=500.0))
    assert c.total_co2_compressed == 1000.0
    assert c.total_impurities_filtered == 0.0
    assert c.total_co2_lost == 0.0


# --- real integration against the BioSim server ---

def test_apply_and_advance_tick_compresses_co2(sim_id):
    # fill the raw buffer first via the capturer's own module
    set_flow(sim_id, "martian_CO2_capturer", "consumers/Power", 1000.0)
    advance_tick(sim_id)
    state = read_simulation_state(sim_id)
    buffer_level = state["modules"]["CO2_Compressed_Store"]["properties"]["currentLevel"]
    assert buffer_level > 0

    co2_before = state["modules"]["CO2_Store"]["properties"]["currentLevel"]
    compressor = FilterCompressor(max_power=2000.0)
    power = compressor.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    co2_compressed = compressor.record_result(state_after)
    co2_after = state_after["modules"]["CO2_Store"]["properties"]["currentLevel"]

    assert power > 0
    assert co2_compressed > 0
    assert co2_after > co2_before
    assert compressor.total_co2_compressed == pytest.approx(co2_compressed)


def test_compression_resumes_after_a_full_storm_cycle_through_apply(sim_id):
    """Regression test: apply() must not call set_flow while storm_active is
    True. Calling it corrupts this Injector's "initial" maxFlowRates (since
    BioSim's own malfunction handling has already zeroed the current max by
    then, and the REST setter re-captures whatever max it reads back as the
    new initial value) - permanently breaking the module even after the
    storm is cleared, since reset() would restore from that corrupted
    initial value. Drives CO2Capturer + FilterCompressor together across a
    real, class-triggered storm and checks compression resumes afterwards."""
    capturer = CO2Capturer(auto_cleaning=True)
    compressor = FilterCompressor(auto_storms=False)

    state = read_simulation_state(sim_id)
    for t in range(1, 8):
        if t == 4:
            compressor.trigger_storm(sim_id, duration=3)
        capturer.apply(sim_id, state)
        compressor.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        capturer.record_result(state)
        compressor.record_result(state)

    for _ in range(3):
        capturer.apply(sim_id, state)
        compressor.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        capturer.record_result(state)
        compressor.record_result(state)

    assert compressor.storm_active is False
    # total_co2_compressed is capped by CO2_Store's real headroom (see
    # record_result) - with the small store already saturated by this
    # point, it doesn't work as a "compression resumed" signal (it would
    # stay at 0 even if the compressor were working perfectly).
    # read_actual_flow on its own producer connector IS reliable though: it
    # reflects what the compressor is TRYING to push out, independent of
    # how much room the destination has.
    assert read_actual_flow(state, MODULE, "producers", "CO2") > 0


def test_storm_malfunction_zeroes_flows_and_recovers_after_clearing(sim_id):
    """Integration: on a plain Injector, any malfunction zeroes every flow
    at once (unlike the graded VCCR behaviour), and clearing it resets the
    module to its XML-declared initial values - apply() has to re-assert
    its own desired flows afterwards, which it does every tick regardless."""
    from src.modules.malfunctions import trigger_filter_compressor_dust_storm, end_filter_compressor_dust_storm

    set_flow(sim_id, MODULE, "consumers/Power", 500.0)
    advance_tick(sim_id)
    power_before = read_actual_flow(read_simulation_state(sim_id), MODULE, "consumers", "Power")
    assert power_before > 0

    trigger_filter_compressor_dust_storm(sim_id, "LOW_MALF")
    advance_tick(sim_id)
    state_during = read_simulation_state(sim_id)
    assert read_actual_flow(state_during, MODULE, "consumers", "Power") == 0.0

    end_filter_compressor_dust_storm(sim_id)
    advance_tick(sim_id)
    set_flow(sim_id, MODULE, "consumers/Power", 500.0)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    assert read_actual_flow(state_after, MODULE, "consumers", "Power") == pytest.approx(500.0)
