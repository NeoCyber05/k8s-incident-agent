"""Agents for the iot2 environment: a deterministic reference and an LLM ReAct loop."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
import time
from typing import Any, Protocol

from aiops_its.benchmarks.its.env import IotEnvironment
from aiops_its.benchmarks.its.taxonomy import FAULT_TYPES, LAYERS, MITIGATION_ACTIONS, WORK_ORDER, classify_alert, static_playbook

Completion = Callable[..., Awaitable[Any]]
TOOL_RESULT_CHARS = 4000


class AgentProtocol(Protocol):
    name: str
    model: str | None

    async def run(self, env: IotEnvironment) -> None: ...


# Retain the short name used in the original task excerpt.
Agent = AgentProtocol


def _submit(env: IotEnvironment, task: str, payload: dict[str, Any]) -> dict[str, Any]:
    return env.call("submit_solution", {"task_name": task, "payload": payload})


class ScriptedTopologyAgent:
    """Deterministic tool-using reference: alarm-graph roots, sibling promotion, static playbook.

    Reads the public topology object directly instead of spending query_topology
    calls, so its operational metrics understate a tool-only agent's cost.
    """

    name = "agent_scripted"
    model: str | None = None

    async def run(self, env: IotEnvironment) -> None:
        if env.done:
            return
        env.start()
        topology = env.topology
        alarms = env.call("list_active_alarms").get("alarms", [])
        if env.done:
            return
        if not alarms:
            _submit(env, "detection", {"has_anomaly": False})
            return
        _submit(env, "detection", {"has_anomaly": True})
        if env.done:
            return
        first: dict[str, dict[str, Any]] = {}
        for alarm in sorted(alarms, key=lambda a: (-a.get("fired_s_ago", 0), str(a.get("node_id", "")),
                                                   str(a.get("name", "")))):
            if isinstance(alarm.get("node_id"), str) and alarm["node_id"] in topology:
                first.setdefault(alarm["node_id"], alarm)
        if not first:
            env.finish("active alarms have no known topology nodes")
            return
        roots = [n for n in first if not any(a in first for a in topology.ancestors(n))]
        siblings: dict[str, list[str]] = {}
        for node_id in roots:
            node = topology.node(node_id)
            if node.kind == "device" and node.parents:
                switch = next((p for p in node.parents if topology.node(p).kind == "switch"), None)
                if switch is not None:
                    siblings.setdefault(switch, []).append(node_id)
        promoted = sorted(switch for switch, kids in siblings.items() if len(kids) >= 3)
        demoted = {kid for switch in promoted for kid in siblings[switch]}
        primary = promoted + sorted((n for n in roots if n not in demoted),
                                    key=lambda n: (topology.depth(n), -first[n].get("fired_s_ago", 0), n))
        symptoms = [n for n in first if n not in primary]
        _submit(env, "localization", {"ranking": primary + symptoms, "symptoms": symptoms})
        if env.done:
            return
        findings = []
        for node_id in primary:
            if node_id in first:
                layer, fault = classify_alert(first[node_id].get("name", ""), first[node_id])
            else:
                layer, fault = "power_electrical", "PortFlapping"  # silent switch above flapping ports
            findings.append({"node_id": node_id, "layer": layer or "device_hardware",
                             "fault_type": fault or "HardwareFreeze"})
        _submit(env, "analysis", {"findings": findings,
                                  "reasoning_summary": f"Alarm-graph roots {primary}; {len(symptoms)} downstream nodes."})
        if env.done:
            return
        top = topology.node(primary[0])
        if top.kind == "uplink":
            spare = [u for u in topology.nodes("uplink") if u.site_id == top.site_id and u.id != top.id]
            action, target = ("switch_uplink_failover", top.site_id) if spare else (WORK_ORDER, top.id)
        elif top.id in first and top.type_spec is not None:
            action = static_playbook(first[top.id].get("name", ""), first[top.id], allowed_actions=top.type_spec.allowed_actions)
            target = top.id
        else:
            action, target = WORK_ORDER, top.id
        env.call("execute_device_action", {"action_name": action, "target_id": target})
        if not env.done:
            _submit(env, "mitigation", {})


def _function(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


TOOL_SCHEMAS: list[dict[str, Any]] = [
    _function("query_topology", "Topology: sites/uplinks/cabinets when node_id is omitted; otherwise the node, "
              "its ancestors (switch, cabinet, uplink, site) and children up to depth.",
              {"node_id": {"type": "string"}, "depth": {"type": "integer", "minimum": 1, "maximum": 3}}, []),
    _function("get_telemetry_series", "Time series of one node. metric_name is an exporter series (e.g. its_device_up) "
              "or a catalog metric key; '*' lists available series. Times are seconds relative to now (<= 0).",
              {"node_id": {"type": "string"}, "metric_name": {"type": "string"},
               "start_time": {"type": "number"}, "end_time": {"type": "number"}}, ["node_id", "metric_name"]),
    _function("check_device_connectivity", "Latest up/ping/PoE/stream state of a device, switch or uplink; "
              "grid/UPS state of a cabinet. null means no fresh sample.", {"node_id": {"type": "string"}}, ["node_id"]),
    _function("list_active_alarms", "Currently firing alarms, oldest first.", {"site_id": {"type": "string"}}, []),
    _function("execute_device_action", "Run one mitigation after submitting analysis. reset_poe_port/reboot_device "
              "target a device, switch_uplink_failover targets a site, create_field_work_order targets any node.",
              {"action_name": {"type": "string", "enum": list(MITIGATION_ACTIONS)}, "target_id": {"type": "string"},
               "parameters": {"type": "object"}}, ["action_name", "target_id"]),
    _function("submit_solution", "Submit one task, in order detection, localization, analysis, mitigation.",
              {"task_name": {"type": "string", "enum": ["detection", "localization", "analysis", "mitigation"]},
               "payload": {"type": "object"}}, ["task_name", "payload"]),
]

SYSTEM_PROMPT = f"""You are the on-call AIOps engineer for a road-traffic IoT network (cameras, signal controllers,
VMS boards and environmental sensors behind PoE switches, power cabinets with UPS, and fibre/LTE uplinks).
Investigate with tools; never assume a device state you have not observed. Submit with submit_solution:
1. detection: {{"has_anomaly": bool}} (if false, the session ends)
2. localization: {{"ranking": [node ids, most likely root cause first], "symptoms": [node ids that are only downstream effects]}}
3. analysis: {{"findings": [{{"node_id": str, "layer": one of {list(LAYERS)}, "fault_type": one of {list(FAULT_TYPES)}}}], "reasoning_summary": str citing observed values}}
   Use one finding per independent root cause.
4. mitigation: {{}} after running actions with execute_device_action. Remote actions restart devices for about a
   minute, so acting on healthy devices causes outages. Physical faults need create_field_work_order."""


class LlmReactAgent:
    def __init__(self, model: str, *, completion: Completion | None = None, max_turns: int = 20,
                 temperature: float = 0.0, name: str | None = None) -> None:
        if completion is None:
            import litellm

            completion = litellm.acompletion
        self.model = model
        self.name = name or f"agent_llm:{model}"
        self._completion = completion
        self.max_turns = max_turns
        self.temperature = temperature

    async def run(self, env: IotEnvironment) -> None:
        if env.done:
            return
        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT},
                                          {"role": "user", "content": env.start()}]
        ops = env.prediction.operations
        for _ in range(self.max_turns):
            if env.done:
                return
            started = time.perf_counter()
            response = await self._completion(model=self.model, messages=messages, tools=TOOL_SCHEMAS,
                                              tool_choice="auto", temperature=self.temperature)
            ops.wall_s += time.perf_counter() - started
            ops.turns += 1
            usage = getattr(response, "usage", None)
            ops.tokens_in += int(getattr(usage, "prompt_tokens", 0) or 0)
            ops.tokens_out += int(getattr(usage, "completion_tokens", 0) or 0)
            message = response.choices[0].message
            calls = list(getattr(message, "tool_calls", None) or [])
            entry: dict[str, Any] = {"role": "assistant", "content": message.content or ""}
            if calls:
                entry["tool_calls"] = [{"id": c.id, "type": "function", "function": {
                    "name": c.function.name, "arguments": c.function.arguments}} for c in calls]
            messages.append(entry)
            if not calls:
                messages.append({"role": "user", "content": "Call a tool or submit the next task."})
                continue
            for call in calls:
                result = env.call_json(call.function.name, call.function.arguments)
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": json.dumps(result, default=str, ensure_ascii=False)[:TOOL_RESULT_CHARS]})
        env.finish("turn budget exhausted")
