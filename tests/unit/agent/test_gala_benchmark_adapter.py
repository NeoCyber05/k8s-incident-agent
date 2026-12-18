"""Benchmark decisions must be based on exported observations, never task IDs."""

from __future__ import annotations

from pathlib import Path
import json

import pytest

from k8s_incident_agent.agent.benchmark.protocol import BenchmarkAction
from k8s_incident_agent.agent.benchmark.gala_adapter import GalaBenchmarkDecision, load_metric_snapshot


def _metrics(tmp_path: Path, *, anomalous: str = "rate") -> Path:
    directory = tmp_path / "metrics_output" / "metric_20260924_120000" / "container"
    directory.mkdir(parents=True)
    rows = ["timestamp,cmdb_id,kpi_name,value"]
    for offset in range(20):
        for service in ("geo", "rate", "frontend"):
            value = 2 + (offset % 3) * 0.1
            if service == anomalous and offset >= 10:
                value += (offset - 9) * 3
            rows.append(f"{1790222400 + offset * 15},kind-worker.{service}-abc,container_memory_working_set_bytes,{value}")
    (directory / "kpi_container_memory_working_set_bytes.csv").write_text("\n".join(rows), encoding="utf-8")
    return directory.parent


def test_metric_snapshot_maps_pods_to_advertised_services(tmp_path: Path) -> None:
    path = _metrics(tmp_path)
    snapshot, frame = load_metric_snapshot(
        str(path), namespace="test-hotel-reservation", advertised=("geo", "rate", "frontend"),
        export_root=tmp_path / "metrics_output",
    )
    assert {series.service.service_name for series in snapshot.metrics} == {"geo", "rate", "frontend"}
    assert frame.shape == (20, 3)


def test_metric_snapshot_rejects_paths_outside_export_root(tmp_path: Path) -> None:
    path = tmp_path / "other" / "metric_20260924_120000"
    path.mkdir(parents=True)
    with pytest.raises(ValueError, match="metrics_output"):
        load_metric_snapshot(str(path), namespace="test-hotel-reservation", advertised=("geo",),
                             export_root=tmp_path / "metrics_output")


def test_gala_ranks_service_with_large_metric_coverage_drop(tmp_path: Path) -> None:
    path = _metrics(tmp_path)
    file = path / "container" / "kpi_container_memory_working_set_bytes.csv"
    lines = file.read_text(encoding="utf-8").splitlines()
    kept = [lines[0], *(line for line in lines[1:]
                        if ",kind-worker.geo-" not in line or int(line.split(",", 1)[0]) <= 1790222415)]
    file.write_text("\n".join(kept), encoding="utf-8")
    snapshot, _ = load_metric_snapshot(
        str(path), namespace="test-hotel-reservation", advertised=("geo", "rate", "frontend"),
        export_root=tmp_path / "metrics_output",
    )
    assert GalaBenchmarkDecision()._rank(snapshot).top_candidates[0].service.service_name == "geo"


@pytest.mark.asyncio
async def test_detection_uses_scrape_coverage_when_fcadl_finds_no_changepoint(tmp_path: Path, monkeypatch) -> None:
    path = _metrics(tmp_path)
    file = path / "container" / "kpi_container_memory_working_set_bytes.csv"
    lines = file.read_text(encoding="utf-8").splitlines()
    file.write_text("\n".join([lines[0], *(line for line in lines[1:]
                                      if ",kind-worker.geo-" not in line or int(line.split(",", 1)[0]) <= 1790222415)]),
                    encoding="utf-8")
    from types import SimpleNamespace
    seen = {}

    def detect(self, frame, config):
        seen["window_size"] = config.window_size
        return SimpleNamespace(has_anomaly=False)

    monkeypatch.setattr("k8s_incident_agent.agent.benchmark.gala_adapter.FCADLDetector.detect_dataframe", detect)
    decision = GalaBenchmarkDecision(export_root=tmp_path / "metrics_output")
    state = {"task_family": "detection", "step": 1, "namespace": "test-hotel-reservation",
             "advertised_components": ("geo", "rate", "frontend"), "available_actions": {"submit": {}}}
    assert await decision(str(path), state) == BenchmarkAction("submit", args=("Yes",))
    assert seen["window_size"] == 6


@pytest.mark.asyncio
async def test_gala_localization_uses_metric_fusion_result(tmp_path: Path, monkeypatch) -> None:
    path = _metrics(tmp_path, anomalous="rate")
    decision = GalaBenchmarkDecision(export_root=tmp_path / "metrics_output")
    state = {
        "task_family": "localization",
        "step": 0,
        "available_actions": {"get_metrics": {}, "submit": {}},
        "namespace": "test-hotel-reservation",
        "advertised_components": ("geo", "rate", "frontend"),
    }
    first = await decision("Please take the next action", state)
    assert isinstance(first, BenchmarkAction) and first.name == "get_metrics"

    from k8s_incident_agent.agent.gala.models import FusionCandidate, FusionResult, ServiceKey

    candidate = FusionCandidate(ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "rate"), 1, 1.0)
    monkeypatch.setattr(decision, "_rank", lambda snapshot: FusionResult(top_candidates=(candidate,)))
    state["step"] = 1
    result = await decision(f"{path}\nPlease take the next action", state)
    assert isinstance(result, BenchmarkAction)
    assert result.name == "submit" and result.args == (["rate"],)


@pytest.mark.asyncio
async def test_gala_does_not_guess_when_metrics_are_unavailable() -> None:
    decision = GalaBenchmarkDecision()
    state = {
        "task_family": "detection",
        "step": 1,
        "available_actions": {"submit": {}},
        "namespace": "test-hotel-reservation",
    }
    with pytest.raises(ValueError, match="metric export"):
        await decision("get_metrics failed", state)


@pytest.mark.asyncio
async def test_analysis_uses_ranked_service_and_observed_image_drift(tmp_path: Path, monkeypatch) -> None:
    path = _metrics(tmp_path)
    decision = GalaBenchmarkDecision(export_root=tmp_path / "metrics_output")
    from k8s_incident_agent.agent.gala.models import FusionCandidate, FusionResult, ServiceKey
    candidate = FusionCandidate(ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "rate"), 1, 1.0)
    monkeypatch.setattr(decision, "_rank", lambda snapshot: FusionResult(top_candidates=(candidate,)))
    state = {
        "task_family": "analysis", "step": 0,
        "available_actions": {"get_metrics": {}, "exec_shell": {}, "submit": {}},
        "namespace": "test-hotel-reservation", "advertised_components": ("geo", "rate", "frontend"),
    }
    first = await decision("Please take the next action", state)
    assert first.name == "get_metrics"
    state["step"] = 1
    second = await decision(f"{path}\nPlease take the next action", state)
    assert second.name == "exec_shell"
    assert second.args == ("kubectl get deployments -n test-hotel-reservation -o json",)

    deployment = {
        "metadata": {"annotations": {"kubectl.kubernetes.io/last-applied-configuration": json.dumps({
            "spec": {"template": {"spec": {"containers": [{"name": "rate", "image": "good:1"}]}}}
        })}},
        "spec": {"template": {"spec": {"containers": [{"name": "rate", "image": "bad:2"}]}}},
    }
    state["step"] = 2
    deployment["metadata"]["name"] = "rate"
    result = await decision(json.dumps({"items": [deployment]}) + "\nPlease take the next action", state)
    assert result == BenchmarkAction("submit", args=({"system_level": "Application", "fault_type": "Misconfiguration"},))


@pytest.mark.asyncio
async def test_mitigation_uses_applied_image_and_verifies_rollout(tmp_path: Path, monkeypatch) -> None:
    path = _metrics(tmp_path)
    decision = GalaBenchmarkDecision(export_root=tmp_path / "metrics_output")
    from k8s_incident_agent.agent.gala.models import FusionCandidate, FusionResult, ServiceKey
    candidate = FusionCandidate(ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "rate"), 1, 1.0)
    monkeypatch.setattr(decision, "_rank", lambda snapshot: FusionResult(top_candidates=(candidate,)))
    state = {
        "task_family": "mitigation", "step": 0,
        "available_actions": {"get_metrics": {}, "exec_shell": {}, "submit": {}},
        "namespace": "test-hotel-reservation", "advertised_components": ("geo", "rate", "frontend"),
    }
    assert (await decision("Please take the next action", state)).name == "get_metrics"
    state["step"] = 1
    assert (await decision(str(path), state)).args == (
        "kubectl get deployments -n test-hotel-reservation -o json",)
    deployment = {
        "metadata": {"annotations": {"kubectl.kubernetes.io/last-applied-configuration": json.dumps({
            "spec": {"template": {"spec": {"containers": [{"name": "rate", "image": "good:1"}]}}}
        })}},
        "spec": {"template": {"spec": {"containers": [{"name": "rate", "image": "bad:2"}]}}},
    }
    state["step"] = 2
    deployment["metadata"]["name"] = "rate"
    repair = await decision(json.dumps({"items": [deployment]}), state)
    assert repair.args == ("kubectl set image deployment/rate rate=good:1 -n test-hotel-reservation",)
    state["step"] = 3
    rollout = await decision("deployment.apps/rate image updated", state)
    assert "kubectl rollout status deployment/rate" in rollout.args[0]
    state["step"] = 4
    assert await decision('deployment "rate" successfully rolled out', state) == BenchmarkAction("submit")


@pytest.mark.asyncio
async def test_mitigation_uses_observed_drift_when_metric_top_candidate_is_healthy(tmp_path: Path, monkeypatch) -> None:
    path = _metrics(tmp_path)
    decision = GalaBenchmarkDecision(export_root=tmp_path / "metrics_output")
    from k8s_incident_agent.agent.gala.models import FusionCandidate, FusionResult, ServiceKey
    candidate = FusionCandidate(ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "rate"), 1, 1.0)
    monkeypatch.setattr(decision, "_rank", lambda snapshot: FusionResult(top_candidates=(candidate,)))
    state = {"task_family": "mitigation", "step": 1,
             "available_actions": {"get_metrics": {}, "exec_shell": {}, "submit": {}},
             "namespace": "test-hotel-reservation", "advertised_components": ("geo", "rate", "frontend")}
    await decision(str(path), state)

    def deployment(name: str, image: str) -> dict:
        baseline = {"spec": {"template": {"spec": {"containers": [{"name": name, "image": "good:1"}]}}}}
        return {"metadata": {"name": name, "annotations": {
            "kubectl.kubernetes.io/last-applied-configuration": json.dumps(baseline)}},
                "spec": {"template": {"spec": {"containers": [{"name": name, "image": image}]}}}}

    state["step"] = 2
    repair = await decision(json.dumps({"items": [deployment("rate", "good:1"),
                                                  deployment("geo", "bad:2")]}), state)
    assert repair == BenchmarkAction("exec_shell", args=(
        "kubectl set image deployment/geo geo=good:1 -n test-hotel-reservation",))


def _detection_state(step: int) -> dict:
    return {"task_family": "detection", "step": step, "namespace": "test-hotel-reservation",
            "advertised_components": ("geo", "rate", "frontend"),
            "available_actions": {"get_metrics": {}, "submit": {}}}


@pytest.mark.parametrize("anomalous,expected", [("rate", "Yes"), ("none", "No")])
def test_static_rule_engine_reads_metric_export(tmp_path: Path, anomalous: str, expected: str) -> None:
    from k8s_incident_agent.agent.benchmark.runner import MetricDetectionDecision, static_rule_detects

    decision = MetricDetectionDecision(static_rule_detects, export_root=tmp_path / "metrics_output")
    assert decision("", _detection_state(0)) == BenchmarkAction("get_metrics", args=("test-hotel-reservation",))
    path = _metrics(tmp_path, anomalous=anomalous)
    assert decision(str(path), _detection_state(1)) == BenchmarkAction("submit", args=(expected,))


def test_metric_engine_fails_instead_of_defaulting_to_yes(tmp_path: Path) -> None:
    from k8s_incident_agent.agent.benchmark.runner import MetricDetectionDecision, fcadl_detects

    decision = MetricDetectionDecision(fcadl_detects, export_root=tmp_path / "metrics_output")
    with pytest.raises(ValueError, match="export path"):
        decision("Metrics data exported, but no path", _detection_state(1))
