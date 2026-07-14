import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modulos.mezcla_biotinta import (
    MezclaBiotinta, MODULE_INSITU, MODULE_TIERRA,
    RATIO_INSITU_TARGET, TIERRA_CRITICAL_THRESHOLD, EMERGENCY_RATIO_INSITU,
    DEGAS_LOSS_FRACTION,
)
from src.modulos.procesado_biotinta import ProcesadoBiotinta
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter
from src.modulos.fusarium_fermenter import FusariumFermenter


class _StubProcesado:
    """Stand-in for ProcesadoBiotinta exposing just what MezclaBiotinta
    reads from it (.viscosidad), so these tests don't need to run the
    upstream centrifugado stage."""
    def __init__(self, viscosidad=1.0):
        self.viscosidad = viscosidad


def _state(insitu=10000.0, tierra=10000.0, power=100000.0):
    return {
        "modules": {
            "Biotinta_Insitu_Store": {"properties": {"currentLevel": insitu}},
            "Biotinta_Tierra_Store": {"properties": {"currentLevel": tierra}},
            "General_Power_Store": {"properties": {"currentLevel": power}},
        }
    }


def _harvest_state(insitu_biotinta=0.0, tierra_biotinta=0.0):
    return {
        "modules": {
            MODULE_INSITU: {
                "producers": [{"type": "Biomass", "rates": {"actualFlowRates": [insitu_biotinta]}}],
            },
            MODULE_TIERRA: {
                "producers": [{"type": "Biomass", "rates": {"actualFlowRates": [tierra_biotinta]}}],
            },
        }
    }


# --- mezclado + homogeneizado (unit, no server) ---

def test_mezclar_tierra_respects_target_ratio_when_unconstrained():
    m = MezclaBiotinta(_StubProcesado())
    insitu_actual, tierra_actual, power_actual, blended = m._mezclar_tierra(
        insitu_available=10000.0, tierra_available=10000.0, power_available=100000.0,
        ratio_insitu_target=RATIO_INSITU_TARGET)
    assert insitu_actual / blended == pytest.approx(RATIO_INSITU_TARGET, rel=1e-6)


def test_mezclar_tierra_scales_down_when_tierra_scarce():
    m = MezclaBiotinta(_StubProcesado())
    insitu_actual, tierra_actual, power_actual, blended = m._mezclar_tierra(
        insitu_available=10000.0, tierra_available=0.1, power_available=100000.0,
        ratio_insitu_target=RATIO_INSITU_TARGET)
    assert tierra_actual == pytest.approx(0.1)


def test_homogeneizar_applies_degassing_loss():
    m = MezclaBiotinta(_StubProcesado())
    assert m._homogeneizar(100.0) == pytest.approx(100.0 * (1 - DEGAS_LOSS_FRACTION))


# --- control: emergencia, calidad (via apply(), sin servidor) ---

def test_emergency_mode_when_tierra_critical(monkeypatch):
    monkeypatch.setattr("src.modulos.mezcla_biotinta.set_flow", lambda *a, **k: None)
    m = MezclaBiotinta(_StubProcesado())
    m.apply(sim_id=1, state=_state(tierra=TIERRA_CRITICAL_THRESHOLD - 1, insitu=10000.0))
    assert m.emergency_mode is True
    assert m.ratio_insitu > RATIO_INSITU_TARGET  # se prioriza in-situ sobre la fraccion terrestre escasa


def test_no_emergency_when_tierra_healthy(monkeypatch):
    monkeypatch.setattr("src.modulos.mezcla_biotinta.set_flow", lambda *a, **k: None)
    m = MezclaBiotinta(_StubProcesado())
    m.apply(sim_id=1, state=_state(tierra=TIERRA_CRITICAL_THRESHOLD + 1000, insitu=10000.0))
    assert m.emergency_mode is False


def test_calidad_reads_viscosity_from_upstream_procesado(monkeypatch):
    monkeypatch.setattr("src.modulos.mezcla_biotinta.set_flow", lambda *a, **k: None)
    m_low = MezclaBiotinta(_StubProcesado(viscosidad=0.1))
    m_low.apply(sim_id=1, state=_state())

    m_high = MezclaBiotinta(_StubProcesado(viscosidad=1.0))
    m_high.apply(sim_id=1, state=_state())

    assert m_high.calidad_biotinta > m_low.calidad_biotinta


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    m = MezclaBiotinta(_StubProcesado())
    biotinta = m.record_result(_harvest_state(insitu_biotinta=4.5, tierra_biotinta=3.0))
    assert biotinta == pytest.approx(7.5)
    assert m.total_biotinta_producida == pytest.approx(7.5)


# --- real integration against the BioSim server ---

def test_full_chain_f1_f2_biotinta_reaches_final_store(sim_id):
    # Cascada completa: F1 cosecha Biomasa+PHB, F2 consume la Biomasa de F1 y
    # produce micoproteina, ProcesadoBiotinta centrifuga hacia Biotinta_Insitu,
    # y solo entonces MezclaBiotinta tiene algo con lo que mezclar.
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

    p = ProcesadoBiotinta()
    for _ in range(3):
        p.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        p.record_result(state)

    assert state["modules"]["Biotinta_Insitu_Store"]["properties"]["currentLevel"] > 0

    m = MezclaBiotinta(p)
    final_before = state["modules"]["Biotinta_Final_Store"]["properties"]["currentLevel"]

    for _ in range(3):
        m.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        m.record_result(state)

    final_after = state["modules"]["Biotinta_Final_Store"]["properties"]["currentLevel"]

    assert final_after > final_before
    assert m.total_biotinta_producida > 0
