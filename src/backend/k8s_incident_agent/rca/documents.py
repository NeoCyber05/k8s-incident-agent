"""BSON / MongoDB Document mappers for RCA runs, evidence, reports, and traces."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
import uuid

from k8s_incident_agent.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.trace import trace_event_from_dict, trace_event_to_dict


def ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def rca_run_to_document(entity: RcaRun) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "_id": entity.id,
        "alert_id": entity.alert_id,
        "analysis_version": entity.analysis_version,
        "state": entity.state.value if isinstance(entity.state, RcaState) else entity.state,
        "provider": entity.provider,
        "model": entity.model,
        "llm_execution": entity.llm_execution,
        "started_at": ensure_utc(entity.started_at),
        "claimed_at": ensure_utc(entity.claimed_at),
        "completed_at": ensure_utc(entity.completed_at),
        "error_code": entity.error_code,
        "available_at": ensure_utc(entity.available_at),
        "lease_expires_at": ensure_utc(entity.lease_expires_at),
        "claim_token": entity.claim_token,
        "claimed_by": entity.claimed_by,
        "attempt": entity.attempt,
        "last_error": entity.last_error,
        "updated_at": ensure_utc(entity.updated_at) or datetime.now(timezone.utc),
    }
    if entity.report:
        doc["report"] = report_to_document(entity.report)
    else:
        doc["report"] = None
    return doc


def document_to_rca_run(
    doc: dict[str, Any],
    evidences: list[EvidenceReference] | None = None,
    report: RcaReport | None = None,
) -> RcaRun:
    report_obj = report
    if report_obj is None and doc.get("report"):
        report_obj = document_to_report(doc["report"])

    return RcaRun(
        id=doc["_id"],
        alert_id=doc["alert_id"],
        analysis_version=int(doc.get("analysis_version", 1)),
        state=RcaState(doc["state"]),
        provider=doc.get("provider"),
        model=doc.get("model"),
        started_at=ensure_utc(doc.get("started_at")),
        completed_at=ensure_utc(doc.get("completed_at")),
        error_code=doc.get("error_code"),
        evidences=evidences or [],
        report=report_obj,
        claimed_at=ensure_utc(doc.get("claimed_at")),
        available_at=ensure_utc(doc.get("available_at")),
        lease_expires_at=ensure_utc(doc.get("lease_expires_at")),
        claim_token=doc.get("claim_token"),
        claimed_by=doc.get("claimed_by"),
        attempt=int(doc.get("attempt", 0)),
        last_error=doc.get("last_error"),
        updated_at=ensure_utc(doc.get("updated_at")),
        llm_execution=doc.get("llm_execution"),
    )


def evidence_to_document(ev: EvidenceReference) -> dict[str, Any]:
    return {
        "_id": ev.id,
        "run_id": ev.run_id,
        "type": ev.type,
        "query_template_id": ev.query_template_id,
        "parameters": ev.parameters,
        "time_range": ev.time_range,
        "checksum": ev.checksum,
        "redacted_excerpt": ev.redacted_excerpt,
        "parsed": ev.parsed,
        "metadata": ev.metadata,
        "freshness": ensure_utc(ev.freshness) or datetime.now(timezone.utc),
    }


def document_to_evidence(doc: dict[str, Any]) -> EvidenceReference:
    return EvidenceReference(
        id=doc["_id"],
        run_id=doc["run_id"],
        type=doc["type"],
        query_template_id=doc["query_template_id"],
        parameters=doc.get("parameters", {}),
        time_range=doc.get("time_range", {}),
        checksum=doc.get("checksum", ""),
        redacted_excerpt=doc.get("redacted_excerpt", ""),
        freshness=ensure_utc(doc.get("freshness")) or datetime.now(timezone.utc),
        parsed=doc.get("parsed", []),
        metadata=doc.get("metadata", {}),
    )


def report_to_document(report: RcaReport) -> dict[str, Any]:
    trace_events_serialized = []
    for ev in getattr(report, "trace_events", []):
        if hasattr(ev, "sequence"):
            trace_events_serialized.append(trace_event_to_dict(ev))
        elif isinstance(ev, dict):
            trace_events_serialized.append(ev)

    return {
        "_id": report.id,
        "run_id": report.run_id,
        "summary": report.summary,
        "root_causes": report.root_causes,
        "suggested_actions": report.suggested_actions,
        "missing_data": report.missing_data,
        "overall_confidence": report.overall_confidence,
        "schema_version": getattr(report, "schema_version", "1.0"),
        "created_at": ensure_utc(report.created_at) or datetime.now(timezone.utc),
        "agent_thoughts": getattr(report, "agent_thoughts", []),
        "tool_calls": getattr(report, "tool_calls", []),
        "trace_events": trace_events_serialized,
        "hypotheses": getattr(report, "hypotheses", []),
    }


def document_to_report(doc: dict[str, Any]) -> RcaReport:
    traces = []
    for t in doc.get("trace_events", []):
        try:
            traces.append(trace_event_from_dict(t))
        except Exception:
            pass

    return RcaReport(
        id=doc.get("_id", str(uuid.uuid4())),
        run_id=doc["run_id"],
        summary=doc.get("summary", ""),
        root_causes=doc.get("root_causes", []),
        suggested_actions=doc.get("suggested_actions", []),
        missing_data=doc.get("missing_data", []),
        overall_confidence=float(doc.get("overall_confidence", 0.0)),
        schema_version=doc.get("schema_version", "1.0"),
        created_at=ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
        agent_thoughts=doc.get("agent_thoughts", []),
        tool_calls=doc.get("tool_calls", []),
        trace_events=traces,
        hypotheses=doc.get("hypotheses", []),
    )


def trace_event_to_document(
    run_id: str,
    sequence: int,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    now_utc = ensure_utc(now) or datetime.now(timezone.utc)
    return {
        "_id": str(uuid.uuid4()),
        "run_id": run_id,
        "sequence": sequence,
        "payload": payload,
        "created_at": now_utc,
    }
