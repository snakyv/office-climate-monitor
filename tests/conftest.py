import pytest

from office_climate.config import Config
from office_climate.edge import process
from office_climate.simulation import simulate


@pytest.fixture(scope="session")
def dataset():
    config = Config(days=1, step_minutes=5, repeats=1, duplicate_rate=0.02)
    raw, reference = simulate(config)
    return config, raw, reference, process(raw, config)
