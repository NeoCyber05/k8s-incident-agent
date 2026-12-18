"""Investigator agent budget settings."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.platform_kernel.config import settings


def test_agent_budget_defaults() -> None:
    cfg = GalaConfig()
    assert cfg.agent_max_steps_per_service == 4
    assert cfg.agent_tool_timeout_seconds == 20
    assert cfg.agent_recursion_limit == 200


def test_agent_step_cap_is_bounded() -> None:
    with pytest.raises(ValidationError):
        GalaConfig(agent_max_steps_per_service=0)
    with pytest.raises(ValidationError):
        GalaConfig(agent_max_steps_per_service=11)


def test_agent_budget_loads_from_settings() -> None:
    custom = settings.model_copy(
        update={
            "GALA_AGENT_MAX_STEPS_PER_SERVICE": 6,
            "GALA_AGENT_TOOL_TIMEOUT_SECONDS": 5.0,
            "GALA_AGENT_RECURSION_LIMIT": 300,
        }
    )
    cfg = GalaConfig.from_settings(custom)
    assert cfg.agent_max_steps_per_service == 6
    assert cfg.agent_tool_timeout_seconds == 5.0
    assert cfg.agent_recursion_limit == 300
