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


class _StubProcessing:
    """Stand-in for BioinkProcessing exposing just what BioinkBlend
    reads from it (.viscosity), so these tests don't need to run the
    upstream centrifuging stage."""
    def __init__(self, viscosity=1.0):
        self.viscosity = viscosity


def _state(insitu=10000.0, earth=10000.0, power=100000.0):
    return {
        "modules": {
            "Insitu_Bioink_Store": {"properties": {"currentLevel": insitu}},
            "Earth_Bioink_Store": {"properties": {"currentLevel": earth}},
            "General_Power_Store": {"properties": {"currentLevel": power}},
        }
    }


def _harvest_state(insitu_bioink=0.0, earth_bioink=0.0):
    return {
        "modules": {
            MODULE_INSITU: {
                "producers": [{"type": "Biomass", "rates": {"actualFlowRates": [insitu_bioink]}}],
            },
            MODULE_EARTH: {
                "producers": [{"type": "Biomass", "rates": {"actualFlowRates": [earth_bioink]}}],
            },
        }
    }


# --- blending + homogenizing (unit, no server) ---

def test_blend_earth_respects_target_ratio_when_unconstrained():
    m = BioinkBlend(_StubProcessing())
    insitu_actual, earth_actual, power_actual, blended = m._blend_earth(
        insitu_available=10000.0, earth_available=10000.0, power_available=100000.0,
        insitu_ratio_target=RATIO_INSITU_TARGET)
    assert insitu_actual / blended == pytest.approx(RATIO_INSITU_TARGET, rel=1e-6)


def test_blend_earth_scales_down_when_earth_scarce():
    m = BioinkBlend(_StubProcessing())
    insitu_actual, earth_actual, power_actual, blended = m._blend_earth(
        insitu_available=10000.0, earth_available=0.1, power_available=100000.0,
        insitu_ratio_target=RATIO_INSITU_TARGET)
    assert earth_actual == pytest.approx(0.1)


def test_homogenize_applies_degassing_loss():
    m = BioinkBlend(_StubProcessing())
    assert m._homogenize(100.0) == pytest.approx(100.0 * (1 - DEGAS_LOSS_FRACTION))


# --- control: emergency mode, quality (via apply(), no server) ---

def test_emergency_mode_when_earth_critical(monkeypatch):
    monkeypatch.setattr("src.modules.bioink_blend.set_flow", lambda *a, **k: None)
    m = BioinkBlend(_StubProcessing())
    m.apply(sim_id=1, state=_state(earth=EARTH_CRITICAL_THRESHOLD - 1, insitu=10000.0))
    assert m.emergency_mode is True
    assert m.insitu_ratio > RATIO_INSITU_TARGET  # in-situ is prioritized over the scarce Earth fraction


def test_no_emergency_when_earth_healthy(monkeypatch):
    monkeypatch.setattr("src.modules.bioink_blend.set_flow", lambda *a, **k: None)
    m = BioinkBlend(_StubProcessing())
    m.apply(sim_id=1, state=_state(earth=EARTH_CRITICAL_THRESHOLD + 1000, insitu=10000.0))
    assert m.emergency_mode is False


def test_quality_reads_viscosity_from_upstream_processing(monkeypatch):
    monkeypatch.setattr("src.modules.bioink_blend.set_flow", lambda *a, **k: None)
    m_low = BioinkBlend(_StubProcessing(viscosity=0.1))
    m_low.apply(sim_id=1, state=_state())

    m_high = BioinkBlend(_StubProcessing(viscosity=1.0))
    m_high.apply(sim_id=1, state=_state())

    assert m_high.bioink_quality > m_low.bioink_quality


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    m = BioinkBlend(_StubProcessing())
    bioink = m.record_result(_harvest_state(insitu_bioink=4.5, earth_bioink=3.0))
    assert bioink == pytest.approx(7.5)
    assert m.total_bioink_produced == pytest.approx(7.5)


# --- real integration against the BioSim server ---

def test_full_chain_f1_f2_biotinta_reaches_final_store(sim_id):
    # Full cascade: F1 harvests Biomass+PHB, F2 consumes F1's Biomass and
    # produces mycoprotein, BioinkProcessing centrifuges it into
    # Insitu_Bioink, and only then does BioinkBlend have anything to blend.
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
