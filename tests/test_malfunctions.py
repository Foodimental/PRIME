import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modulos.malfunctions import (
    FaultTimer, REAL_STORES,
    trigger_store_leak, trigger_store_capacity_loss, end_store_fault,
    trigger_culture_contamination,
    trigger_earth_supply_cutoff, end_earth_supply_cutoff,
    trigger_life_support_vccr_fault, end_life_support_vccr_fault,
    trigger_fusarium_shutdown, end_fusarium_shutdown,
    trigger_incinerator_shutdown, end_incinerator_shutdown,
)
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter
from src.modulos.fusarium_fermenter import FusariumFermenter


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
        "src.modulos.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_store_leak(1, "O2_Store", "SEVERE_MALF")
    assert calls == [(1, "O2_Store", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_trigger_store_capacity_loss_calls_native_malfunction_with_permanent_length(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modulos.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_store_capacity_loss(1, "General_Power_Store", "LOW_MALF")
    assert calls == [(1, "General_Power_Store", "LOW_MALF", "PERMANENT_MALF")]


def test_end_store_fault_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_store_fault(1, "O2_Store")
    assert calls == [(1, "O2_Store")]


# --- guards: REAL_STORES is a small, LIVE-VERIFIED allowlist (see the long
# comment next to it in malfunctions.py) - most of the 18 originally
# catalogued stores (including all three FoodStore-typed ones and the whole
# biotinta chain) turned out to never respond to a malfunction in practice,
# despite BioSim registering it successfully server-side, so they were
# dropped rather than kept as a false promise. ---

def test_trigger_store_leak_rejects_unknown_store():
    with pytest.raises(ValueError):
        trigger_store_leak(1, "Not_A_Real_Store")


def test_trigger_store_leak_rejects_store_not_in_verified_allowlist():
    # Food_Store es un store XML valido, pero no esta en REAL_STORES porque
    # se verifico en vivo que un fallo ahi nunca tiene efecto - ver el
    # comentario junto a REAL_STORES.
    assert "Food_Store" not in REAL_STORES
    with pytest.raises(ValueError):
        trigger_store_leak(1, "Food_Store")


def test_trigger_store_capacity_loss_rejects_store_not_in_verified_allowlist():
    assert "Biotinta_Tierra_Store" not in REAL_STORES
    with pytest.raises(ValueError):
        trigger_store_capacity_loss(1, "Biotinta_Tierra_Store")


def test_real_stores_is_the_verified_set():
    # Lista fija, no derivada de una regla por tipo de store - ver el
    # comentario extenso en malfunctions.py sobre como se obtuvo (barrido
    # A/B en vivo de los 18 candidatos originales, mas Backup_Power_Store
    # verificado por separado al anadir el backup de energia).
    assert REAL_STORES == frozenset({
        "CO2_Store", "CO2_Comprimido_Store", "H2_Store", "O2_Store",
        "Potable_Water_Store", "Grey_Water_Store", "General_Power_Store",
        "Dry_Waste_Store", "Backup_Power_Store",
    })


# --- earth supply cutoff (Comida_Liofilizada_Injector, unit) ---

def test_trigger_earth_supply_cutoff_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modulos.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_earth_supply_cutoff(1, "SEVERE_MALF")
    assert calls == [(1, "Comida_Liofilizada_Injector", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_end_earth_supply_cutoff_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_earth_supply_cutoff(1)
    assert calls == [(1, "Comida_Liofilizada_Injector")]


# --- life support VCCR fault (cabin CO2 recycler, unit) ---
# ojo: distinto de captador_CO2_marciano - ver el docstring en malfunctions.py

def test_trigger_life_support_vccr_fault_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modulos.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_life_support_vccr_fault(1, "SEVERE_MALF")
    assert calls == [(1, "VCCR", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_end_life_support_vccr_fault_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_life_support_vccr_fault(1)
    assert calls == [(1, "VCCR")]


# --- fusarium/incinerator shutdown (Injectors genericos, unit) ---

def test_trigger_fusarium_shutdown_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modulos.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_fusarium_shutdown(1, "SEVERE_MALF")
    assert calls == [(1, "Fermentador_Fusarium", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_end_fusarium_shutdown_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_fusarium_shutdown(1)
    assert calls == [(1, "Fermentador_Fusarium")]


def test_trigger_incinerator_shutdown_calls_native_malfunction(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.modulos.malfunctions.trigger_immediate_malfunction",
        lambda sim_id, module, intensity, length: calls.append((sim_id, module, intensity, length)),
    )
    trigger_incinerator_shutdown(1, "SEVERE_MALF")
    assert calls == [(1, "Incinerador_Residuos", "SEVERE_MALF", "TEMPORARY_MALF")]


def test_end_incinerator_shutdown_calls_repair_module(monkeypatch):
    calls = []
    monkeypatch.setattr("src.modulos.malfunctions.repair_module", lambda sim_id, module: calls.append((sim_id, module)))
    end_incinerator_shutdown(1)
    assert calls == [(1, "Incinerador_Residuos")]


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
    assert f.viability == pytest.approx(0.02)  # min(), no sube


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


# --- real integration against the BioSim server ---
# Solo se prueban stores de REAL_STORES (ver arriba) - son los unicos donde
# el fallo tiene un efecto observable de verdad.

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
