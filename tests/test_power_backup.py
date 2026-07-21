import pytest

from src.biosim_client import advance_tick, read_simulation_state, read_actual_flow
from src.modulos.power_backup import PowerBackup, MODULE, ACTIVATION_THRESHOLD, MAX_TRANSFER


def _state(main=100000.0, backup=20000.0):
    return {
        "modules": {
            "General_Power_Store": {"properties": {"currentLevel": main}},
            "Backup_Power_Store": {"properties": {"currentLevel": backup}},
        }
    }


def _harvest_state(transferred=0.0):
    return {
        "modules": {
            MODULE: {
                "producers": [{"type": "Power", "rates": {"actualFlowRates": [transferred]}}],
            },
        }
    }


class _FlowRecorder:
    def __init__(self):
        self.calls = {}

    def __call__(self, sim_id, module, connection_type, value):
        self.calls[connection_type] = value


# --- unit (no server) ---

def test_backup_inactive_when_main_store_healthy(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.power_backup.set_flow", recorder)
    pb = PowerBackup()
    transfer = pb.apply(sim_id=1, state=_state(main=100000.0))
    assert transfer == 0.0
    assert pb.backup_active is False
    assert recorder.calls["consumers/Power"] == 0.0
    assert recorder.calls["producers/Power"] == 0.0


def test_backup_activates_below_threshold(monkeypatch):
    recorder = _FlowRecorder()
    monkeypatch.setattr("src.modulos.power_backup.set_flow", recorder)
    pb = PowerBackup()
    transfer = pb.apply(sim_id=1, state=_state(main=ACTIVATION_THRESHOLD - 1.0, backup=15000.0))
    assert pb.backup_active is True
    assert transfer == pytest.approx(15000.0)
    assert recorder.calls["consumers/Power"] == pytest.approx(15000.0)
    assert recorder.calls["producers/Power"] == pytest.approx(15000.0)


def test_transfer_capped_at_max_transfer_even_with_more_backup_available(monkeypatch):
    monkeypatch.setattr("src.modulos.power_backup.set_flow", lambda *a, **k: None)
    pb = PowerBackup(max_transfer=5000.0)
    transfer = pb.apply(sim_id=1, state=_state(main=0.0, backup=20000.0))
    assert transfer == pytest.approx(5000.0)


def test_transfer_capped_by_backup_availability(monkeypatch):
    monkeypatch.setattr("src.modulos.power_backup.set_flow", lambda *a, **k: None)
    pb = PowerBackup()
    transfer = pb.apply(sim_id=1, state=_state(main=0.0, backup=123.0))
    assert transfer == pytest.approx(123.0)


def test_custom_activation_threshold_is_respected(monkeypatch):
    monkeypatch.setattr("src.modulos.power_backup.set_flow", lambda *a, **k: None)
    pb = PowerBackup(activation_threshold=1000.0)
    pb.apply(sim_id=1, state=_state(main=5000.0))
    assert pb.backup_active is False
    pb.apply(sim_id=1, state=_state(main=500.0))
    assert pb.backup_active is True


def test_apply_tracks_current_store_levels(monkeypatch):
    monkeypatch.setattr("src.modulos.power_backup.set_flow", lambda *a, **k: None)
    pb = PowerBackup()
    pb.apply(sim_id=1, state=_state(main=42000.0, backup=6789.0))
    assert pb.main_level == pytest.approx(42000.0)
    assert pb.backup_level == pytest.approx(6789.0)
    columns = pb.columns()
    assert columns["main_lvl"] == pytest.approx(42000.0)
    assert columns["backup_lvl"] == pytest.approx(6789.0)


# --- production metrics ---

def test_record_result_accumulates_from_actual_flow():
    pb = PowerBackup()
    transferred = pb.record_result(_harvest_state(transferred=12.5))
    assert transferred == 12.5
    assert pb.total_energy_transferred == 12.5


def test_columns_report_active_flag():
    pb = PowerBackup()
    assert pb.columns()["active"] is False
    pb.backup_active = True
    assert pb.columns()["active"] is True


# --- real integration against the BioSim server ---

def test_apply_and_advance_tick_transfers_nothing_when_main_store_is_full(sim_id):
    # General_Power_Store arranca lleno (100000/100000, ver el XML) - el
    # backup no deberia activarse ni transferir nada en una mision normal.
    state = read_simulation_state(sim_id)
    pb = PowerBackup()
    pb.apply(sim_id, state)
    advance_tick(sim_id)
    state_after = read_simulation_state(sim_id)
    pb.record_result(state_after)

    assert pb.backup_active is False
    transferred = read_actual_flow(state_after, MODULE, "producers", "Power")
    assert transferred == pytest.approx(0.0)
