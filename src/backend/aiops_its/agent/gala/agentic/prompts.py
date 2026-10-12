"""Prompt for one ReAct decision of a GALA+ investigator agent."""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from ..models import DiagnosticBundle, ServiceKey

_SAMPLE_SIZE = 15

SYSTEM_PROMPT = (
    "You are a GALA+ Root Cause Investigator agent. You own one branch of a dependency-graph "
    "investigation and examine one focus service at a time.\n"
    "Each turn, return exactly one JSON object matching one of:\n"
    '  {"kind": "call_tool", "rationale": "...", "tool_call": {"name": "<tool>", "args": {...}}}\n'
    '  {"kind": "conclude", "rationale": "...", "conclusion": {"service": "<focus>", "confidence": 0.0, '
    '"evidence_summary": "...", "causal_hypothesis": "...", "supporting_evidence_ids": [], '
    '"counter_evidence_ids": [], "missing_information": [], "next_neighbor_ids": []}}\n'
    "Rules:\n"
    "- Call a tool only when the evidence so far cannot support or refute the focus service as root cause.\n"
    "- Tool args that name a service must use the focus service or one of the allowed neighbors.\n"
    "- Cite only IDs listed in citable_evidence_ids. Never invent evidence IDs.\n"
    "- confidence is your probability that the focus service itself is the root cause.\n"
    "- next_neighbor_ids lists allowed neighbors worth investigating next, most promising first. "
    "Callees can propagate dependency faults upward; callers can push load or bad requests downward.\n"
    "- Read shared_memory: skip services other agents cover, and weigh their findings and counter-evidence.\n"
    "- Keep rationale to one or two sentences. Do not reveal hidden chain of thought."
)


def build_decision_prompt(
    *,
    focus: ServiceKey,
    bundle: DiagnosticBundle,
    neighbors: Sequence[Mapping[str, str]],
    observations: Sequence[Mapping[str, Any]],
    memory_summary: Mapping[str, Any],
    tools: Sequence[Mapping[str, Any]],
    citable_evidence_ids: Sequence[str],
    step: int,
    max_steps: int,
) -> list[dict[str, str]]:
    payload = {
        "step": step,
        "max_steps": max_steps,
        "focus_service": focus.service_name,
        "allowed_neighbors": [dict(n) for n in neighbors],
        "citable_evidence_ids": list(citable_evidence_ids),
        "diagnostic_bundle": {
            "window": dict(bundle.window),
            "missing_information": list(bundle.missing_information),
            "omitted_counts": dict(bundle.omitted_counts),
            "metrics": [
                {"metric": m.metric_name, "evidence_id": m.evidence_id, "points": len(m.points)}
                for m in bundle.metrics[:_SAMPLE_SIZE]
            ],
            "logs_sample": [
                {"severity": log.severity, "message": log.message, "evidence_id": log.evidence_id}
                for log in bundle.logs[:_SAMPLE_SIZE]
            ],
            "trace_spans_sample": [
                {
                    "operation": span.operation,
                    "duration_ms": span.duration_ms,
                    "error": span.error,
                    "evidence_id": span.evidence_id,
                }
                for span in bundle.trace_spans[:_SAMPLE_SIZE]
            ],
        },
        "observations": [dict(o) for o in observations],
        "shared_memory": dict(memory_summary),
        "available_tools": [dict(t) for t in tools],
    }
    content = (
        f"Service under investigation: {focus.service_name}\n\n"
        f"{json.dumps(payload, default=str)}\n"
    )
    if step >= max_steps:
        content += '\nThis is your final step for this service. You MUST return kind="conclude".\n'
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]
