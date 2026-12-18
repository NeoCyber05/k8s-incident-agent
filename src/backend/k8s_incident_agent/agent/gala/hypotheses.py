"""GALA+ hypothesis tree: one node per localized candidate or investigated service.

Top-k fusion candidates are the tree roots. Services the agentic investigators
reached by following ``next_neighbor_ids`` hang under the finding that pointed
at them, which mirrors how the investigation actually walked the dependency graph.
"""

from __future__ import annotations

from typing import Sequence

from k8s_incident_agent.rca.hypotheses import classify, clip_title
from k8s_incident_agent.rca.schemas import Hypothesis, RcaAnalysisResult, RootCause

from .models import FusionCandidate, InvestigationFinding, InvestigationMemory


def _node_id(service: str) -> str:
    return f"hyp-{service}"


def _node(
    service: str,
    *,
    root_cause: RootCause | None,
    finding: InvestigationFinding | None,
    candidate: FusionCandidate | None,
    parent_id: str | None,
) -> Hypothesis:
    supporting = list(
        dict.fromkeys(
            [
                *(root_cause.cited_evidence_ids() if root_cause else []),
                *(finding.supporting_evidence_ids if finding else ()),
            ]
        )
    )
    counter = list(finding.counter_evidence_ids) if finding else []

    if root_cause is not None:
        confidence = root_cause.confidence
        title = root_cause.title
        rationale = root_cause.explanation
    elif finding is not None:
        confidence = finding.confidence
        title = finding.causal_hypothesis or f"Bất thường tại {service}"
        rationale = finding.evidence_summary
    else:
        confidence = candidate.confidence if candidate else 0.0
        title = f"Bất thường tại {service}"
        rationale = (
            f"Ứng viên định vị hạng {candidate.rank} (điểm fusion {candidate.score:.2f}); "
            "chưa được điều tra chi tiết."
            if candidate
            else "Chưa được điều tra chi tiết."
        )

    if root_cause is not None:
        status = classify(confidence, supporting=len(supporting), counter=len(counter), is_root_cause=True)
    elif finding is not None:
        status = classify(confidence, supporting=len(supporting), counter=len(counter))
    else:
        status = "INCONCLUSIVE"

    return Hypothesis(
        id=_node_id(service),
        parent_id=parent_id,
        title=clip_title(title),
        service=service,
        status=status,
        confidence=max(0.0, min(1.0, confidence)),
        rationale=rationale,
        supporting_evidence_ids=supporting,
        counter_evidence_ids=counter,
        missing_information=list(finding.missing_information) if finding else [],
        root_cause_rank=root_cause.rank if root_cause else None,
    )


def build_investigation_hypotheses(
    *,
    top_candidates: Sequence[FusionCandidate],
    analysis_result: RcaAnalysisResult,
    memory: InvestigationMemory | None = None,
) -> list[Hypothesis]:
    root_by_service: dict[str, RootCause] = {}
    for cause in sorted(analysis_result.root_causes, key=lambda item: item.rank):
        if cause.service:
            root_by_service.setdefault(cause.service, cause)

    findings: dict[str, InvestigationFinding] = {}
    for finding in (memory.findings if memory else ()):
        findings.setdefault(finding.service.service_name, finding)

    candidates = {c.service.service_name: c for c in sorted(top_candidates, key=lambda c: c.rank)}

    order: list[str] = list(candidates)
    order.extend(service for service in findings if service not in candidates)
    order.extend(service for service in root_by_service if service not in order)

    parents: dict[str, str] = {}
    ordered_findings = sorted(findings.values(), key=lambda item: item.rank)
    for service in order:
        if service in candidates:
            continue
        own_rank = findings[service].rank if service in findings else None
        for finding in ordered_findings:
            source = finding.service.service_name
            if source == service or service not in finding.next_neighbor_ids:
                continue
            if own_rank is not None and finding.rank >= own_rank:
                continue
            parents[service] = _node_id(source)
            break

    return [
        _node(
            service,
            root_cause=root_by_service.get(service),
            finding=findings.get(service),
            candidate=candidates.get(service),
            parent_id=parents.get(service),
        )
        for service in order
    ]
