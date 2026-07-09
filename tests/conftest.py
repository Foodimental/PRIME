import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
import requests

from src.biosim_client import start_simulation

BASE = "http://localhost:8009/api"
CONFIG_PATH = Path(__file__).resolve().parent.parent / "configuration" / "prime_simulation.biosim"


@pytest.fixture(scope="session")
def _requires_biosim():
    try:
        requests.get(f"{BASE}/simulation", timeout=2)
    except requests.exceptions.ConnectionError:
        pytest.skip("BioSim server not available on localhost:8009 (run docker compose up in biosim/)")


@pytest.fixture(scope="module")
def sim_id(_requires_biosim):
    return start_simulation(str(CONFIG_PATH))
