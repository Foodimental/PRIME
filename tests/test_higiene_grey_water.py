import pytest

from src.biosim_client import advance_tick, read_simulation_state, read_actual_flow
from src.modulos.higiene_grey_water import (
    HigieneGreyWater, MODULE, POTABLE_WATER_TARGET, HYGIENE_GREY_WATER_TARGET,
)


def _state(potable=40000.0, grey=50000.0):
    return {
        "modules": {
            "Potable_Water_Store": {"properties": {"currentLevel": potable}},
            "Grey_Water_Store": {"properties": {"currentLevel": grey}},
        }
    }


def _harvest_state(grey=0.0, potable=0.0):
    return {
        "modules": {
            MODULE: {
                "producers": [{"type": "GreyWater", "rates": {"actualFlowRates": [grey]}}],
                "consumers": [{"type": "PotableWater", "rates": {"actualFlowRates": [potable]}}],
            },
        }
    }


class _FlowRecorder:
    """Captures every set_flow(sim_id, module, connection_type, value) call
    so tests can inspect exactly what was sent for a given connector."""
    def __init__(self):
        self.calls = {}

    def __call__(self, sim_id, module, connection_type, value):
        self.calls[connection_type] = value


# --- unit (no server) ---

def test_grey_output_is_unconditional_on_potable_availability(monkeypatch):
    # El agua gris de higiene no esta ligada 1:1 al agua potable consumida
    # (ver modulo docstring) - se produce el objetivo completo cada tick.
    monkeypatch.setattr("src.modulos.higiene_grey_water.set_flow", lambda *a, **k: None)
    h = HigieneGreyWater()
    actual = h.apply(sim_id=1, state=_state(potable=0.0))
    assert actual == pytest.approx(HYGIENE_GREY_WATER_TARGET)


def test_potable_consumption_hits_target_when_abundant(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.higiene_grey_water.set_flow", recorder)
    h = HigieneGreyWater()
    h.apply(sim_id=1, state=_state(potable=40000.0))
    assert recorder.calls["consumers/PotableWater"] == pytest.approx(POTABLE_WATER_TARGET)


def test_potable_consumption_scales_down_when_scarce(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.higiene_grey_water.set_flow", recorder)
    h = HigieneGreyWater()
    h.apply(sim_id=1, state=_state(potable=2.0))
    assert recorder.calls["consumers/PotableWater"] == pytest.approx(2.0)


def test_potable_consumption_zero_when_none_available(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.higiene_grey_water.set_flow", recorder)
    h = HigieneGreyWater()
    h.apply(sim_id=1, state=_state(potable=0.0))
    assert recorder.calls["consumers/PotableWater"] == 0.0


def test_custom_targets_are_respected(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.higiene_grey_water.set_flow", recorder)
    h = HigieneGreyWater(potable_target=1.0, grey_target=10.0)
    actual = h.apply(sim_id=1, state=_state(potable=40000.0))
    assert actual == pytest.approx(10.0)
    assert recorder.calls["consumers/PotableWater"] == pytest.approx(1.0)


# --- store levels (for the report's recycling chart) ---

def test_apply_tracks_current_store_levels(monkeypatch):
    monkeypatch.setattr("src.modulos.higiene_grey_water.set_flow", lambda *a, **k: None)
    h = HigieneGreyWater()
    h.apply(sim_id=1, state=_state(potable=12345.0, grey=6789.0))
    assert h.potable_water_level == pytest.approx(12345.0)
    assert h.grey_water_level == pytest.approx(6789.0)
    columns = h.columns()
    assert columns["potable_lvl"] == pytest.approx(12345.0)
    assert columns["grey_lvl"] == pytest.approx(6789.0)


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    h = HigieneGreyWater()
    grey = h.record_result(_harvest_state(grey=12.0, potable=3.0))
    assert grey == 12.0
    assert h.total_grey_water_producida == 12.0
    assert h.total_potable_consumida == 3.0


# --- real integration against the BioSim server ---

def test_apply_and_advance_tick_really_adds_grey_water(sim_id):
    # Grey_Water_Store/Potable_Water_Store tambien reciben trafico de otros
    # modulos nativos del XML (BiomassPS, WaterRS x8, Crew_Quarters_Group)
    # que no controla este test, asi que comprobamos el flujo real de
    # ESTE modulo (read_actual_flow) en vez del nivel agregado del store,
    # que puede subir o bajar por causas ajenas en un tick suelto.
    state = read_simulation_state(sim_id)

    h = HigieneGreyWater()
    h.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    h.record_result(state_after)

    grey_actual = read_actual_flow(state_after, MODULE, "producers", "GreyWater")
    potable_actual = read_actual_flow(state_after, MODULE, "consumers", "PotableWater")

    assert grey_actual == pytest.approx(HYGIENE_GREY_WATER_TARGET)
    assert potable_actual > 0
    assert h.total_grey_water_producida == pytest.approx(grey_actual)
