"""Execution-mode adapters for starting lab scenarios."""

from k8s_incident_agent.lab.providers.fixture import FixtureLabProvider
from k8s_incident_agent.lab.providers.telemetry import TelemetryLabProvider

__all__ = ["FixtureLabProvider", "TelemetryLabProvider"]
