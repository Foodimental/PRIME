import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modulos.procesado_biotinta import (
    ProcesadoBiotinta, MODULE,
    MAX_BIOMASS_THROUGHPUT, PHB_RATIO_TARGET, INSITU_YIELD,
    PROCESSING_PAUSE_THRESHOLD,
)
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter
from src.modulos.fusarium_fermenter import FusariumFermenter


def _state(f2=10000.0, phb=10000.0, water=50000.0, power=100000.0):
    return {
        "modules": {
            "Biomasa_Fusarium_Store": {"properties": {"currentLevel": f2}},
            "PHB_Store": {"properties": {"currentLevel": phb}},
            "Grey_Water_Store": {"properties": {"currentLevel": water}},
            "General_Power_Store": {"properties": {"currentLevel": power}},
        }
    }


def _harvest_state(insitu=0.0):
    return {
        "modules": {
            MODULE: {
                "producers": [{"type": "Biomass", "rates": {"actualFlowRates": [insitu]}}],
            },
        }
    }


# --- centrifugado (unit, no server) ---

def test_centrifugar_at_full_availability_hits_max_throughput():
    p = ProcesadoBiotinta()
    f2_actual, phb_actual, water_actual, water_recovered, power_actual, concentrated = p._centrifugar(
        f2_available=10000.0, phb_available=10000.0, water_available=10000.0, power_available=100000.0)
    assert f2_actual == pytest.approx(MAX_BIOMASS_THROUGHPUT)
    assert phb_actual == pytest.approx(MAX_BIOMASS_THROUGHPUT * PHB_RATIO_TARGET)
    assert water_recovered > water_actual  # deshidratacion neta positiva
    assert concentrated == pytest.approx(f2_actual + phb_actual)


def test_centrifugar_scales_down_when_phb_scarce():
    p = ProcesadoBiotinta()
    f2_actual, phb_actual, *_ = p._centrifugar(
        f2_available=10000.0, phb_available=0.1, water_available=10000.0, power_available=100000.0)
    assert phb_actual == pytest.approx(0.1)
    assert f2_actual < MAX_BIOMASS_THROUGHPUT  # el escaso PHB limita tambien el F2 procesado


def test_tratar_termicamente_applies_mass_loss():
    p = ProcesadoBiotinta()
    assert p._tratar_termicamente(100.0) == pytest.approx(100.0 * INSITU_YIELD)


# --- control: pausa, viscosidad (via apply(), sin servidor) ---

def test_processing_pauses_when_f2_below_threshold(monkeypatch):
    monkeypatch.setattr("src.modulos.procesado_biotinta.set_flow", lambda *a, **k: None)
    p = ProcesadoBiotinta()
    p.apply(sim_id=1, state=_state(f2=PROCESSING_PAUSE_THRESHOLD - 1))
    assert p.processing_paused is True


def test_processing_runs_when_f2_above_threshold(monkeypatch):
    monkeypatch.setattr("src.modulos.procesado_biotinta.set_flow", lambda *a, **k: None)
    p = ProcesadoBiotinta()
    p.apply(sim_id=1, state=_state(f2=PROCESSING_PAUSE_THRESHOLD + 1))
    assert p.processing_paused is False


def test_viscosity_rises_toward_one_when_phb_ratio_matches_recipe(monkeypatch):
    monkeypatch.setattr("src.modulos.procesado_biotinta.set_flow", lambda *a, **k: None)
    p = ProcesadoBiotinta()
    p.viscosidad = 0.5
    p.apply(sim_id=1, state=_state(f2=10000.0, phb=10000.0))  # PHB abundante -> ratio de receta alcanzado
    assert p.viscosidad > 0.5


def test_viscosity_falls_toward_zero_when_phb_scarce(monkeypatch):
    monkeypatch.setattr("src.modulos.procesado_biotinta.set_flow", lambda *a, **k: None)
    p = ProcesadoBiotinta()
    p.viscosidad = 1.0
    p.apply(sim_id=1, state=_state(f2=10000.0, phb=0.01))
    assert p.viscosidad < 1.0


# --- fallo de esterilizacion (fallo puro Python, techo de viscosidad) ---

def test_trigger_under_sterilization_starts_the_timer():
    p = ProcesadoBiotinta()
    p.trigger_under_sterilization(duration=5, ceiling=0.30)
    assert p._sterilization_fault.active is True
    assert p._sterilization_fault.ticks_remaining == 5
    assert p.viscosidad_fault_ceiling == 0.30


def test_apply_caps_viscosity_while_fault_active(monkeypatch):
    monkeypatch.setattr("src.modulos.procesado_biotinta.set_flow", lambda *a, **k: None)
    p = ProcesadoBiotinta()
    p.viscosidad = 0.9  # ya alta, receta ideal en marcha
    p.trigger_under_sterilization(duration=10, ceiling=0.30)

    p.apply(sim_id=1, state=_state())

    assert p.viscosidad <= 0.30


def test_viscosity_ceiling_lifts_after_fault_expires(monkeypatch):
    monkeypatch.setattr("src.modulos.procesado_biotinta.set_flow", lambda *a, **k: None)
    p = ProcesadoBiotinta()
    p.viscosidad = 0.9
    p.trigger_under_sterilization(duration=3, ceiling=0.30)

    p.apply(sim_id=1, state=_state())
    assert p._sterilization_fault.active is True
    assert p.viscosidad <= 0.30

    p.apply(sim_id=1, state=_state())
    assert p._sterilization_fault.active is True
    assert p.viscosidad <= 0.30

    p.apply(sim_id=1, state=_state())  # expires on this very call - same
    # precedent as FilterCompressor's storm timer: the expiring tick itself
    # already runs with the fault cleared (see test_storm_ends_and_clears_
    # malfunction in test_filter_compressor.py)
    assert p._sterilization_fault.active is False
    assert p.viscosidad_fault_ceiling is None

    # sin techo activo, la viscosidad puede volver a subir hacia la receta
    viscosidad_after_expiry = p.viscosidad
    for _ in range(20):
        p.apply(sim_id=1, state=_state())
    assert p.viscosidad > viscosidad_after_expiry


def test_columns_report_sterilization_fault_state():
    p = ProcesadoBiotinta()
    assert p.columns()["steril"] is False
    p.trigger_under_sterilization(duration=5)
    assert p.columns()["steril"] is True


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    p = ProcesadoBiotinta()
    insitu = p.record_result(_harvest_state(insitu=7.5))
    assert insitu == 7.5
    assert p.total_insitu_producida == 7.5


# --- real integration against the BioSim server ---

def test_apply_and_advance_tick_reaches_insitu_store(sim_id):
    # Cascada F1 -> F2 -> Biotinta: F1 cosecha Biomasa+PHB, F2 consume la
    # Biomasa de F1 y produce micoproteina, y solo entonces ProcesadoBiotinta
    # tiene sustrato real (Biomasa_F2 + PHB) para centrifugar.
    f1 = CupriavidusFermenter(ticks_per_batch=1)
    state = read_simulation_state(sim_id)
    for _ in range(5):
        f1.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f1.record_result(state)

    # F2's own culture starts at a 5kg inoculum and ramps up slowly, so it
    # takes a while to clear PROCESSING_PAUSE_THRESHOLD (5kg of Biomasa_F2).
    f2 = FusariumFermenter()
    for _ in range(60):
        f2.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f2.record_result(state)

    assert state["modules"]["Biomasa_Fusarium_Store"]["properties"]["currentLevel"] > PROCESSING_PAUSE_THRESHOLD

    p = ProcesadoBiotinta()
    insitu_store_before = state["modules"]["Biotinta_Insitu_Store"]["properties"]["currentLevel"]

    p.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    p.record_result(state_after)

    assert p.processing_paused is False
    assert p.total_insitu_producida > 0
    assert state_after["modules"]["Biotinta_Insitu_Store"]["properties"]["currentLevel"] > insitu_store_before
