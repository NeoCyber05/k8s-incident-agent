from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import math
import re
from typing import Any, Callable, Mapping, Optional
import uuid


MAX_TRACE_ARG_DEPTH = 4
MAX_TRACE_ARG_STRING_BYTES = 4096
MAX_TRACE_ARG_ITEMS = 100

_SENSITIVE_TRACE_KEY_RE = re.compile(
    r"(?i)(password|secret|token|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"private[_-]?key|authorization|apikey|api[_-]?key)"
)


class TraceEventKind(str, Enum):
    PHASE = "phase"
    RATIONALE = "rationale"
    TOOL_ACTION = "tool_action"
    OBSERVATION = "observation"
    EVIDENCE = "evidence"
    SUGGESTED_ACTION = "suggested_action"
    APPROVAL = "approval"
    EXECUTION_RESULT = "execution_result"


class TraceEventStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True)
class TraceEventDraft:
    phase: str
    kind: TraceEventKind
    status: TraceEventStatus
    rationale_summary: Optional[str] = None
    tool: Optional[str] = None
    args: dict[str, Any] = field(default_factory=dict)
    observation_summary: Optional[str] = None
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class TraceEvent:
    id: str
    sequence: int
    phase: str
    kind: TraceEventKind
    status: TraceEventStatus
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    rationale_summary: Optional[str] = None
    tool: Optional[str] = None
    redacted_args: dict[str, Any] = field(default_factory=dict)
    observation_summary: Optional[str] = None
    evidence_ids: list[str] = field(default_factory=list)


def _bounded_utf8(value: str, limit: int) -> str:
    suffix = "... [TRUNCATED]"
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value
    suffix_bytes = suffix.encode("utf-8")
    prefix = encoded[: limit - len(suffix_bytes)].decode("utf-8", errors="ignore")
    return prefix + suffix


def _redact_trace_value(value: Any, *, depth: int, key: Optional[str] = None) -> Any:
    # Import lazily so EvidenceCollector can consume TraceEventDraft without a
    # trace <-> evidence module cycle. The actual string policy remains owned
    # by the evidence boundary.
    from k8s_incident_agent.rca.evidence import redact_sensitive_text

    if key and _SENSITIVE_TRACE_KEY_RE.search(key):
        return "[REDACTED]"
    if depth >= MAX_TRACE_ARG_DEPTH and isinstance(value, (Mapping, list, tuple)):
        return "[TRUNCATED]"
    if isinstance(value, str):
        return _bounded_utf8(redact_sensitive_text(value), MAX_TRACE_ARG_STRING_BYTES)
    if isinstance(value, Mapping):
        return {
            _bounded_utf8(str(child_key), 128): _redact_trace_value(
                child_value,
                depth=depth + 1,
                key=str(child_key),
            )
            for child_key, child_value in list(value.items())[:MAX_TRACE_ARG_ITEMS]
        }
    if isinstance(value, (list, tuple)):
        return [
            _redact_trace_value(child_value, depth=depth + 1)
            for child_value in value[:MAX_TRACE_ARG_ITEMS]
        ]
    if isinstance(value, float) and not math.isfinite(value):
        return "[NON_FINITE]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _bounded_utf8(redact_sensitive_text(str(value)), MAX_TRACE_ARG_STRING_BYTES)


def redact_trace_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """Return a bounded, JSON-safe copy of tool arguments for UI exposure."""
    redacted = _redact_trace_value(args, depth=0)
    return redacted if isinstance(redacted, dict) else {}


class TraceRecorder:
    def __init__(
        self,
        events: Optional[list[TraceEvent]] = None,
        on_record: Optional[Callable[[TraceEvent], None]] = None,
    ):
        self.events = events if events is not None else []
        self._on_record = on_record
        sequences = [event.sequence for event in self.events]
        if any(
            isinstance(sequence, bool)
            or not isinstance(sequence, int)
            or sequence <= 0
            for sequence in sequences
        ) or any(
            current <= previous
            for previous, current in zip(sequences, sequences[1:])
        ):
            raise ValueError(
                "Seeded trace event sequences must be strictly increasing positive integers"
            )

    def record(self, draft: TraceEventDraft) -> TraceEvent:
        next_sequence = max((event.sequence for event in self.events), default=0) + 1
        event = TraceEvent(
            id=str(uuid.uuid4()),
            sequence=next_sequence,
            phase=draft.phase,
            kind=draft.kind,
            status=draft.status,
            rationale_summary=draft.rationale_summary,
            tool=draft.tool,
            redacted_args=redact_trace_args(draft.args),
            observation_summary=draft.observation_summary,
            evidence_ids=list(draft.evidence_ids),
        )
        self.events.append(event)
        if self._on_record is not None:
            self._on_record(event)
        return event


def trace_event_to_dict(event: TraceEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "sequence": event.sequence,
        "phase": event.phase,
        "kind": event.kind.value,
        "status": event.status.value,
        "started_at": event.started_at.isoformat() if event.started_at else None,
        "completed_at": event.completed_at.isoformat() if event.completed_at else None,
        "rationale_summary": event.rationale_summary,
        "tool": event.tool,
        "redacted_args": dict(event.redacted_args),
        "observation_summary": event.observation_summary,
        "evidence_ids": list(event.evidence_ids),
    }


def _optional_datetime(value: Any) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def trace_event_from_dict(value: Mapping[str, Any]) -> TraceEvent:
    return TraceEvent(
        id=str(value["id"]),
        sequence=int(value["sequence"]),
        phase=str(value["phase"]),
        kind=TraceEventKind(value["kind"]),
        status=TraceEventStatus(value["status"]),
        started_at=_optional_datetime(value.get("started_at")),
        completed_at=_optional_datetime(value.get("completed_at")),
        rationale_summary=value.get("rationale_summary"),
        tool=value.get("tool"),
        redacted_args=dict(value.get("redacted_args") or {}),
        observation_summary=value.get("observation_summary"),
        evidence_ids=list(value.get("evidence_ids") or []),
    )
