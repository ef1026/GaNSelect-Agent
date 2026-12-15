import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / 'fixtures'))
from gates import default_request, synthetic_devices, synthetic_evidence


@pytest.fixture
def devices():
    return synthetic_devices()


@pytest.fixture
def request_data():
    return default_request()


@pytest.fixture
def evidence(devices):
    return synthetic_evidence(devices)
