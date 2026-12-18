"""Fixture observations exposed as ordinary RCA evidence."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.lab.catalog import LabCatalog, LabScenarioNotFoundError
from k8s_incident_agent.lab.runner import load_configured_lab_catalog
from k8s_incident_agent.rca.evidence import EvidenceItem, redact_sensitive_text


def _digest(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class BenchmarkEvidenceConfigurationError(ValueError):
    """A fixture-labelled alert cannot be resolved to configured evidence."""


class BenchmarkFixtureEvidenceProvider:
    def __init__(self, catalog: LabCatalog | None = None) -> None:
        self.catalog = catalog or load_configured_lab_catalog()

    async def collect(
        self,
        alert: AlertRecord,
        start: datetime,
        end: datetime,
    ) -> list[EvidenceItem]:
        labels = alert.labels
        if labels.get("benchmark_execution_mode") != "fixture":
            return []
        suite_id = labels.get("benchmark_suite")
        scenario_id = labels.get("benchmark_scenario_id")
        run_id = labels.get("benchmark_run_id")
        problem_id = labels.get("benchmark_problem_id")
        if not suite_id or not scenario_id or not run_id or not problem_id:
            raise BenchmarkEvidenceConfigurationError(
                "fixture benchmark identity requires suite, scenario, problem, and run labels"
            )
        try:
            scenario = self.catalog.get_scenario(suite_id, scenario_id)
        except LabScenarioNotFoundError as exc:
            raise BenchmarkEvidenceConfigurationError(
                f"fixture benchmark identity is not configured: {suite_id}/{scenario_id}"
            ) from exc
        if scenario.execution_mode != "fixture":
            raise BenchmarkEvidenceConfigurationError(
                f"fixture benchmark scenario {suite_id}/{scenario_id} is not fixture-backed"
            )
        if problem_id != scenario.public_metadata.problem_id:
            raise BenchmarkEvidenceConfigurationError(
                f"fixture benchmark problem identity does not match {suite_id}/{scenario_id}"
            )

        time_range = {"start": start.isoformat(), "end": end.isoformat()}
        metadata = {
            "source": "benchmark_fixture",
            "suite_id": suite_id,
            "scenario_id": scenario_id,
            "benchmark_run_id": run_id,
            "benchmark_problem_id": scenario.public_metadata.problem_id,
        }
        if scenario.log_type is not None:
            metadata["log_type"] = scenario.log_type

        items: list[EvidenceItem] = []
        for index, observation in enumerate(scenario.fixture_observations.metrics):
            parsed = [{
                "name": observation.name,
                "value": observation.value,
                "unit": observation.unit,
            }]
            excerpt = f"{observation.name} = {observation.value}"
            if observation.unit:
                excerpt += f" {observation.unit}"
            identity = f"{suite_id}:{scenario_id}:{run_id}:metric:{index}:{observation.name}"
            items.append(EvidenceItem(
                id=f"ev-benchmark-metric-{_digest(identity)[:24]}",
                type="METRIC",
                query_template_id="benchmark_fixture_metric",
                parameters={
                    "service": alert.service,
                    "environment": alert.environment,
                    "metric_name": observation.name,
                },
                time_range=time_range,
                checksum=_digest(parsed),
                redacted_excerpt=excerpt,
                freshness=datetime.now(timezone.utc),
                parsed=parsed,
                metadata=dict(metadata),
            ))

        if scenario.fixture_observations.logs:
            parsed_logs = [{
                "timestamp": start.isoformat(),
                "severity": observation.level or "INFO",
                "message": redact_sensitive_text(observation.message),
                "event_type": "benchmark_fixture",
                "service": alert.service,
                "environment": alert.environment,
                "attributes": {},
            } for observation in scenario.fixture_observations.logs]
            excerpt = "\n".join(
                f"{entry['severity']} {entry['message']}" for entry in parsed_logs
            )
            identity = f"{suite_id}:{scenario_id}:{run_id}:logs:{scenario.log_type}"
            items.append(EvidenceItem(
                id=f"ev-benchmark-log-{_digest(identity)[:24]}",
                type="LOG",
                query_template_id="benchmark_fixture_logs",
                parameters={
                    "service": alert.service,
                    "environment": alert.environment,
                    "log_type": scenario.log_type,
                },
                time_range=time_range,
                checksum=_digest(parsed_logs),
                redacted_excerpt=excerpt,
                freshness=datetime.now(timezone.utc),
                parsed=parsed_logs,
                metadata=dict(metadata),
            ))
        return items
