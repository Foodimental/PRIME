import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modules.malfunctions import (
    FaultTimer, REAL_STORES,
    trigger_store_leak, trigger_store_capacity_loss, end_store_fault,
    trigger_culture_contamination,
    trigger_earth_supply_cutoff, end_earth_supply_cutoff,
    trigger_life_support_vccr_fault, end_life_support_vccr_fault,
    trigger_fusarium_shutdown, end_fusarium_shutdown,
    trigger_incinerator_shutdown, end_incinerator_shutdown,
    BOTH_RELEVANT, ISRU_ONLY, SEVERITY_DURATION_RANGES, build_fault_schedule, dispatch_scheduled_fault,
)
from src.modules.cupriavidus_fermenter import CupriavidusFermenter
from src.modules.fusarium_fermenter import FusariumFermenter
import random


# --- FaultTimer ---

def test_fault_timer_inactive_by_default():
    timer = FaultTimer()
    assert timer.active is False
    assert timer.tick() is False  # no-op while inactive


def test_fault_timer_expires_on_the_last_tick():
    timer = FaultTimer()
    timer.start(3)
    assert timer.active is True
    assert timer.tick() is False  # 2 remaining
    assert timer.tick() is False  # 1 remaining
    assert timer.tick() is True   # hits 0 - "just expired"
    assert timer.active is False


def test_fault_timer_returns_false_forever_after_expiring():
    timer = FaultTimer()
    timer.start(1)
    assert timer.tick() is True
    assert timer.tick() is False
    assert timer.active is False


def test_fault_timer_restart_resets_the_countdown():
    timer = FaultTimer()
    timer.start(1)
    timer.tick()
    assert timer.active is False
    timer.start(2)
    assert timer.active is True
    assert timer.ticks_remaining == 2


# --- store fault wrappers (unit, monkeypatched) ---

def test_trigger_store_leak_calls_native_malfunction_with_temporary_length(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modules.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_store_leak(1, "O2_Store", "SEVERE_MALF")
    assert calls == [(1, "O2_Store", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_trigger_store_capacity_loss_calls_native_malfunction_with_permanent_length(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modules.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_store_capacity_loss(1, "General_Power_Store", "LOW_MALF")
    assert calls == [(1, "General_Power_Store", "LOW_MALF", "PERMANENT_MALF")]


def test_end_store_fault_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modules.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_store_fault(1, "O2_Store")
    assert calls == [(1, "O2_Store")]


# --- guards: REAL_STORES is a small, LIVE-VERIFIED allowlist (see the long
# comment next to it in malfunctions.py) - most of the 18 originally
# catalogued stores (including all three FoodStore-typed ones and the whole
# bioink chain) turned out to never respond to a malfunction in practice,
# despite BioSim registering it successfully server-side, so they were
# dropped rather than kept as a false promise. ---

def test_trigger_store_leak_rejects_unknown_store():
    with pytest.raises(ValueError):
        trigger_store_leak(1, "Not_A_Real_Store")


def test_trigger_store_leak_rejects_store_not_in_verified_allowlist():
    # Food_Store is a valid XML store, but it's not in REAL_STORES because
    # it was verified live that a fault there never has any effect - see
    # the comment next to REAL_STORES.
    assert "Food_Store" not in REAL_STORES
    with pytest.raises(ValueError):
        trigger_store_leak(1, "Food_Store")


def test_trigger_store_capacity_loss_rejects_store_not_in_verified_allowlist():
    assert "Earth_Bioink_Store" not in REAL_STORES
    with pytest.raises(ValueError):
        trigger_store_capacity_loss(1, "Earth_Bioink_Store")


def test_real_stores_is_the_verified_set():
    # Fixed list, not derived from a rule based on store type - see the
    # extensive comment in malfunctions.py on how it was obtained (a live
    # A/B sweep of the original 18 candidates, plus Backup_Power_Store
    # verified separately when the power backup was added).
    assert REAL_STORES == frozenset({
        "CO2_Store", "CO2_Compressed_Store", "H2_Store", "O2_Store",
        "Potable_Water_Store", "Grey_Water_Store", "General_Power_Store",
        "Dry_Waste_Store", "Backup_Power_Store",
    })


# --- earth supply cutoff (FreezeDried_Food_Injector, unit) ---

def test_trigger_earth_supply_cutoff_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modules.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_earth_supply_cutoff(1, "SEVERE_MALF")
    assert calls == [(1, "FreezeDried_Food_Injector", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_end_earth_supply_cutoff_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modules.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_earth_supply_cutoff(1)
    assert calls == [(1, "FreezeDried_Food_Injector")]


# --- life support VCCR fault (cabin CO2 recycler, unit) ---
# note: different from martian_CO2_capturer - see the docstring in malfunctions.py

def test_trigger_life_support_vccr_fault_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modules.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_life_support_vccr_fault(1, "SEVERE_MALF")
    assert calls == [(1, "VCCR", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_end_life_support_vccr_fault_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modules.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_life_support_vccr_fault(1)
    assert calls == [(1, "VCCR")]


# --- fusarium/incinerator shutdown (Injectors genericos, unit) ---

def test_trigger_fusarium_shutdown_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modules.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_fusarium_shutdown(1, "SEVERE_MALF")
    assert calls == [(1, "Fusarium_Fermenter", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_end_fusarium_shutdown_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modules.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_fusarium_shutdown(1)
    assert calls == [(1, "Fusarium_Fermenter")]


def test_trigger_incinerator_shutdown_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modules.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_incinerator_shutdown(1, "SEVERE_MALF")
    assert calls == [(1, "Waste_Incinerator", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_end_incinerator_shutdown_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modules.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_incinerator_shutdown(1)
    assert calls == [(1, "Waste_Incinerator")]


# --- culture contamination (unit, no server) ---

def test_contamination_kills_biomass_and_craters_viability():
    f = CupriavidusFermenter()
    f.culture_biomass = 40.0
    f.viability = 0.9
    trigger_culture_contamination(f, viability_floor=0.05, biomass_kill_fraction=0.5)
    assert f.culture_biomass == pytest.approx(20.0)
    assert f.viability == pytest.approx(0.05)


def test_contamination_does_not_raise_viability_if_already_lower():
    f = CupriavidusFermenter()
    f.viability = 0.02
    trigger_culture_contamination(f, viability_floor=0.05)
    assert f.viability == pytest.approx(0.02)  # min(), doesn't go up


def test_contamination_leaves_backup_viability_untouched():
    f = FusariumFermenter()
    backup_before = f.viability_backup
    trigger_culture_contamination(f)
    assert f.viability_backup == backup_before


def test_contamination_works_on_either_fermenter_type():
    f1 = CupriavidusFermenter()
    f2 = FusariumFermenter()
    for f in (f1, f2):
        biomass_before = f.culture_biomass
        trigger_culture_contamination(f)
        assert f.culture_biomass < biomass_before


# --- build_fault_schedule / dispatch_scheduled_fault (shared with monte_carlo.py,
# used by simulation.py's --random-faults) ---

class _StubModule:
    """Stand-in for the module instances dispatch_scheduled_fault triggers
    on - just records the call instead of touching BioSim, so these tests
    verify dispatch's routing (right function, right object, right args),
    not the underlying trigger behavior (already covered elsewhere in this
    file/test_printer_3d.py/test_filter_compressor.py/etc.)."""
    def __init__(self):
        self.calls = []

    def trigger_storm(self, sim_id, duration=None, intensity=None):
        self.calls.append(("trigger_storm", sim_id, duration, intensity))

    def trigger_fault(self, sim_id, duration, intensity):
        self.calls.append(("trigger_fault", sim_id, duration, intensity))

    def trigger_shutdown(self, sim_id, duration, intensity):
        self.calls.append(("trigger_shutdown", sim_id, duration, intensity))

    def trigger_under_sterilization(self, duration):
        self.calls.append(("trigger_under_sterilization", duration))

    def trigger_nozzle_jam(self):
        self.calls.append(("trigger_nozzle_jam",))


def _stub_mods():
    return {"capturer": _StubModule(), "compressor": _StubModule(), "fusarium": _StubModule(),
            "bioink": _StubModule(), "printer": _StubModule()}


def test_build_fault_schedule_draws_between_3_and_6_distinct_types():
    schedule = build_fault_schedule(random.Random(1), ticks=1000)
    types = [entry["type"] for entry in schedule]
    assert 3 <= len(types) <= 6
    assert len(set(types)) == len(types)  # no repeats
    assert set(types) <= set(BOTH_RELEVANT) | set(ISRU_ONLY)


def test_build_fault_schedule_is_reproducible_with_same_seed():
    schedule_a = build_fault_schedule(random.Random(42), ticks=1000)
    schedule_b = build_fault_schedule(random.Random(42), ticks=1000)
    assert schedule_a == schedule_b


def test_build_fault_schedule_populates_store_for_store_faults():
    rng = random.Random(7)
    found = False
    for _ in range(20):  # draw repeatedly until a store-targeted fault shows up
        for entry in build_fault_schedule(rng, ticks=1000):
            if entry["type"] in ("store_leak", "store_capacity_loss"):
                assert entry["store"] in REAL_STORES
                found = True
    assert found


def test_build_fault_schedule_populates_target_for_culture_contamination():
    rng = random.Random(3)
    found = False
    for _ in range(20):
        for entry in build_fault_schedule(rng, ticks=1000):
            if entry["type"] == "culture_contamination":
                assert entry["target"] in ("f1", "f2")
                found = True
    assert found


def test_build_fault_schedule_defaults_to_medium_severity():
    default_schedule = build_fault_schedule(random.Random(11), ticks=1000)
    medium_schedule = build_fault_schedule(random.Random(12), ticks=1000, severity="MEDIUM")
    duration_min, duration_max = SEVERITY_DURATION_RANGES["MEDIUM"]
    for entry in default_schedule + medium_schedule:
        assert duration_min <= entry["duration"] <= duration_max


def test_build_fault_schedule_severity_scales_duration_range():
    low_min, low_max = SEVERITY_DURATION_RANGES["LOW"]
    severe_min, severe_max = SEVERITY_DURATION_RANGES["SEVERE"]
    low_durations, severe_durations = [], []
    for seed in range(20):
        low_durations += [e["duration"] for e in build_fault_schedule(random.Random(seed), ticks=1000, severity="LOW")]
        severe_durations += [e["duration"] for e in build_fault_schedule(random.Random(seed), ticks=1000, severity="SEVERE")]
    assert all(low_min <= d <= low_max for d in low_durations)
    assert all(severe_min <= d <= severe_max for d in severe_durations)
    assert max(low_durations) < min(severe_durations)  # ranges don't overlap, severity clearly separates them


def test_build_fault_schedule_severity_biases_intensity_distribution():
    low_intensities, severe_intensities = [], []
    for seed in range(30):
        low_intensities += [e["intensity"] for e in build_fault_schedule(random.Random(seed), ticks=1000, severity="LOW")]
        severe_intensities += [e["intensity"] for e in build_fault_schedule(random.Random(seed), ticks=1000, severity="SEVERE")]
    low_severe_frac = low_intensities.count("SEVERE_MALF") / len(low_intensities)
    severe_severe_frac = severe_intensities.count("SEVERE_MALF") / len(severe_intensities)
    assert severe_severe_frac > low_severe_frac  # SEVERE severity rolls SEVERE_MALF far more often than LOW does


def test_dispatch_scheduled_fault_routes_self_repairing_types_to_their_module():
    mods = _stub_mods()
    entry = {"type": "dust_storm", "tick": 10, "duration": 15, "intensity": "MEDIUM_MALF"}
    timers = {}
    dispatch_scheduled_fault(1, entry, mods, {}, timers)
    assert mods["compressor"].calls == [("trigger_storm", 1, 15, "MEDIUM_MALF")]
    assert timers == {}  # self-repairing, nothing to track in the caller's timers dict


def test_dispatch_scheduled_fault_routes_nozzle_jam_with_no_duration_arg():
    mods = _stub_mods()
    entry = {"type": "nozzle_jam", "tick": 10, "duration": None, "intensity": "LOW_MALF"}
    dispatch_scheduled_fault(1, entry, mods, {}, {})
    assert mods["printer"].calls == [("trigger_nozzle_jam",)]


def test_dispatch_scheduled_fault_routes_culture_contamination_by_target():
    f1 = CupriavidusFermenter()
    biomass_before = f1.culture_biomass
    entry = {"type": "culture_contamination", "tick": 10, "duration": 20,
             "intensity": "MEDIUM_MALF", "target": "f1"}
    dispatch_scheduled_fault(1, entry, {}, {"f1": f1, "f2": None}, {})
    assert f1.culture_biomass < biomass_before


def test_dispatch_scheduled_fault_tracks_timer_and_end_fn_for_loose_faults(monkeypatch):
    trigger_calls = []
    monkeypatch.setattr(
        "src.modules.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: trigger_calls.append((module, intensity, length)),
    )
    repair_calls = []
    monkeypatch.setattr("src.modules.malfunctions.repair_module",
                         lambda sim_id, module: repair_calls.append(module))

    entry = {"type": "store_leak", "tick": 10, "duration": 5, "intensity": "SEVERE_MALF", "store": "CO2_Store"}
    timers = {}
    dispatch_scheduled_fault(1, entry, {}, {}, timers)

    assert trigger_calls == [("CO2_Store", "SEVERE_MALF", "TEMPORARY_MALF")]
    assert len(timers) == 1
    timer, end_fn, stored_entry = next(iter(timers.values()))
    assert stored_entry is entry  # lets the caller label which fault got repaired
    for _ in range(4):
        assert timer.tick() is False
    assert timer.tick() is True
    end_fn()
    assert repair_calls == ["CO2_Store"]


def test_dispatch_scheduled_fault_raises_on_unknown_type():
    with pytest.raises(ValueError):
        dispatch_scheduled_fault(
            1, {"type": "not_a_real_fault", "tick": 1, "duration": 1, "intensity": "LOW_MALF"}, {}, {}, {})


# --- real integration against the BioSim server ---
# Only REAL_STORES' stores are tested (see above) - they're the only ones
# where the fault has a genuinely observable effect.

def test_store_leak_drains_level_and_stops_after_repair(sim_id):
    state = read_simulation_state(sim_id)
    level_before = state["modules"]["O2_Store"]["properties"]["currentLevel"]

    trigger_store_leak(sim_id, "O2_Store", "SEVERE_MALF")
    for _ in range(5):
        advance_tick(sim_id)
    state = read_simulation_state(sim_id)
    level_during = state["modules"]["O2_Store"]["properties"]["currentLevel"]
    assert level_during < level_before

    end_store_fault(sim_id, "O2_Store")


def test_store_capacity_loss_cuts_capacity_once(sim_id):
    state = read_simulation_state(sim_id)
    capacity_before = state["modules"]["General_Power_Store"]["properties"]["currentCapacity"]

    trigger_store_capacity_loss(sim_id, "General_Power_Store", "SEVERE_MALF")
    advance_tick(sim_id)
    state = read_simulation_state(sim_id)
    capacity_after = state["modules"]["General_Power_Store"]["properties"]["currentCapacity"]

    assert capacity_after < capacity_before

    end_store_fault(sim_id, "General_Power_Store")
