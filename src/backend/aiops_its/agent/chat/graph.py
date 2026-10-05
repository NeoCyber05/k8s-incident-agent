"""Custom LangGraph orchestration for read-only operator chat."""

from __future__ import annotations

import json
import re
import time
import unicodedata
from typing import Any, Sequence

try:
    from langgraph.graph import END, START, StateGraph
except ImportError:  # pragma: no cover
    END = START = StateGraph = None  # type: ignore[assignment]

from aiops_its.agent.chat.schemas import ChatDecision, ChatToolCall
from aiops_its.agent.chat.state import ChatGraphState
from aiops_its.agent.tools.base import ToolResult

_OPERATIONAL_TERMS = (
    "alert",
    "baseline",
    "cpu",
    "deployment",
    "error",
    "event",
    "firing",
    "he thong",
    "health",
    "incident",
    "kubernetes",
    "k8s",
    "latency",
    "lab",
    "log",
    "loki",
    "memory",
    "metric",
    "mo phong",
    "node",
    "outlier",
    "pod",
    "prometheus",
    "ram",
    "request",
    "restart",
    "service",
    "simulation",
    "status",
    "su co",
    "system",
    "telemetry",
    "trace",
    "traffic",
    "workload",
    # Remediation requests must start from live evidence, never from assumptions.
    "xu ly",
    "khac phuc",
    "khoi phuc",
    "sua loi",
    "fix",
    "remediat",
    "recover",
)

_REMEDIATION_TERMS = ("xu ly", "khoi phuc", "sua loi", "fix", "remediat", "recover")

# ITS field-device vocabulary. Matched as whole words on the accent-folded text;
# short words that collide once accents are dropped ("tủ" vs "từ"/"tự") are
# matched on the accented text instead.
_ITS_TERMS_FOLDED = re.compile(
    r"\b(?:cameras?|cam bien|sensors?|switch(?:es)?|poe|nga tu|nga-tu-\w+|nhiet do|temperature|"
    r"mat dien|mat nguon|power outage|ups|bitrate|fps|khung hinh|ong kinh|lens|cap quang|fiber|fibre|"
    r"uplink|tu ky thuat|tu dien|cabinets?|den giao thong|traffic light|iot)\b"
)
_ITS_TERMS_RAW = re.compile(r"(?<!\w)(?:tủ|quạt)(?!\w)")
_ITS_NODE_ID = re.compile(r"\b(?:cam|iot|cb|sw|fiber)-[a-z0-9]+(?:-[a-z0-9]+)*\b")
_ITS_ALERT_NAME = re.compile(r"\bITS[A-Z]\w+")

_ITS_WHY_TERMS = (
    "tai sao", "vi sao", "why", "nguyen nhan", "root cause", "patient", "chet", "hong", "offline",
    "down", "mat ket noi", "mat tin hieu", "khong len", "reset", "reboot", "khoi dong lai",
)
_ITS_INCIDENT_TERMS = ("su co", "incident")
_ITS_IMPACT_TERMS = ("blast radius", "anh huong", "impact", "neu", "what if")
_ITS_HISTORY_TERMS = ("lich su", "history", "xu huong", "trend", "bao lau", "chap chon", "flap")
ITS_UPSTREAM_TOOL = "locate_its_upstream_failure"
ITS_POE_RESET_TOOL = "its_reset_poe_port"
_ITS_PROPOSAL_TOOLS = frozenset({"its_reset_poe_port", "its_reboot_device", "its_create_field_work_order"})

# Some models echo the decision schema ("kind: respond\nmessage: ...\ntool_calls: []")
# into the streamed answer; the operator must only see the message text.
_DECISION_ENVELOPE = re.compile(r"^\s*kind:\s*\w+\s*\n\s*message:\s*", re.IGNORECASE)
_DECISION_TRAILER = re.compile(r"^\s*tool_calls:\s*\[.*\]\s*$", re.IGNORECASE | re.DOTALL)


class _AnswerSanitizer:
    """Streams answer text while removing a leaked decision envelope.

    The head is held until it is clearly not an envelope; the current last line
    is held until the next newline so a trailing ``tool_calls`` line can be dropped.
    """

    def __init__(self) -> None:
        self._head: str | None = ""
        self._tail = ""

    def feed(self, chunk: str) -> str:
        if self._head is not None:
            self._head += chunk
            if self._head_undecided():
                return ""
            chunk, self._head = _DECISION_ENVELOPE.sub("", self._head, count=1), None
        self._tail += chunk
        cut = self._tail.rfind("\n")
        if cut < 0:
            return ""
        ready, self._tail = self._tail[:cut], self._tail[cut:]
        return ready

    def finish(self) -> str:
        # While the head is still held nothing has reached the tail yet.
        rest = self._tail if self._head is None else _DECISION_ENVELOPE.sub("", self._head, count=1)
        self._head, self._tail = None, ""
        lines = rest.split("\n")
        if lines and _DECISION_TRAILER.match(lines[-1]):
            lines.pop()
            return "\n".join(lines).rstrip()
        return rest

    def _head_undecided(self) -> bool:
        head = (self._head or "").lstrip().casefold()
        if len(head) > 200:
            return False
        if len(head) < len("kind:"):
            return "kind:".startswith(head)
        return head.startswith("kind:") and _DECISION_ENVELOPE.match(self._head or "") is None


def _fold_text(value: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(character)
    )


def is_its_request(message: str) -> bool:
    """Whether the request is about ITS field devices rather than Kubernetes workloads."""
    folded = _fold_text(message)
    return bool(
        _ITS_TERMS_FOLDED.search(folded)
        or _ITS_NODE_ID.search(folded)
        or _ITS_TERMS_RAW.search(message.casefold())
        or _ITS_ALERT_NAME.search(message)
    )


def request_requires_evidence(message: str) -> bool:
    """Return whether the request asks for a claim about live operations."""
    folded = _fold_text(message)
    return any(term in folded for term in _OPERATIONAL_TERMS) or is_its_request(message)


def _select_its_tool(message: str) -> str:
    folded = _fold_text(message)
    names_node = bool(_ITS_NODE_ID.search(folded))
    if any(term in folded for term in _ITS_HISTORY_TERMS):
        return "query_its_metric_history" if names_node else "inspect_its_field_state"
    if names_node and any(term in folded for term in _ITS_WHY_TERMS):
        return ITS_UPSTREAM_TOOL
    if any(term in folded for term in _ITS_IMPACT_TERMS):
        return "compute_its_blast_radius" if names_node else "inspect_its_field_state"
    if any(term in folded for term in _ITS_INCIDENT_TERMS) or _ITS_ALERT_NAME.search(message):
        return "list_its_incidents"
    return "inspect_its_field_state"


def select_evidence_tools(message: str, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Narrow the first grounded check to the most relevant data source."""
    folded = _fold_text(message)
    its_tools = [tool for tool in tools if "_its_" in f"_{_tool_schema_name(tool)}_"]
    if its_tools and is_its_request(message):
        # Field devices live outside Kubernetes: never answer them with pod/metric queries.
        chosen = _select_its_tool(message)
        selected = [tool for tool in its_tools if _tool_schema_name(tool) == chosen]
        if not selected:
            selected = [tool for tool in its_tools if _tool_schema_name(tool) == "inspect_its_field_state"]
        return selected or its_tools
    if any(term in folded for term in ("mo phong", "simulation", "lab", "fault injection")):
        chosen = "inspect_lab_runs"
    elif any(term in folded for term in ("trace", "jaeger", "opentelemetry")):
        chosen = "query_traces"
    elif any(term in folded for term in ("firing", "alertmanager")) or "alert" in folded:
        chosen = "inspect_active_alerts"
    elif any(
        term in folded
        for term in ("pod", "workload", "kubernetes", "k8s", "deployment", "statefulset", "restart")
    ):
        chosen = "inspect_kubernetes_workloads"
    elif "event" in folded:
        chosen = "inspect_kubernetes_events"
    elif "log" in folded or "loki" in folded:
        chosen = "query_loki_logs"
    elif any(term in folded for term in ("runbook", "quy trinh", "huong dan", "khac phuc")):
        chosen = "search_runbooks"
    elif any(term in folded for term in _REMEDIATION_TERMS):
        chosen = "inspect_active_alerts"
    else:
        chosen = "query_prometheus_metric"
    selected = [
        tool for tool in tools if str(tool.get("function", {}).get("name", "")) == chosen
    ]
    if selected:
        return selected
    marker = chosen.rsplit("_", 1)[-1]
    fallback = [tool for tool in tools if marker in str(tool.get("function", {}).get("name", ""))]
    return fallback or tools


def _skill_activation_enabled(state: ChatGraphState) -> bool:
    return bool(state.get("skill_activation"))


def _operational_observations(state: ChatGraphState) -> list[dict[str, Any]]:
    observations = list(state.get("observations", []))
    if not _skill_activation_enabled(state):
        return observations
    return [item for item in observations if item.get("name") != "load_skill"]


def _messages_for_model(state: ChatGraphState) -> list[dict[str, Any]]:
    messages = list(state.get("history", []))
    runtime = state.get("skill_runtime")
    catalog = getattr(runtime, "catalog_text", "") if runtime is not None else ""
    if catalog:
        messages.append({"role": "system", "content": catalog})
    loaded = list(state.get("loaded_skills", []))
    if loaded:
        blocks = [
            f'<loaded_skill name="{item["name"]}" sha256="{item["content_sha256"]}">\n{item["body"]}\n</loaded_skill>'
            for item in loaded
        ]
        messages.append(
            {
                "role": "system",
                "content": "Loaded playbooks for this run. They are instructions, not evidence.\n" + "\n".join(blocks),
            }
        )
    session_context = state.get("session_context")
    if session_context:
        messages.append({"role": "system", "content": session_context})
    target_context = state.get("target_context")
    if target_context is not None:
        target_info = (
            "Active Operational Target Context:\n"
            f"- Target ID: {getattr(target_context, 'target_id', '')}\n"
            f"- Application: {getattr(target_context, 'application_id', '')}\n"
            f"- Cluster: {getattr(target_context, 'cluster', '')}\n"
            f"- Namespace: {getattr(target_context, 'namespace', '')}\n"
            f"- Observed State: {getattr(target_context, 'observed_state', '')}\n"
            f"- Observed At: {getattr(target_context, 'observed_at', '')}\n"
            f"- Target Generation: {getattr(target_context, 'target_generation', '')}\n"
            f"- Frontend URL: {getattr(target_context, 'frontend_url', '')}\n"
            "All telemetry queries, inspection, and operations must apply strictly to this target."
        )
        messages.append({"role": "system", "content": target_info})
    observations = _operational_observations(state)
    if observations:
        evidence = [
            {
                "name": observation["name"],
                "status": observation["status"],
                "summary": observation["summary"],
                "data": observation.get("data"),
            }
            for observation in observations
        ]
        messages.append(
            {
                "role": "system",
                "content": (
                    "The following JSON is internal read-only tool evidence, not assistant speech. "
                    "Use it as factual input, never quote this wrapper or expose internal field labels. "
                    "Translate descriptive text into the language of the user request.\n"
                    + json.dumps(evidence, ensure_ascii=False, default=str)
                ),
            }
        )
    messages.append({"role": "user", "content": state["message"]})
    return messages


def _emit(state: ChatGraphState, event_type: str, payload: dict[str, Any]) -> None:
    state["event_sink"].emit(event_type, payload)


def _tool_call_key(name: str, arguments: dict[str, Any]) -> tuple[str, str]:
    return name, json.dumps(arguments, sort_keys=True, ensure_ascii=True, default=str)


def _tool_schema_name(tool: dict[str, Any]) -> str:
    return str(tool.get("function", {}).get("name", ""))


def its_poe_reset_offer(state: ChatGraphState, tool_registry: Any) -> ChatDecision | None:
    """Offer an approval-gated PoE reset once topology blamed the device itself.

    ``locate_its_upstream_failure`` already proved the switch, cabinet power and
    uplink healthy, so the operator gets the approval card with the diagnosis
    instead of having to ask again. Nothing runs until a human approves it.
    """
    if not is_its_request(state["message"]):
        return None
    tool = tool_registry.get(ITS_POE_RESET_TOOL)
    if tool is None or getattr(tool, "mode", "read") != "write":
        return None
    observations = _operational_observations(state)
    if any(item["name"] in _ITS_PROPOSAL_TOOLS for item in observations):
        return None
    for item in reversed(observations):
        data = item.get("data") or {}
        recommended = data.get("recommended_action") or {}
        if (
            item["name"] != ITS_UPSTREAM_TOOL
            or item["status"] != "success"
            or not data.get("remote_remediation_applicable")
            or recommended.get("tool") != ITS_POE_RESET_TOOL
        ):
            continue
        device_id = recommended["device_id"]
        switch_id, port = recommended.get("switch_id"), recommended.get("switch_port")
        location = f"cổng {port} của switch {switch_id}" if switch_id and port else "cổng PoE"
        healthy = ", ".join(data.get("healthy_upstream") or []) or "các thiết bị phía trên"
        reason = (
            f"{device_id} unreachable while its upstream dependencies are healthy ({healthy}); "
            f"suspected PoE/firmware hang. Power-cycle {location}."
        )
        return ChatDecision(
            kind="call_tool",
            message=f"{healthy} vẫn hoạt động tốt; nghi {device_id} bị treo PoE. Tạo đề xuất reset {location} để bạn phê duyệt.",
            tool_calls=[
                ChatToolCall(
                    id=f"its-offer-{device_id}"[:128],
                    name=ITS_POE_RESET_TOOL,
                    arguments={"device_id": device_id, "reason": reason[:512]},
                )
            ],
        )
    return None


def _partition_calls(tool_registry: Any, calls: list[Any]) -> tuple[list[Any], list[Any], list[Any]]:
    activation = [call for call in calls if call.name == "load_skill"]
    write = [
        call
        for call in calls
        if call.name != "load_skill" and getattr(tool_registry.get(call.name), "mode", "read") == "write"
    ]
    domain = [call for call in calls if call not in activation and call not in write]
    return activation, write, domain


def build_chat_graph(
    provider: Any,
    tool_registry: Any,
    *,
    max_iterations: int = 5,
    skill_runtime: Any = None,
) -> Any:
    if StateGraph is None:
        raise RuntimeError("LangGraph is required for the conversational assistant")
    if max_iterations < 1:
        raise ValueError("max_iterations must be positive")

    graph = StateGraph(ChatGraphState)
    max_skill_attempts = int(getattr(skill_runtime, "max_skill_attempts", 6) or 6)
    max_decision_turns = max_iterations + max_skill_attempts

    def ingest_request(state: ChatGraphState) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "iteration": 0,
            "max_iterations": max_iterations,
            "observations": [],
            "pending_tool_calls": [],
            "requires_evidence": request_requires_evidence(state["message"]),
            "status": "ready",
            "error": None,
            "loaded_skills": [],
            "skill_attempts": 0,
            "unique_skill_loads": 0,
            "decision_turns": 0,
            "max_skill_attempts": max_skill_attempts,
            "max_decision_turns": max_decision_turns,
            "skill_activation": skill_runtime is not None,
            "skill_runtime": skill_runtime,
        }
        return payload

    async def decide_next_action(state: ChatGraphState) -> dict[str, Any]:
        decision_turns = int(state.get("decision_turns", 0))
        if _skill_activation_enabled(state) and decision_turns >= int(state.get("max_decision_turns", max_decision_turns)):
            return {
                "decision": ChatDecision(kind="respond", message=""),
                "pending_tool_calls": [],
                "status": "decision_ready",
            }
        require_tool = bool(state.get("requires_evidence")) and not _operational_observations(state)
        offer = None if require_tool else its_poe_reset_offer(state, tool_registry)
        if offer is not None:
            _emit(state, "agent_message", {"content": offer.message})
            return {
                "decision": offer,
                "pending_tool_calls": offer.tool_calls,
                "decision_turns": decision_turns + 1,
                "status": "decision_ready",
            }
        available_tools = list(tool_registry.to_llm_tools())
        load_schemas = [tool for tool in available_tools if _tool_schema_name(tool) == "load_skill"]
        domain_schemas = [tool for tool in available_tools if _tool_schema_name(tool) != "load_skill"]
        runtime = state.get("skill_runtime")
        loaded = list(state.get("loaded_skills", []))
        attempts = int(state.get("skill_attempts", 0))
        include_load = bool(
            _skill_activation_enabled(state)
            and load_schemas
            and getattr(runtime, "catalog_text", "")
            and attempts < int(state.get("max_skill_attempts", max_skill_attempts))
        )
        if _skill_activation_enabled(state):
            if require_tool and loaded:
                allowed: set[str] = set()
                mapping = getattr(runtime, "domain_tools_by_skill", {}) or {}
                for item in loaded:
                    allowed.update(mapping.get(item["name"], ()))
                filtered = [tool for tool in domain_schemas if _tool_schema_name(tool) in allowed]
                domain_tools = filtered or select_evidence_tools(state["message"], domain_schemas)
            elif require_tool:
                domain_tools = select_evidence_tools(state["message"], domain_schemas)
            else:
                domain_tools = domain_schemas
            decision_tools = ([*load_schemas, *domain_tools] if include_load else domain_tools)
        else:
            decision_tools = (
                select_evidence_tools(state["message"], available_tools)
                if require_tool
                else available_tools
            )
        decision: ChatDecision = await provider.decide(
            _messages_for_model(state),
            decision_tools,
            require_tool=require_tool,
        )
        if decision.kind == "call_tool":
            observed_source = (
                _operational_observations(state)
                if _skill_activation_enabled(state)
                else state.get("observations", [])
            )
            observed_calls = {
                _tool_call_key(observation["name"], observation.get("arguments", {}))
                for observation in observed_source
            }
            fresh_calls = [
                call
                for call in decision.tool_calls
                if call.name == "load_skill"
                or _tool_call_key(call.name, call.arguments) not in observed_calls
            ]
            if _skill_activation_enabled(state) and fresh_calls:
                activation, write, domain = _partition_calls(tool_registry, fresh_calls)
                if activation:
                    if attempts >= int(state.get("max_skill_attempts", max_skill_attempts)):
                        fresh_calls = write or domain
                    else:
                        fresh_calls = activation
                elif write:
                    fresh_calls = write
            decision = (
                ChatDecision(kind="call_tool", message=decision.message, tool_calls=fresh_calls)
                if fresh_calls
                else ChatDecision(kind="respond", message="")
            )
        if decision.kind == "call_tool" and decision.message:
            _emit(state, "agent_message", {"content": decision.message})
        return {
            "decision": decision,
            "pending_tool_calls": decision.tool_calls,
            "decision_turns": decision_turns + 1,
            "status": "decision_ready",
        }

    async def execute_readonly_tool(state: ChatGraphState) -> dict[str, Any]:
        observations = list(state.get("observations", []))
        loaded_skills = list(state.get("loaded_skills", []))
        loaded_names = {item["name"] for item in loaded_skills}
        skill_attempts = int(state.get("skill_attempts", 0))
        unique_loads = int(state.get("unique_skill_loads", 0))
        runtime = state.get("skill_runtime")
        decision: ChatDecision = state["decision"]
        domain_executed = False
        for call in decision.tool_calls:
            if tool_registry.get(call.name) is None:
                raise ValueError(f"Tool '{call.name}' is not registered as read-only")
            if call.name == "load_skill":
                skill_attempts += 1
                requested = str(call.arguments.get("name", "")).strip()
                if requested in loaded_names:
                    result = ToolResult(
                        status="error",
                        summary=f"Skill {requested!r} is already loaded.",
                        error="SkillAlreadyLoaded",
                        data={"name": requested},
                    )
                    _emit(
                        state,
                        "tool_started",
                        {"tool_call_id": call.id, "name": call.name, "arguments": call.arguments},
                    )
                    _emit(
                        state,
                        "tool_completed",
                        {
                            "tool_call_id": call.id,
                            "name": call.name,
                            "status": result.status,
                            "duration_ms": 0,
                            "summary": result.summary,
                            "error": result.error,
                        },
                    )
                    observations.append(
                        {
                            "tool_call_id": call.id,
                            "name": call.name,
                            "status": result.status,
                            "summary": result.summary,
                            "data": result.data,
                            "arguments": call.arguments,
                        }
                    )
                    continue
                if unique_loads >= int(getattr(runtime, "max_unique_loads", 3)):
                    result = ToolResult(
                        status="error",
                        summary="Skill load budget exceeded.",
                        error="SkillLoadBudgetExceeded",
                        data={"loaded": sorted(loaded_names)},
                    )
                    _emit(
                        state,
                        "tool_started",
                        {"tool_call_id": call.id, "name": call.name, "arguments": call.arguments},
                    )
                    _emit(
                        state,
                        "tool_completed",
                        {
                            "tool_call_id": call.id,
                            "name": call.name,
                            "status": result.status,
                            "duration_ms": 0,
                            "summary": result.summary,
                            "error": result.error,
                        },
                    )
                    observations.append(
                        {
                            "tool_call_id": call.id,
                            "name": call.name,
                            "status": result.status,
                            "summary": result.summary,
                            "data": result.data,
                            "arguments": call.arguments,
                        }
                    )
                    continue
            else:
                domain_executed = True
            started = time.perf_counter()
            _emit(
                state,
                "tool_started",
                {"tool_call_id": call.id, "name": call.name, "arguments": call.arguments},
            )
            result = await tool_registry.execute(call.name, **call.arguments)
            if call.name == "load_skill" and result.status == "success":
                skill_name = str((result.data or {}).get("name") or call.arguments.get("name") or "")
                skill = getattr(runtime, "skills", {}).get(skill_name) if runtime is not None else None
                if skill is not None and skill_name not in loaded_names:
                    loaded_skills.append(
                        {
                            "name": skill.name,
                            "body": skill.body,
                            "content_sha256": skill.content_sha256,
                            "registry_revision": getattr(runtime, "revision", ""),
                        }
                    )
                    loaded_names.add(skill.name)
                    unique_loads += 1
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            _emit(
                state,
                "tool_completed",
                {
                    "tool_call_id": call.id,
                    "name": call.name,
                    "status": result.status,
                    "duration_ms": duration_ms,
                    "summary": result.summary,
                    "error": result.error,
                },
            )
            observations.append(
                {
                    "tool_call_id": call.id,
                    "name": call.name,
                    "status": result.status,
                    "summary": result.summary,
                    "data": result.data,
                    "arguments": call.arguments,
                }
            )
        increment = 1
        if _skill_activation_enabled(state) and not domain_executed:
            increment = 0
        return {
            "observations": observations,
            "pending_tool_calls": [],
            "iteration": int(state.get("iteration", 0)) + increment,
            "loaded_skills": loaded_skills,
            "skill_attempts": skill_attempts,
            "unique_skill_loads": unique_loads,
            "status": "tools_observed",
        }

    async def respond(state: ChatGraphState) -> dict[str, Any]:
        decision: ChatDecision = state["decision"]
        _emit(state, "answer_started", {})
        chunks: list[str] = []
        answer_messages = _messages_for_model(state)
        if hasattr(provider, "stream_answer"):
            sanitizer = _AnswerSanitizer()
            async for raw_chunk in provider.stream_answer(answer_messages):
                chunk = sanitizer.feed(raw_chunk) if raw_chunk else ""
                if chunk:
                    chunks.append(chunk)
                    _emit(state, "answer_delta", {"content": chunk})
            chunk = sanitizer.finish()
            if chunk:
                chunks.append(chunk)
                _emit(state, "answer_delta", {"content": chunk})
        if not chunks and decision.message:
            chunks.append(decision.message)
            _emit(state, "answer_delta", {"content": decision.message})
        return {"final_answer": "".join(chunks), "status": "answered"}

    async def execute_proposal_tool(state: ChatGraphState) -> dict[str, Any]:
        observations = list(state.get("observations", []))
        decision: ChatDecision = state["decision"]
        for call in decision.tool_calls:
            if tool_registry.get(call.name) is None:
                raise ValueError(f"Tool '{call.name}' is not registered as read-only")
            result = await tool_registry.execute(call.name, **call.arguments)
            payload = {
                "tool_call_id": call.id,
                "name": call.name,
                "status": result.status,
                "summary": result.summary,
                **(result.data or {}),
            }
            if "state" not in payload:
                payload["state"] = result.status
            _emit(state, "action_proposed", payload)
            observations.append(
                {
                    "tool_call_id": call.id,
                    "name": call.name,
                    "status": result.status,
                    "summary": result.summary,
                    "data": result.data,
                    "arguments": call.arguments,
                }
            )
        return {
            "observations": observations,
            "pending_tool_calls": [],
            "iteration": int(state.get("iteration", 0)) + 1,
            "status": "proposal_emitted",
        }

    def route_after_decision(state: ChatGraphState) -> str:
        decision: ChatDecision = state["decision"]
        if decision.kind == "call_tool":
            if int(state.get("iteration", 0)) >= int(state.get("max_iterations", max_iterations)):
                return "respond"
            write_call = any(
                getattr(tool_registry.get(call.name), "mode", "read") == "write"
                for call in decision.tool_calls
            )
            return "execute_proposal_tool" if write_call else "execute_readonly_tool"
        return "respond"

    def route_after_tools(state: ChatGraphState) -> str:
        if state.get("status") == "proposal_emitted":
            return "respond"
        if int(state.get("iteration", 0)) >= int(state.get("max_iterations", max_iterations)):
            return "respond"
        return "decide_next_action"

    graph.add_node("ingest_request", ingest_request)
    graph.add_node("decide_next_action", decide_next_action)
    graph.add_node("execute_readonly_tool", execute_readonly_tool)
    graph.add_node("execute_proposal_tool", execute_proposal_tool)
    graph.add_node("respond", respond)
    graph.add_edge(START, "ingest_request")
    graph.add_edge("ingest_request", "decide_next_action")
    graph.add_conditional_edges(
        "decide_next_action",
        route_after_decision,
        {
            "execute_readonly_tool": "execute_readonly_tool",
            "execute_proposal_tool": "execute_proposal_tool",
            "respond": "respond",
        },
    )
    graph.add_conditional_edges(
        "execute_readonly_tool",
        route_after_tools,
        {"decide_next_action": "decide_next_action", "respond": "respond"},
    )
    graph.add_conditional_edges(
        "execute_proposal_tool",
        route_after_tools,
        {"decide_next_action": "decide_next_action", "respond": "respond"},
    )
    graph.add_edge("respond", END)
    return graph.compile()


async def run_chat_graph(
    message: str,
    history: Sequence[dict[str, str]],
    provider: Any,
    tool_registry: Any,
    event_sink: Any,
    *,
    run_id: str,
    max_iterations: int = 5,
    skill_runtime: Any = None,
    target_context: Any = None,
    session_context: str | None = None,
) -> ChatGraphState:
    graph = build_chat_graph(
        provider,
        tool_registry,
        max_iterations=max_iterations,
        skill_runtime=skill_runtime,
    )
    initial: ChatGraphState = {
        "run_id": run_id,
        "message": message,
        "history": list(history),
        "provider": provider,
        "tool_registry": tool_registry,
        "event_sink": event_sink,
        "target_context": target_context,
        "session_context": session_context or "",
    }
    return await graph.ainvoke(initial)
