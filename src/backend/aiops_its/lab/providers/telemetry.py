"""Telemetry-mode lab alert adapter."""

from aiops_its.lab.providers.fixture import FixtureLabProvider


class TelemetryLabProvider(FixtureLabProvider):
    execution_mode = "telemetry"
