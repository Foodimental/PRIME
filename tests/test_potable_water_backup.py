import pytest

from src.biosim_client import advance_tick, read_simulation_state, read_actual_flow
from src.modulos.potable_water_backup import (
    PotableWaterBackup, MODULE, REGEN_MODULE,
    ACTIVATION_THRESHOLD, TRANSFER_RATE, REGEN_RATE, REGEN_SOURCE_FLOOR,
)


def _state(main=50000.0, backup=15000.0, backup_capacity=15000.0, grey=99994.0):
    return {
        "modules": {
            "Potable_Water_Store": {"properties": {"currentLevel": main}},
            "Backup_Potable_Water_Store": {"properties": {"currentLevel": backup,
                                                            "currentCapacity": backup_capacity}},
            "Grey_Water_Store": {"properties": {"currentLevel": grey}},
        }
    }


def _harvest_state(transferred=0.0, regenerated=0.0):
    return {
        "modules": {
            MODULE: {
                "producers": [{"type": "PotableWater", "rates": {"actualFlowRates": [transferred]}}],
            },
            REGEN_MODULE: {
                "producers": [{"type": "PotableWater", "rates": {"actualFlowRates": [regenerated]}}],
            },
        }
    }


class _FlowRecorder:
    def __init__(self):
        self.calls = {}

    def __call__(self, sim_id, module, connection_type, value):
        self.calls[(module, connection_type)] = value


# --- unit (no server) ---

def test_backup_inactive_when_main_store_healthy(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", recorder)
    wb = PotableWaterBackup()
    transfer = wb.apply(sim_id=1, state=_state(main=50000.0))
    assert transfer == 0.0
    assert wb.backup_active is False
    assert recorder.calls[(MODULE, "consumers/PotableWater")] == 0.0
    assert recorder.calls[(MODULE, "producers/PotableWater")] == 0.0


def test_backup_activates_below_threshold_and_doses_instead_of_dumping(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", recorder)
    wb = PotableWaterBackup()
    # backup tiene 10000 disponibles, pero solo deberia pedir el tope
    # dosificado (TRANSFER_RATE), no todo lo que haya en el backup.
    transfer = wb.apply(sim_id=1, state=_state(main=ACTIVATION_THRESHOLD - 1.0, backup=10000.0))
    assert wb.backup_active is True
    assert transfer == pytest.approx(TRANSFER_RATE)
    assert recorder.calls[(MODULE, "consumers/PotableWater")] == pytest.approx(TRANSFER_RATE)
    assert recorder.calls[(MODULE, "producers/PotableWater")] == pytest.approx(TRANSFER_RATE)


def test_transfer_capped_by_backup_availability_even_below_transfer_rate(monkeypatch):
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", lambda *a, **k: None)
    wb = PotableWaterBackup()
    transfer = wb.apply(sim_id=1, state=_state(main=0.0, backup=5.0))
    assert transfer == pytest.approx(5.0)


def test_custom_activation_threshold_is_respected(monkeypatch):
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", lambda *a, **k: None)
    wb = PotableWaterBackup(activation_threshold=1000.0)
    wb.apply(sim_id=1, state=_state(main=5000.0))
    assert wb.backup_active is False
    wb.apply(sim_id=1, state=_state(main=500.0))
    assert wb.backup_active is True


def test_apply_tracks_current_store_levels(monkeypatch):
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", lambda *a, **k: None)
    wb = PotableWaterBackup()
    wb.apply(sim_id=1, state=_state(main=32000.0, backup=6789.0))
    assert wb.main_level == pytest.approx(32000.0)
    assert wb.backup_level == pytest.approx(6789.0)
    columns = wb.columns()
    assert columns["main_lvl"] == pytest.approx(32000.0)
    assert columns["backup_lvl"] == pytest.approx(6789.0)


# --- regeneracion ---

def test_regen_active_when_backup_has_room_and_source_healthy(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", recorder)
    wb = PotableWaterBackup()
    wb.apply(sim_id=1, state=_state(main=50000.0, backup=0.0, backup_capacity=15000.0, grey=99994.0))
    assert recorder.calls[(REGEN_MODULE, "consumers/GreyWater")] == pytest.approx(REGEN_RATE)
    assert recorder.calls[(REGEN_MODULE, "producers/PotableWater")] == pytest.approx(REGEN_RATE)


def test_regen_stops_when_backup_is_already_full(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", recorder)
    wb = PotableWaterBackup()
    wb.apply(sim_id=1, state=_state(main=50000.0, backup=15000.0, backup_capacity=15000.0, grey=99994.0))
    assert recorder.calls[(REGEN_MODULE, "producers/PotableWater")] == pytest.approx(0.0)


def test_regen_stops_when_source_below_floor(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", recorder)
    wb = PotableWaterBackup()
    wb.apply(sim_id=1, state=_state(main=50000.0, backup=0.0, backup_capacity=15000.0,
                                     grey=REGEN_SOURCE_FLOOR - 1.0))
    assert recorder.calls[(REGEN_MODULE, "producers/PotableWater")] == pytest.approx(0.0)


def test_regen_never_draws_the_source_below_its_floor(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", recorder)
    wb = PotableWaterBackup()
    # solo 5 unidades de margen por encima del suelo - no deberia pedir REGEN_RATE completo.
    wb.apply(sim_id=1, state=_state(main=50000.0, backup=0.0, backup_capacity=15000.0,
                                     grey=REGEN_SOURCE_FLOOR + 5.0))
    assert recorder.calls[(REGEN_MODULE, "producers/PotableWater")] == pytest.approx(5.0)


def test_regen_capped_by_remaining_room_in_backup(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.potable_water_backup.set_flow", recorder)
    wb = PotableWaterBackup()
    wb.apply(sim_id=1, state=_state(main=50000.0, backup=14990.0, backup_capacity=15000.0, grey=99994.0))
    assert recorder.calls[(REGEN_MODULE, "producers/PotableWater")] == pytest.approx(10.0)


# --- production metrics ---

def test_record_result_accumulates_transfer_and_regen_separately():
    wb = PotableWaterBackup()
    transferred = wb.record_result(_harvest_state(transferred=12.5, regenerated=3.0))
    assert transferred == 12.5
    assert wb.total_water_transferred == 12.5
    assert wb.total_water_regenerated == 3.0


def test_columns_report_active_flag():
    wb = PotableWaterBackup()
    assert wb.columns()["active"] is False
    wb.backup_active = True
    assert wb.columns()["active"] is True


def test_columns_include_regen_total():
    wb = PotableWaterBackup()
    wb.total_water_regenerated = 42.0
    assert wb.columns()["regen"] == 42.0


# --- real integration against the BioSim server ---

def test_apply_and_advance_tick_transfers_nothing_when_main_store_is_healthy(sim_id):
    # Potable_Water_Store arranca en 40000/50000 (ver el XML), muy por
    # encima de ACTIVATION_THRESHOLD (30000) - el backup no deberia
    # activarse ni transferir nada en una mision normal.
    state = read_simulation_state(sim_id)
    wb = PotableWaterBackup()
    wb.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    wb.record_result(state_after)

    assert wb.backup_active is False
    transferred = read_actual_flow(state_after, MODULE, "producers", "PotableWater")
    assert transferred == pytest.approx(0.0)


def test_apply_and_advance_tick_regenerates_backup_from_healthy_grey_water(sim_id):
    # Backup_Potable_Water_Store arranca lleno (15000/15000, ver el XML),
    # asi que no deberia haber margen para regenerar de entrada.
    state = read_simulation_state(sim_id)
    wb = PotableWaterBackup()
    wb.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    wb.record_result(state_after)

    regenerated = read_actual_flow(state_after, REGEN_MODULE, "producers", "PotableWater")
    assert regenerated == pytest.approx(0.0)
