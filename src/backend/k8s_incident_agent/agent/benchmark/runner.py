"""Run VietOps against the official AIOpsLab Orchestrator.

Kubernetes and AIOpsLab imports stay inside live-run helpers so unit tests can
import the pure functions without a cluster.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import pandas as pd

from k8s_incident_agent.agent.benchmark.adapter import AiopsItsBenchmarkAgent
from k8s_incident_agent.agent.benchmark.decision import LiteLlmBenchmarkDecision
from k8s_incident_agent.agent.benchmark.gala_adapter import GalaBenchmarkDecision, fcadl_detects, load_metric_snapshot
from k8s_incident_agent.agent.benchmark.protocol import BenchmarkAction
from k8s_incident_agent.detection.service import StaticSigmaRuleDetector
from k8s_incident_agent.platform_kernel.config import settings

DEFAULT_PROBLEMS = (
    "misconfig_app_hotel_res-detection-1",
    "misconfig_app_hotel_res-localization-1",
    "misconfig_app_hotel_res-analysis-1",
)

MITIGATION_PROBLEMS = (
    "k8s_target_port-misconfig-mitigation-1",
    "k8s_target_port-misconfig-mitigation-2",
    "k8s_target_port-misconfig-mitigation-3",
    "auth_miss_mongodb-mitigation-1",
    "revoke_auth_mongodb-mitigation-1",
    "revoke_auth_mongodb-mitigation-2",
    "user_unregistered_mongodb-mitigation-1",
    "user_unregistered_mongodb-mitigation-2",
    "misconfig_app_hotel_res-mitigation-1",
    "scale_pod_zero_social_net-mitigation-1",
    "assign_to_non_existent_node_social_net-mitigation-1",
)

_TASK_FAMILIES = ("detection", "localization", "analysis", "mitigation")


def advertised_components_from_services(service_names: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted({name for name in service_names if name}))


def task_family_from_problem_id(problem_id: str) -> str:
    for family in _TASK_FAMILIES:
        # noop_detection_<app>-1 is AIOpsLab's no-fault negative control.
        if f"-{family}-" in problem_id or problem_id.startswith(f"noop_{family}_"):
            return family
    raise ValueError(f"cannot parse task family from {problem_id!r}")


def stub_decision(observation: str, state: dict[str, Any]) -> BenchmarkAction | str:
    """Deterministic Detection path used to prove the cluster without an LLM."""
    family = str(state.get("task_family") or "")
    step = int(state.get("step") or 0)
    namespace = str(state.get("namespace") or "test-hotel-reservation")
    if family == "detection" and step == 0 and "get_logs" in (state.get("available_actions") or {}):
        return BenchmarkAction("get_logs", args=(namespace, "geo"))
    if family == "detection":
        return "```\nsubmit('Yes')\n```"
    if family == "localization":
        return "```\nsubmit(['geo'])\n```"
    if family == "analysis":
        return '```\nsubmit({"system_level": "Application", "fault_type": "Misconfiguration"})\n```'
    if family == "mitigation" and step == 0:
        return BenchmarkAction("exec_shell", args=(f"kubectl get pods -n {namespace}",))
    if family == "mitigation":
        return "```\nsubmit()\n```"
    raise ValueError(f"stub decision does not support task family {family!r}")


class MetricDetectionDecision:
    """Detection-only engine over the exported AIOpsLab metrics; other families use the stub path.

    Unreadable exports raise, so the run is recorded as a failure rather than a default answer.
    """

    def __init__(self, detect: Callable[[pd.DataFrame], bool], *, export_root: Path | None = None) -> None:
        self._detect = detect
        self.export_root = export_root or Path.cwd() / "metrics_output"

    def __call__(self, observation: str, state: dict[str, Any]) -> BenchmarkAction | str:
        if str(state.get("task_family") or "") != "detection":
            return stub_decision(observation, state)
        namespace = str(state.get("namespace") or "test-hotel-reservation")
        if int(state.get("step") or 0) == 0:
            if "get_metrics" not in (state.get("available_actions") or {}):
                raise ValueError("AIOpsLab task did not advertise get_metrics")
            return BenchmarkAction("get_metrics", args=(namespace,))
        _, frame = load_metric_snapshot(
            observation, namespace=namespace,
            advertised=tuple(state.get("advertised_components") or ()), export_root=self.export_root,
        )
        return BenchmarkAction("submit", args=("Yes" if self._detect(frame) else "No",))


def static_rule_detects(frame: pd.DataFrame) -> bool:
    return StaticSigmaRuleDetector().detect(frame).has_anomaly


def score_from_results(results: dict[str, Any]) -> str:
    if "Detection Accuracy" in results:
        return str(results["Detection Accuracy"])
    if "Localization Accuracy" in results:
        return str(results["Localization Accuracy"])
    if "success" in results:
        return "success" if results["success"] else "failed"
    return "unknown"


def time_metric_from_results(results: dict[str, Any]) -> tuple[str, Any]:
    for key in ("TTD", "TTL", "TTA", "TTM"):
        if key in results:
            return key, results[key]
    return "", None


def summarize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    results = payload.get("results") or {}
    time_key, time_value = time_metric_from_results(results)
    vietops = payload.get("vietops") or {}
    return {
        "problem_id": payload.get("problem_id"),
        "task_family": vietops.get("task_family"),
        "score": score_from_results(results),
        "time_metric": time_key,
        "time_value": time_value,
        "steps": results.get("steps", vietops.get("steps")),
        "in_tokens": results.get("in_tokens"),
        "out_tokens": results.get("out_tokens"),
        "model": vietops.get("model"),
        "engine": vietops.get("engine"),
        "failure": payload.get("failure"),
        "session_id": payload.get("session_id"),
    }


def render_summary_markdown(rows: Sequence[dict[str, Any]], *, model: str | None) -> str:
    lines = [
        "# VietOps AIOpsLab results",
        f"Model: {model or 'unknown'}",
        "",
        "| problem_id | family | score | time | steps | in_tokens | out_tokens |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        time_cell = ""
        if row.get("time_metric"):
            time_cell = f"{row['time_metric']}={row.get('time_value')}"
        lines.append(
            "| {problem_id} | {task_family} | {score} | {time} | {steps} | {in_tokens} | {out_tokens} |".format(
                problem_id=row.get("problem_id") or "",
                task_family=row.get("task_family") or "",
                score=row.get("score") or "",
                time=time_cell,
                steps=row.get("steps") if row.get("steps") is not None else "",
                in_tokens=row.get("in_tokens") if row.get("in_tokens") is not None else "",
                out_tokens=row.get("out_tokens") if row.get("out_tokens") is not None else "",
            )
        )
    lines.append("")
    return "\n".join(lines)


def write_summary(
    rows: Sequence[dict[str, Any]],
    results_dir: Path,
    *,
    model: str | None,
    prefix: str = "latest",
) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    json_path = results_dir / f"{prefix}-summary.json"
    md_path = results_dir / f"{prefix}-summary.md"
    document = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "rows": list(rows),
    }
    json_path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    md_path.write_text(render_summary_markdown(rows, model=model), encoding="utf-8")
    return md_path


def _service_names(namespace: str) -> list[str]:
    from aiopslab.service.kubectl import KubeCtl

    listing = KubeCtl().list_services(namespace)
    return [item.metadata.name for item in listing.items if item.metadata and item.metadata.name]


async def run_problem(
    problem_id: str,
    *,
    max_steps: int = 12,
    stub: bool = False,
    engine: str = "gala_plus",
    allow_write: bool = False,
    approved_commands: Sequence[str] = (),
    runtime: Any | None = None,
    lab_run_id: str | None = None,
) -> dict[str, Any]:
    family = task_family_from_problem_id(problem_id)
    runtime_run_id: str | None = None
    runtime_start_failure: str | None = None
    if runtime is not None:
        application_id = (
            "hotel-reservation"
            if "hotel_res" in problem_id
            else "social-network"
            if "social_network" in problem_id
            else "hotel-reservation"
        )
        run_id = lab_run_id or f"bench-{problem_id}"
        try:
            if hasattr(runtime, "start_experiment"):
                await runtime.start_experiment({
                    "lab_run_id": run_id,
                    "problem_id": problem_id,
                    "application_id": application_id,
                    "target_generation": "gen-1",
                })
                runtime_run_id = run_id
            elif hasattr(runtime, "start"):
                await runtime.start(problem_id)
                runtime_run_id = run_id
        except Exception as exc:
            runtime_start_failure = f"{type(exc).__name__}: {exc}"

    payload: dict[str, Any] = {"problem_id": problem_id}
    agent_step = 0
    agent_decision_seconds = 0.0
    agent_duration = 0.0
    try:
        from aiopslab.orchestrator import Orchestrator

        orch = Orchestrator()
        if stub or engine == "stub":
            decision: Any = stub_decision
        elif engine == "gala_plus":
            decision = GalaBenchmarkDecision()
        elif engine == "fcadl":
            decision = MetricDetectionDecision(fcadl_detects)
        elif engine in {"prometheus", "prometheus_rule", "static"}:
            decision = MetricDetectionDecision(static_rule_detects)
        else:
            decision = LiteLlmBenchmarkDecision()
        agent = AiopsItsBenchmarkAgent(
            decision,
            available_actions={"submit": {}},
            problem_id=problem_id,
            task_family=family,
            max_steps=max_steps,
            allow_write=allow_write,
            approved_commands=tuple(approved_commands),
            namespace="test-hotel-reservation",
        )
        orch.register_agent(agent, name="vietops")
        problem_desc, instructions, apis = orch.init_problem(problem_id)
        namespace = getattr(orch.session.problem, "namespace", agent.session.namespace)
        agent.session.namespace = namespace
        try:
            agent.session.advertised_components = advertised_components_from_services(
                _service_names(namespace)
            )
        except Exception:
            agent.session.advertised_components = ()
        agent.init_context(problem_desc, instructions, apis)
        try:
            await orch.start_problem(max_steps=max_steps)
            payload = orch.session.to_dict()
        except Exception as exc:
            payload = (
                orch.session.to_dict()
                if getattr(orch, "session", None) is not None
                else {"problem_id": problem_id}
            )
            payload["failure"] = f"{type(exc).__name__}: {exc}"
        agent_step = agent.session.step
        agent_decision_seconds = agent.session.decision_seconds
        agent_duration = agent.total_duration_seconds
    except Exception as exc:
        payload["failure"] = f"{type(exc).__name__}: {exc}"

    if runtime is not None and runtime_run_id is not None:
        try:
            if hasattr(runtime, "recover_experiment"):
                await runtime.recover_experiment(runtime_run_id)
            elif hasattr(runtime, "recover"):
                await runtime.recover(runtime_run_id)
        except Exception as exc:
            payload["runtime_recovery_failure"] = f"{type(exc).__name__}: {exc}"
    if runtime_start_failure is not None:
        payload["runtime_start_failure"] = runtime_start_failure

    payload["vietops"] = {
        "model": None if stub or engine == "stub" else (
            "gala_plus_metric_deployment" if engine == "gala_plus" and family in {"analysis", "mitigation"}
            else "gala_plus_metrics" if engine == "gala_plus" and family in {"detection", "localization"}
            else settings.LLM_MODEL
        ),
        "engine": (
            "gala_plus_metric_deployment" if engine == "gala_plus" and family in {"analysis", "mitigation"}
            else "gala_plus_metrics" if engine == "gala_plus" and family in {"detection", "localization"}
            else "llm_fallback" if engine == "gala_plus" else engine
        ),
        "steps": agent_step,
        "decision_seconds": agent_decision_seconds,
        "total_duration_seconds": agent_duration,
        "task_family": family,
        "stub": stub,
    }
    return payload
