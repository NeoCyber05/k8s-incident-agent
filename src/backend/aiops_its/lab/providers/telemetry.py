"""Guardrail preventing telemetry runs from manufacturing Alertmanager payloads."""


class TelemetryLabProvider:
    execution_mode = "telemetry"

    def build_alertmanager_payload(self, *args, **kwargs):
        raise RuntimeError(
            "telemetry mode must wait for Prometheus and Alertmanager; direct alert creation is forbidden"
        )
