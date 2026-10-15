"""AIOpsLab-style interactive session over one simulated IoT case (spec §5).

The agent sees observed telemetry only: the series store (with telemetry gaps
applied), fired alerts and the public topology. Ground truth (case roots,
expected mitigation, simulator truth) stays with the evaluator. Every tool
call costs ``tool_cost_s`` of simulated time, so the fault keeps evolving
while the agent investigates and slower investigations score later TTx.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from aiops_its.benchmarks.its.mitigation import (
    REBOOT_DOWNTIME_S, VERIFY_WINDOW_S, ToolError, execute, healthy_devices, verify,
)
from aiops_its.benchmarks.its.models import BenchmarkCase, Finding, TaskPrediction
from aiops_its.benchmarks.its.offline import SimRun
from aiops_its.benchmarks.its.rules import RuleSpec
from aiops_its.benchmarks.its.taxonomy import FAULT_TYPES, LAYERS, MITIGATION_ACTIONS, WORK_ORDER
from aiops_its.its.topology import Topology, TopologyNode

TASK_ORDER: tuple[str, ...] = ("detection", "localization", "analysis", "mitigation")
MAX_POINTS = 60
CLIP_CHARS = 1500
PROBES: dict[str, dict[str, str]] = {
    "device": {"up": "its_device_up", "ping": "its_device_host_reachable",
               "poe_watts": "its_switch_port_poe_watts", "stream_fps": "its_camera_fps"},
    "switch": {"up": "its_switch_up"},
    "uplink": {"up": "its_uplink_up"},
    "cabinet": {"grid_ok": "its_cabinet_power_supply_ok", "ups_ratio": "its_cabinet_ups_battery_ratio",
                "telemetry_up": "its_cabinet_telemetry_up"},
}


@dataclass(frozen=True)
class EnvSettings:
    session_start_s: float = 60.0
    tool_cost_s: float = 5.0
    max_tool_calls: int = 30
    verify_window_s: float = VERIFY_WINDOW_S
    reboot_downtime_s: float = REBOOT_DOWNTIME_S

    def __post_init__(self) -> None:
        if type(self.max_tool_calls) is not int or self.max_tool_calls < 1:
            raise ValueError("max_tool_calls must be a positive integer")
        for name in ("session_start_s", "tool_cost_s", "verify_window_s", "reboot_downtime_s"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite nonnegative number")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Detection(_Strict):
    has_anomaly: bool


class _Localization(_Strict):
    ranking: list[str] = Field(min_length=1)
    symptoms: list[str] = Field(default_factory=list)


class _Finding(_Strict):
    node_id: str
    layer: str
    fault_type: str

    @field_validator("layer")
    @classmethod
    def _known_layer(cls, value: str) -> str:
        if value not in LAYERS:
            raise ValueError(f"layer must be one of {LAYERS}")
        return value

    @field_validator("fault_type")
    @classmethod
    def _known_fault(cls, value: str) -> str:
        if value not in FAULT_TYPES:
            raise ValueError(f"fault_type must be one of {FAULT_TYPES}")
        return value


class _Analysis(_Strict):
    findings: list[_Finding] = Field(min_length=1)
    reasoning_summary: str = Field(min_length=1)


class _Mitigation(_Strict):
    pass


SUBMISSIONS: dict[str, type[_Strict]] = {
    "detection": _Detection, "localization": _Localization, "analysis": _Analysis, "mitigation": _Mitigation,
}


def _clip(result: Mapping[str, Any]) -> str:
    return json.dumps(result, default=str, ensure_ascii=False)[:CLIP_CHARS]


class IotEnvironment:
    def __init__(
        self, case: BenchmarkCase, topology: Topology, specs: Mapping[str, RuleSpec], *, step_seconds: float,
        warmup_seconds: float, seed: int, system: str, settings: EnvSettings = EnvSettings(),
    ) -> None:
        if isinstance(step_seconds, bool) or not isinstance(step_seconds, (int, float)) or not math.isfinite(step_seconds) or step_seconds <= 0:
            raise ValueError("step_seconds must be a finite positive number")
        if isinstance(warmup_seconds, bool) or not isinstance(warmup_seconds, (int, float)) or not math.isfinite(warmup_seconds) or warmup_seconds < 0:
            raise ValueError("warmup_seconds must be a finite nonnegative number")
        self.case = case
        self.topology = topology
        self.settings = settings
        self.run = SimRun(case, topology, dict(specs), step_seconds=step_seconds, warmup_seconds=warmup_seconds, seed=seed)
        self.prediction = TaskPrediction(system=system)
        self.trajectory: list[dict[str, Any]] = []
        self.submitted: list[str] = []
        self.done = False
        self.end_reason: str | None = None
        self._actions: list[tuple[str, str, float]] = []
        self._healthy_before: frozenset[str] | None = None
        self._tools: dict[str, Callable[..., dict[str, Any]]] = {
            "query_topology": self._query_topology,
            "get_telemetry_series": self._get_telemetry_series,
            "check_device_connectivity": self._check_device_connectivity,
            "list_active_alarms": self._list_active_alarms,
            "execute_device_action": self._execute_device_action,
            "submit_solution": self._submit_solution,
        }

    @property
    def now(self) -> float:
        return self.run.now

    def start(self) -> str:
        """Advance to the fixed session start (independent of alerts, so no label leaks)."""
        self._advance_to(self.run.fault_at + self.settings.session_start_s)
        sites = sorted(n.id for n in self.topology.nodes("site"))
        return (
            f"IoT/ITS road network with {len(sites)} sites: {', '.join(sites)}. "
            "Decide whether an incident is in progress, then localize, analyse and mitigate it. "
            "Times are seconds relative to now. Submit tasks with submit_solution in this order: "
            "detection, localization, analysis, mitigation (execute actions before submitting mitigation)."
        )

    # -- dispatch -------------------------------------------------------------

    def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self._dispatch(name, {} if arguments is None else arguments)

    def _dispatch(self, name: str, arguments: Any, *, malformed: bool = False) -> dict[str, Any]:
        if self.done:
            return {"error": f"session finished ({self.end_reason})"}
        ops = self.prediction.operations
        ops.tool_calls += 1
        called_at = self.now
        try:
            if malformed or not isinstance(arguments, Mapping):
                raise ToolError("arguments must be a JSON object")
            args = dict(arguments)
            if any(not isinstance(key, str) for key in args):
                raise ToolError("argument keys must be strings")
            if not isinstance(name, str):
                raise ToolError("tool name must be a string")
            tool = self._tools.get(name)
            if tool is None:
                raise ToolError(f"unknown tool {name!r}; tools: {sorted(self._tools)}")
            result = tool(**args)
            ops.valid_tool_calls += 1
        except TypeError as exc:
            result = {"error": f"bad arguments for {name}: {exc}"}
        except (ToolError, ValidationError, ValueError) as exc:
            result = {"error": str(exc)}
        self.trajectory.append({"t": round(called_at - self.run.fault_at, 1), "tool": name, "args": arguments,
                                "result": _clip(result)})
        self._advance_to(self.now + self.settings.tool_cost_s)
        if not self.done and ops.tool_calls >= self.settings.max_tool_calls:
            self.finish("tool budget exhausted")
        return result

    def call_json(self, name: str, raw: str | None) -> dict[str, Any]:
        try:
            args = json.loads("{}" if raw is None else raw)
        except (json.JSONDecodeError, TypeError):
            return self._dispatch(name, raw, malformed=True)
        if not isinstance(args, dict):
            return self._dispatch(name, raw, malformed=True)
        return self.call(name, args)

    def finish(self, reason: str) -> None:
        if self.done:
            return
        self.done, self.end_reason = True, reason
        if self._actions and self.prediction.mitigation is None:
            self.prediction.mitigation = self._verify()

    # -- internals ---------------------------------------------------------------

    def _advance_to(self, t: float) -> None:
        while self.run.now < t:
            self.run.tick()

    def _verify(self):
        return verify(self.run, self.case, self._actions, self._healthy_before or frozenset(),
                      window_s=self.settings.verify_window_s)

    def _node(self, node_id: Any) -> TopologyNode:
        if not isinstance(node_id, str):
            raise ToolError("node_id must be a string")
        node = self.topology.get(node_id)
        if node is None:
            raise ToolError(f"unknown node {node_id!r}")
        return node

    def _latest(self, metric: str, node_id: str) -> float | None:
        return next((s.value for s in self.run.store.instant(metric) if node_id in s.labels.values()), None)

    # -- investigation tools -----------------------------------------------------

    def _query_topology(self, node_id: str | None = None, depth: int = 1) -> dict[str, Any]:
        if type(depth) is not int:
            raise ToolError("depth must be an integer")
        if node_id is None:
            return {"sites": [
                {"id": site.id,
                 "uplinks": [u.id for u in self.topology.nodes("uplink") if u.site_id == site.id],
                 "cabinets": [c.id for c in self.topology.nodes("cabinet") if c.site_id == site.id]}
                for site in sorted(self.topology.nodes("site"), key=lambda n: n.id)
            ]}
        node = self._node(node_id)
        children: dict[str, list[str]] = {}
        frontier = [node.id]
        for _ in range(max(1, min(int(depth), 3))):
            following: list[str] = []
            for current in frontier:
                children[current] = list(self.topology.children(current))
                following.extend(children[current])
            frontier = following
        public = node.as_public_dict()
        for metric in public.get("type", {}).get("metrics", []):
            metric.pop("sim", None)
        return {"node": public, "ancestors": list(self.topology.ancestors(node.id)), "children": children}

    def _get_telemetry_series(self, node_id: str, metric_name: str, start_time: float = -600,
                              end_time: float = 0) -> dict[str, Any]:
        node = self._node(node_id)
        if not isinstance(metric_name, str):
            raise ToolError("metric_name must be a string")
        if metric_name == "*":
            return {"node_id": node.id, "available": sorted(self.run.store.history(node.id))}
        if any(isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t)
               for t in (start_time, end_time)):
            raise ToolError("time bounds must be finite numbers")
        start, end = float(start_time), float(end_time)
        if not start < end <= 0:
            raise ToolError("need start_time < end_time <= 0 (seconds relative to now)")
        series = self.run.store.history(node.id, str(metric_name))
        if not series:
            raise ToolError(f"no series {metric_name!r} for {node.id}; use metric_name='*' to list them")
        low, high = self.now + start, self.now + end
        out = {}
        for key, points in series.items():
            window = [(round(t - self.now, 1), None if v is None else round(v, 4))
                      for t, v in points if low <= t <= high]
            if len(window) > MAX_POINTS:
                window = [window[i * (len(window) - 1) // (MAX_POINTS - 1)] for i in range(MAX_POINTS)]
            out[key] = window
        return {"node_id": node.id, "series": out}

    def _check_device_connectivity(self, node_id: str) -> dict[str, Any]:
        node = self._node(node_id)
        probes = PROBES.get(node.kind)
        if probes is None:
            raise ToolError("connectivity applies to devices, switches, uplinks and cabinets")
        return {"node_id": node.id, "kind": node.kind,
                **{key: self._latest(metric, node.id) for key, metric in probes.items()},
                "note": "null = no fresh sample (stale, withheld or not applicable)"}

    def _list_active_alarms(self, site_id: str | None = None) -> dict[str, Any]:
        if site_id is not None and self._node(site_id).kind != "site":
            raise ToolError("site_id must identify a site")
        alarms = sorted((a for a in self.run.evaluator.alerts()
                         if a.resolved_at is None and (site_id is None or a.site == site_id)),
                        key=lambda a: (a.fired_at, a.alert_id))
        return {"total": len(alarms), "alarms": [
            {"name": a.name, "node_id": a.node_id, "site": a.site, "fired_s_ago": round(self.now - a.fired_at, 1),
             **{k: a.labels[k] for k in ("severity", "metric", "meaning") if k in a.labels}}
            for a in alarms[:100]
        ]}

    # -- write tools ---------------------------------------------------------------

    def _execute_device_action(self, action_name: str, target_id: str,
                               parameters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if "analysis" not in self.submitted:
            raise ToolError("submit analysis before executing a mitigation")
        if not isinstance(action_name, str) or action_name not in MITIGATION_ACTIONS:
            raise ToolError(f"unknown action {action_name!r}; choose one of {MITIGATION_ACTIONS}")
        if not isinstance(target_id, str):
            raise ToolError("target_id must be a string")
        if parameters is not None and (not isinstance(parameters, Mapping) or parameters):
            raise ToolError("these actions accept no parameters")
        if self._healthy_before is None:
            self._healthy_before = healthy_devices(self.run)
        execute(self.run, str(action_name), str(target_id), downtime_s=self.settings.reboot_downtime_s)
        self._actions.append((str(action_name), str(target_id), self.now))
        status = "work order created" if action_name == WORK_ORDER else "executed"
        return {"action": action_name, "target": target_id, "status": status}  # simulator truth stays hidden

    def _submit_solution(self, task_name: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if len(self.submitted) == len(TASK_ORDER):
            raise ToolError("all tasks already submitted")
        expected = TASK_ORDER[len(self.submitted)]
        if task_name != expected:
            raise ToolError(f"submit {expected!r} next")
        if payload is not None and not isinstance(payload, Mapping):
            raise ToolError("payload must be an object")
        data = SUBMISSIONS[expected].model_validate(dict(payload) if payload is not None else {})
        pred, now = self.prediction, self.now
        if isinstance(data, _Detection):
            pred.detected, pred.detected_at = data.has_anomaly, now
        elif isinstance(data, _Localization):
            nodes = [self._node(n) for n in data.ranking]
            for n in data.symptoms:
                self._node(n)
            by_site: dict[str, list[str]] = {}
            for node in nodes:
                by_site.setdefault(node.site_id, []).append(node.id)
            pred.ranking_by_site = {site: tuple(ids) for site, ids in by_site.items()}
            pred.symptoms, pred.localized_at = tuple(data.symptoms), now
        elif isinstance(data, _Analysis):
            for finding in data.findings:
                self._node(finding.node_id)
            pred.findings = tuple(Finding(f.node_id, f.layer, f.fault_type) for f in data.findings)
            pred.reasoning, pred.analysed_at = data.reasoning_summary, now
        self.submitted.append(expected)
        if isinstance(data, _Detection) and not data.has_anomaly:
            self.finish("no anomaly declared")
        elif isinstance(data, _Mitigation):
            if self._actions:
                pred.mitigation = self._verify()
            self.finish("all tasks submitted")
        following = TASK_ORDER[len(self.submitted)] if len(self.submitted) < len(TASK_ORDER) else None
        return {"accepted": expected, "next": None if self.done else following}
