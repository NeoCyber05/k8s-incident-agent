from __future__ import annotations

import pytest
from pydantic import ValidationError

from k8s_incident_agent.platform_kernel.config import Settings


@pytest.fixture(autouse=True)
def clear_mongo_environment(monkeypatch):
    for name in (
        "MONGODB_URI",
        "MONGODB_DATABASE",
        "MONGODB_SERVER_SELECTION_TIMEOUT_MS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_mongo_defaults_point_at_local_atlas():
    settings = Settings(_env_file=None)
    assert settings.MONGODB_URI.startswith("mongodb://")
    assert "directConnection=true" in settings.MONGODB_URI
    assert settings.MONGODB_DATABASE == "k8s_incident_agent"
    assert settings.MONGODB_SERVER_SELECTION_TIMEOUT_MS == 5000


@pytest.mark.parametrize("timeout_ms", [99, 60001])
def test_mongo_server_selection_timeout_rejects_out_of_bounds(timeout_ms):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, MONGODB_SERVER_SELECTION_TIMEOUT_MS=timeout_ms)


@pytest.mark.parametrize("timeout_ms", [100, 60000])
def test_mongo_server_selection_timeout_accepts_boundaries(timeout_ms):
    settings = Settings(_env_file=None, MONGODB_SERVER_SELECTION_TIMEOUT_MS=timeout_ms)
    assert settings.MONGODB_SERVER_SELECTION_TIMEOUT_MS == timeout_ms
