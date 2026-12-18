"""Fixture-mode lab alert adapter."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from k8s_incident_agent.lab.domain import LabScenario


def _alert_name(fault_type: str) -> str:
    return "AIOpsLab" + "".join(part.capitalize() for part in fault_type.split("_"))


class FixtureLabProvider:
    execution_mode = "fixture"

    def build_alertmanager_payload(
        self,
        scenario: LabScenario,
        benchmark_run_id: str,
        environment: str,
    ) -> dict[str, Any]:
        metadata = scenario.public_metadata
        alert_name = _alert_name(metadata.fault_type)
        labels = {
            "alertname": alert_name,
            "service": metadata.service,
            "environment": environment,
            "severity": metadata.severity,
            "benchmark_suite": scenario.suite_id,
            "benchmark_scenario_id": scenario.scenario_id,
            "benchmark_problem_id": metadata.problem_id,
            "benchmark_run_id": benchmark_run_id,
            "benchmark_execution_mode": scenario.execution_mode,
            "signal_family": scenario.signal_family,
        }
        if scenario.log_type is not None:
            labels["log_type"] = scenario.log_type
        annotations = {
            "summary": f"[AIOpsLab] {metadata.name}: {metadata.description}",
            "runbook_hint": f"inspect_benchmark_{metadata.fault_type}",
        }
        starts_at = datetime.now(timezone.utc).isoformat()
        fingerprint = f"lab-{benchmark_run_id}"
        alert = {
            "status": "firing",
            "labels": labels,
            "annotations": annotations,
            "startsAt": starts_at,
            "endsAt": "0001-01-01T00:00:00Z",
            "generatorURL": f"lab://{self.execution_mode}",
            "fingerprint": fingerprint,
        }
        return {
            "version": "4",
            "groupKey": f"lab:{benchmark_run_id}",
            "truncatedAlerts": 0,
            "status": "firing",
            "receiver": "k8s-incident-agent-lab",
            "groupLabels": {
                "alertname": alert_name,
                "service": metadata.service,
                "environment": environment,
            },
            "commonLabels": labels,
            "commonAnnotations": annotations,
            "externalURL": f"lab://{self.execution_mode}",
            "alerts": [alert],
        }
