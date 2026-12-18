"""Telemetry clients routed through validated source identities."""

from k8s_incident_agent.telemetry.prometheus import (
    PrometheusClient,
    PrometheusClientFactory,
    PrometheusQueryError,
)

__all__ = ["PrometheusClient", "PrometheusClientFactory", "PrometheusQueryError"]
