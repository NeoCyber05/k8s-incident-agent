"""Custom LangGraph orchestration for read-only operator chat."""

from __future__ import annotations

import json
import time
import unicodedata
from typing import Any, Sequence

try:
    from langgraph.graph import END, START, StateGraph
except ImportError:  # pragma: no cover
    END = START = StateGraph = None  # type: ignore[assignment]

from aiops_its.agent.chat.schemas import ChatDecision
from aiops_its.agent.chat.state import ChatGraphState

_OPERATIONAL_TERMS = (
    "alert",
    "baseline",
    "cpu",
    "error",
    "he thong",
    "health",
    "incident",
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
    "service",
    "simulation",
    "status",
    "su co",
    "system",
    "telemetry",
    "traffic",
)


def _fold_text(value: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(character)
    )


def request_requires_evidence(message: str) -> bool:
    """Return whether the request asks for a claim about live operations."""
    folded = _fold_text(message)
    return any(term in folded for term in _OPERATIONAL_TERMS)


def select_evidence_tools(message: str, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Narrow the first grounded check to the most relevant data source."""
    folded = _fold_text(message)
    if any(term in folded for term in ("mo phong", "simulation", "lab", "fault injection")):
        marker = "lab_runs"
    elif "log" in folded or "loki" in folded:
        marker = "loki"
    elif any(term in folded for term in ("runbook", "quy trinh", "huong dan", "khac phuc")):
        marker = "runbook"
    else:
        marker = "prometheus"
    selected = [tool for tool in tools if marker in str(tool.get("function", {}).get("name", ""))]
    return selected or tools


def _messages_for_model(state: ChatGraphState) -> list[dict[str, Any]]:
    messages = list(state.get("history", []))
    observations = state.get("observations", [])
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


def build_chat_graph(provider: Any, tool_registry: Any, *, max_iterations: int = 5) -> Any:
    if StateGraph is None:
        raise RuntimeError("LangGraph is required for the conversational assistant")
    if max_iterations < 1:
        raise ValueError("max_iterations must be positive")

    graph = StateGraph(ChatGraphState)

    def ingest_request(state: ChatGraphState) -> dict[str, Any]:
        return {
            "iteration": 0,
            "max_iterations": max_iterations,
            "observations": [],
            "pending_tool_calls": [],
            "requires_evidence": request_requires_evidence(state["message"]),
            "status": "ready",
            "error": None,
        }

    async def decide_next_action(state: ChatGraphState) -> dict[str, Any]:
        require_tool = bool(state.get("requires_evidence")) and not state.get("observations")
        available_tools = tool_registry.to_llm_tools()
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
            observed_calls = {
                _tool_call_key(observation["name"], observation.get("arguments", {}))
                for observation in state.get("observations", [])
            }
            fresh_calls = [
                call
                for call in decision.tool_calls
                if _tool_call_key(call.name, call.arguments) not in observed_calls
            ]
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
            "status": "decision_ready",
        }

    async def execute_readonly_tool(state: ChatGraphState) -> dict[str, Any]:
        observations = list(state.get("observations", []))
        decision: ChatDecision = state["decision"]
        for call in decision.tool_calls:
            if tool_registry.get(call.name) is None:
                raise ValueError(f"Tool '{call.name}' is not registered as read-only")
            started = time.perf_counter()
            _emit(
                state,
                "tool_started",
                {"tool_call_id": call.id, "name": call.name, "arguments": call.arguments},
            )
            result = await tool_registry.execute(call.name, **call.arguments)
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
        return {
            "observations": observations,
            "pending_tool_calls": [],
            "iteration": int(state.get("iteration", 0)) + 1,
            "status": "tools_observed",
        }

    async def respond(state: ChatGraphState) -> dict[str, Any]:
        decision: ChatDecision = state["decision"]
        _emit(state, "answer_started", {})
        chunks: list[str] = []
        answer_messages = _messages_for_model(state)
        if hasattr(provider, "stream_answer"):
            async for chunk in provider.stream_answer(answer_messages):
                if chunk:
                    chunks.append(chunk)
                    _emit(state, "answer_delta", {"content": chunk})
        if not chunks and decision.message:
            chunks.append(decision.message)
            _emit(state, "answer_delta", {"content": decision.message})
        return {"final_answer": "".join(chunks), "status": "answered"}

    def route_after_decision(state: ChatGraphState) -> str:
        decision: ChatDecision = state["decision"]
        if decision.kind == "call_tool":
            if int(state.get("iteration", 0)) >= int(state.get("max_iterations", max_iterations)):
                return "respond"
            return "execute_readonly_tool"
        return "respond"

    def route_after_tools(state: ChatGraphState) -> str:
        if int(state.get("iteration", 0)) >= int(state.get("max_iterations", max_iterations)):
            return "respond"
        return "decide_next_action"

    graph.add_node("ingest_request", ingest_request)
    graph.add_node("decide_next_action", decide_next_action)
    graph.add_node("execute_readonly_tool", execute_readonly_tool)
    graph.add_node("respond", respond)
    graph.add_edge(START, "ingest_request")
    graph.add_edge("ingest_request", "decide_next_action")
    graph.add_conditional_edges(
        "decide_next_action",
        route_after_decision,
        {"execute_readonly_tool": "execute_readonly_tool", "respond": "respond"},
    )
    graph.add_conditional_edges(
        "execute_readonly_tool",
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
) -> ChatGraphState:
    graph = build_chat_graph(provider, tool_registry, max_iterations=max_iterations)
    initial: ChatGraphState = {
        "run_id": run_id,
        "message": message,
        "history": list(history),
        "provider": provider,
        "tool_registry": tool_registry,
        "event_sink": event_sink,
    }
    return await graph.ainvoke(initial)
