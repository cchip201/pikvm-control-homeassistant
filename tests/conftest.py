"""Fixtures for the PiKVM integration tests (pytest-homeassistant-custom-component)."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

pytest_plugins = "pytest_homeassistant_custom_component"

# test_client.py is a hand-run script: it needs tests/mock_pikvm.py listening on 127.0.0.1:8080.
collect_ignore = ["test_client.py"]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load custom_components/pikvm_custom."""
    yield
