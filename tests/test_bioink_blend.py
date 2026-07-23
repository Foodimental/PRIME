import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modules.bioink_blend import (
    BioinkBlend, MODULE_INSITU, MODULE_EARTH,
    RATIO_INSITU_TARGET, EARTH_CRITICAL_THRESHOLD, EMERGENCY_RATIO_INSITU,
    DEGAS_LOSS_FRACTION,
)
from src.modules.bioink_processing import BioinkProcessing
from src.modules.cupriavidus_fermenter import CupriavidusFermenter
from src.modules.fusarium_fermenter import FusariumFermenter


class _StubProcesado:
    """Stand-in for BioinkProcessing exposing just what BioinkBlend
    reads from it (.viscosity), so these tests don't need to run the
    upstream centrifugado stage."""
    def __init__(self, viscosity=1.0):
        self.viscosity = viscosity


def _state(insitu=10000.0, tierra=10000.0, power=100000.0):
    return {
        "modules": {
            "Insitu_Bioink_Store": {"properties": {"currentLevel": insitu}},
            "Earth_Bioink_Store": {"properties": {"currentLevel": tierra}},
            "General_Power_Store": {"properties": {"currentLevel": power}},
        }
    }


def _harvest_state(insitu_biotinta=0.0, tierra_biotinta=0.0):
    return {
        "modules": {
            MODULE_INSITU: {
                "producers": [{"type": "Biomass", "rates": {"actualFlowRates": [insitu_biotinta]}}],
            },
            MODULE_EARTH: {
                "producers": [{"type": "Biomass", "rates": {"actualFlowRates": [tierra_biotinta]}}],
            },
        }
    }


# --- mezclado + homogeneizado (unit, no server) ---

def test_mezclar_tierra_respects_target_ratio_when_unconstrained():
    m = BioinkBlend(_StubProcesado())
    insitu_actual, earth_actual, power_actual, blended = m._blend_earth(
        insitu_available=10000.0, earth_available=10000.0, power_available=100000.0,
        insitu_ratio_target=RATIO_INSITU_TARGET)
    assert insitu_actual / blended == pytest.approx(RATIO_INSITU_TARGET, rel=1e-6)


def test_mezclar_tierra_scales_down_when_tierra_scarce():
    m = BioinkBlend(_StubProcesado())
    insitu_actual, earth_actual, power_actual, blended = m._blend_earth(
        insitu_available=10000.0, earth_available=0.1, power_available=100000.0,
        insitu_ratio_target=RATIO_INSITU_TARGET)
    assert earth_actual == pytest.approx(0.1)


def test_homogeneizar_applies_degassing_loss():
    m = BioinkBlend(_StubProcesado())
    assert m._homogenize(100.0) == pytest.approx(100.0 * (1 - DEGAS_LOSS_FRACTION))


# --- control: emergencia, calidad (via apply(), sin servidor) ---

def test_emergency_mode_when_tierra_critical(monkeypatch):
    monkeypatch.setattr("src.modules.bioink_blend.set_flow", lambda *a, **k: None)
    m = BioinkBlend(_StubProcesado())
    m.apply(sim_id=1, state=_state(tierra=EARTH_CRITICAL_THRESHOLD - 1, insitu=10000.0))
    assert m.emergency_mode is True
    assert m.insitu_ratio > RATIO_INSITU_TARGET  # se prioriza in-situ sobre la fraccion terrestre escasa


def test_no_emergency_when_tierra_healthy(monkeypatch):
    monkeypatch.setattr("src.modules.bioink_blend.set_flow", lambda *a, **k: None)
    m = BioinkBlend(_StubProcesado())
    m.apply(sim_id=1, state=_state(tierra=EARTH_CRITICAL_THRESHOLD + 1000, insitu=10000.0))
    assert m.emergency_mode is False


def test_calidad_reads_viscosity_from_upstream_procesado(monkeypatch):
    monkeypatch.setattr("src.modules.bioink_blend.set_flow", lambda *a, **k: None)
    m_low = BioinkBlend(_StubProcesado(viscosity=0.1))
    m_low.apply(sim_id=1, state=_state())

    m_high = BioinkBlend(_StubProcesado(viscosity=1.0))
    m_high.apply(sim_id=1, state=_state())

    assert m_high.bioink_quality > m_low.bioink_quality


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    m = BioinkBlend(_StubProcesado())
    bioink = m.record_result(_harvest_state(insitu_biotinta=4.5, tierra_biotinta=3.0))
    assert bioink == pytest.approx(7.5)
    assert m.total_bioink_produced == pytest.approx(7.5)


# --- real integration against the BioSim server ---

def test_full_chain_f1_f2_biotinta_reaches_final_store(sim_id):
    # Cascada completa: F1 cosecha Biomasa+PHB, F2 consume la Biomasa de F1 y
    # produce micoproteina, BioinkProcessing centrifuga hacia Biotinta_Insitu,
    # y solo entonces BioinkBlend tiene algo con lo que mezclar.
    f1 = CupriavidusFermenter(ticks_per_batch=1)
    state = read_simulation_state(sim_id)
    for _ in range(5):
        f1.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f1.record_result(state)

    f2 = FusariumFermenter()
    for _ in range(60):
        f2.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f2.record_result(state)

    p = BioinkProcessing()
    for _ in range(3):
        p.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        p.record_result(state)

    assert state["modules"]["Insitu_Bioink_Store"]["properties"]["currentLevel"] > 0

    m = BioinkBlend(p)
    final_before = state["modules"]["Final_Bioink_Store"]["properties"]["currentLevel"]

    for _ in range(3):
        m.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        m.record_result(state)

    final_after = state["modules"]["Final_Bioink_Store"]["properties"]["currentLevel"]

    assert final_after > final_before
    assert m.total_bioink_produced > 0
