from datetime import datetime, timezone

import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.lab.catalog import LabCatalog
from k8s_incident_agent.lab.domain import LabScenario, LabSuite
from k8s_incident_agent.lab.evidence import (
    BenchmarkEvidenceConfigurationError,
    BenchmarkFixtureEvidenceProvider,
)
from k8s_incident_agent.rca.evidence import EvidenceCollector, EvidenceItem


def _catalog() -> LabCatalog:
    scenario = LabScenario.model_validate(
        {
            "suite_id": "aiopslab",
            "scenario_id": "cpu_hot",
            "public_metadata": {
                "name": "CPU hot",
                "application": "Store",
                "problem_id": "cpu-1",
                "service": "ads",
                "environment": "production",
                "severity": "warning",
                "description": "CPU is saturated.",
                "fault_type": "high_cpu",
                "phase": "RCA",
            },
            "execution_mode": "fixture",
            "signal_family": "metrics_and_logs",
            "log_type": "application_json",
            "fixture_observations": {
                "metrics": [{"name": "cpu_ratio", "value": 0.98, "unit": "ratio"}],
                "logs": [{"level": "ERROR", "message": "worker deadline exceeded"}],
            },
            "expected_root_cause": "private spinlock ground truth",
        }
    )
    suite = LabSuite(
        suite_id="aiopslab",
        name="AIOpsLab",
        description="Fixtures",
        scenarios=(scenario,),
    )
    return LabCatalog((suite,))


def _alert(**label_overrides: str) -> AlertRecord:
    labels = {
        "benchmark_suite": "aiopslab",
        "benchmark_scenario_id": "cpu_hot",
        "benchmark_problem_id": "cpu-1",
        "benchmark_run_id": "run-123",
        "benchmark_execution_mode": "fixture",
        "signal_family": "metrics_and_logs",
        "log_type": "application_json",
    }
    labels.update(label_overrides)
    return AlertRecord.raise_alert(
        fingerprint="fixture-alert",
        alert_name="AIOpsLabHighCpu",
        service="ads",
        environment="production",
        severity="warning",
        starts_at=datetime(2026, 9, 3, 3, 0, tzinfo=timezone.utc),
        labels=labels,
    )


@pytest.mark.asyncio
async def test_fixture_evidence_is_stable_canonical_and_contains_no_ground_truth() -> None:
    provider = BenchmarkFixtureEvidenceProvider(_catalog())
    start = datetime(2026, 9, 3, 2, 50, tzinfo=timezone.utc)
    end = datetime(2026, 9, 3, 3, 2, tzinfo=timezone.utc)

    first = await provider.collect(_alert(), start, end)
    second = await provider.collect(_alert(), start, end)

    assert [(item.id, item.checksum) for item in first] == [
        (item.id, item.checksum) for item in second
    ]
    assert {item.type for item in first} == {"METRIC", "LOG"}
    assert all(item.time_range == {"start": start.isoformat(), "end": end.isoformat()} for item in first)
    assert all(item.metadata["source"] == "benchmark_fixture" for item in first)
    assert all(item.metadata["suite_id"] == "aiopslab" for item in first)
    assert all(item.metadata["scenario_id"] == "cpu_hot" for item in first)
    assert all(item.metadata["benchmark_run_id"] == "run-123" for item in first)
    log = next(item for item in first if item.type == "LOG")
    assert log.metadata["log_type"] == "application_json"
    assert log.parsed == [{
        "timestamp": start.isoformat(),
        "severity": "ERROR",
        "message": "worker deadline exceeded",
        "event_type": "benchmark_fixture",
        "service": "ads",
        "environment": "production",
        "attributes": {},
    }]
    assert "private spinlock" not in str(first)


@pytest.mark.asyncio
async def test_fixture_provider_ignores_non_fixture_alerts() -> None:
    provider = BenchmarkFixtureEvidenceProvider(_catalog())
    now = datetime.now(timezone.utc)
    assert await provider.collect(_alert(benchmark_execution_mode="telemetry"), now, now) == []


@pytest.mark.parametrize(
    "labels",
    [
        {"benchmark_suite": ""},
        {"benchmark_scenario_id": ""},
        {"benchmark_run_id": ""},
        {"benchmark_suite": "unknown"},
        {"benchmark_scenario_id": "unknown"},
    ],
)
@pytest.mark.asyncio
async def test_fixture_identity_errors_are_explicit(labels: dict[str, str]) -> None:
    provider = BenchmarkFixtureEvidenceProvider(_catalog())
    now = datetime.now(timezone.utc)

    with pytest.raises(BenchmarkEvidenceConfigurationError, match="fixture benchmark"):
        await provider.collect(_alert(**labels), now, now)


class _FailingBenchmarkProvider:
    async def collect(self, alert, start, end):
        raise RuntimeError("fixture unavailable")


class _Prometheus:
    registry = None

    async def query(self, template_id, params, start, end):
        return [EvidenceItem(
            id="live-metric",
            type="METRIC",
            query_template_id=template_id,
            parameters=params,
            time_range={"start": start.isoformat(), "end": end.isoformat()},
            checksum="live",
            redacted_excerpt="live metric",
        )]


class _Loki:
    async def query(self, template_id, params, start, end, log_type=None):
        return []


@pytest.mark.asyncio
async def test_benchmark_failure_is_reported_without_blocking_live_evidence() -> None:
    collector = EvidenceCollector(
        benchmark_provider=_FailingBenchmarkProvider(),
        prom_client=_Prometheus(),
        loki_client=_Loki(),
    )

    bundle = await collector.collect(_alert())

    assert [item.id for item in bundle.items] == ["live-metric"]
    assert bundle.unavailable_sources == ["BENCHMARK_FIXTURE"]


@pytest.mark.asyncio
async def test_unknown_fixture_identity_is_reported_unavailable_by_collector() -> None:
    collector = EvidenceCollector(
        benchmark_provider=BenchmarkFixtureEvidenceProvider(_catalog()),
        prom_client=_Prometheus(),
        loki_client=_Loki(),
    )

    bundle = await collector.collect(_alert(benchmark_scenario_id="unknown"))

    assert [item.id for item in bundle.items] == ["live-metric"]
    assert bundle.unavailable_sources == ["BENCHMARK_FIXTURE"]
