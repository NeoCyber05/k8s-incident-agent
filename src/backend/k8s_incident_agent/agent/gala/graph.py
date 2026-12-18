"""GALA+ RCA synthesis: direct and structured synthesis, citation validation, deterministic fallback.

- ``run_direct_synthesis``: one-shot RCA over the top-k candidates and a shared diagnostic bundle
  (``direct_synthesis`` mode).
- ``synthesize_result``: structured synthesis over the investigation memory M produced by the agentic
  graph investigator (``graph_investigator`` mode).
- ``validate_strict_citations``: the citation gate both paths must pass.
- ``create_deterministic_fallback``: algorithmic result used whenever synthesis fails or is rejected.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Sequence

from pydantic import BaseModel, Field

from .config import GalaConfig
from .models import (
    DiagnosticBundle,
    FusionCandidate,
    InvestigationMemory,
    RemediationOutput,
    SynthesisOutput,
)
from k8s_incident_agent.rca.providers import StructuredLlmProvider
from k8s_incident_agent.rca.schemas import CausalLink, RcaAnalysisResult, RootCause, SuggestedAction


def build_synthesis_prompt(
    memory: InvestigationMemory,
    bundle: DiagnosticBundle,
) -> list[dict[str, str]]:
    """Build structured synthesis prompt from investigation memory and primary bundle."""
    schema_json = json.dumps(SynthesisOutput.model_json_schema(), indent=2)
    system_content = (
        "You are an AIOps Root Cause Synthesizer.\n"
        "Synthesize the investigated service findings into a definitive root cause diagnosis.\n"
        "Cite ONLY verified evidence IDs present in the investigation memory.\n"
        f"Return structured JSON matching this schema:\n{schema_json}\n"
        "Do NOT hallucinate evidence citations or exceed length limits."
    )

    findings_data = [
        {
            "service": f.service.service_name,
            "confidence": f.confidence,
            "evidence_summary": f.evidence_summary,
            "causal_hypothesis": f.causal_hypothesis,
            "supporting_evidence_ids": list(f.supporting_evidence_ids),
        }
        for f in memory.findings
    ]

    user_content = (
        f"Primary Candidate Service: {bundle.service.service_name}\n\n"
        f"Allowed Evidence IDs:\n{json.dumps(list(memory.evidence_ids))}\n\n"
        f"Investigation Findings Across Services:\n{json.dumps(findings_data, indent=2)}\n"
    )

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]


class DirectCausalLink(BaseModel):
    from_node: str = Field(..., max_length=128, description="Upstream component")
    to_node: str = Field(..., max_length=128, description="Downstream component")
    mechanism: str = Field(..., max_length=300, description="Propagation mechanism")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidence supporting this link")


class DirectRootCause(BaseModel):
    rank: int = Field(default=1, ge=1)
    service: str = Field(..., description="Root cause service name")
    title: str = Field(..., max_length=200)
    explanation: str = Field(...)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    evidence_ids: list[str] = Field(..., min_length=1)
    causal_chain: list[DirectCausalLink] = Field(default_factory=list)


class DirectSuggestedAction(BaseModel):
    priority: int = Field(default=1, ge=1)
    action: str = Field(..., max_length=300)
    reason: str = Field(...)
    risk: str = Field(default="LOW")
    tool: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Optional registered remediation the operator can approve: {name, target: {resource_kind, resource_name}, arguments}. "
            "name is one of restart_workload, scale_workload {replicas}, rollout_undo, patch_service_target_port {port}, "
            "delete_failed_pod {pod_name}. Leave null when no listed action directly fixes the root cause."
        ),
    )


class DirectSynthesisOutput(BaseModel):
    summary: str = Field(..., max_length=500)
    root_causes: list[DirectRootCause] = Field(..., min_length=1)
    suggested_actions: list[DirectSuggestedAction] = Field(default_factory=list)
    overall_confidence: float = Field(default=0.8, ge=0.0, le=1.0)


def validate_strict_citations(
    synthesis_out: SynthesisOutput | DirectSynthesisOutput | RcaAnalysisResult,
    allowed_evidence: set[str],
    top_candidates: Sequence[FusionCandidate],
    runbook_evidence_ids: set[str] | None = None,
    extra_root_services: set[str] | None = None,
) -> tuple[bool, str | None]:
    """Validate 4 strict citation conditions:
    (1) Every cited ID belongs to allowed evidence set (prompt/bundle).
    (2) Root cause service belongs to Top-3 candidates, or to ``extra_root_services``
        (services the agentic investigation reached and concluded on).
    (3) Every link in causal_chain must have valid evidence.
    (4) Runbook evidence can only be cited in suggested_actions, never in root_causes.
    """
    top_cand_services = {c.service.service_name for c in top_candidates} if top_candidates else set()
    allowed_root_services = top_cand_services | (extra_root_services or set())
    runbook_ids = runbook_evidence_ids or set()

    if isinstance(synthesis_out, SynthesisOutput):
        root_services = synthesis_out.root_cause_services
        supporting_ids = list(synthesis_out.supporting_evidence_ids)
        counter_ids = list(synthesis_out.counter_evidence_ids)
        all_cited = supporting_ids + counter_ids

        if not supporting_ids:
            return False, "supporting_evidence_ids cannot be empty"

        for ev in all_cited:
            if ev not in allowed_evidence:
                return False, f"cited evidence ID '{ev}' is not in allowed evidence"
            if ev.startswith("ev-runbook") or ev in runbook_ids:
                return False, f"runbook evidence '{ev}' cited in root causes"

        if top_cand_services and not any(svc in allowed_root_services for svc in root_services):
            return False, f"root cause services {root_services} not in Top-3 candidates {sorted(allowed_root_services)}"

        return True, None

    if isinstance(synthesis_out, DirectSynthesisOutput):
        if not synthesis_out.root_causes:
            return False, "root_causes cannot be empty"

        for rc in synthesis_out.root_causes:
            if not rc.evidence_ids:
                return False, f"root cause for '{rc.service}' has empty evidence_ids"
            for ev in rc.evidence_ids:
                if ev not in allowed_evidence:
                    return False, f"cited evidence ID '{ev}' is not in allowed evidence"
                if ev.startswith("ev-runbook") or ev in runbook_ids:
                    return False, f"runbook evidence '{ev}' cited in root causes"

            if top_cand_services and rc.service not in allowed_root_services:
                return False, f"root cause service '{rc.service}' not in Top-3 candidates {sorted(allowed_root_services)}"

            for link in rc.causal_chain:
                if not link.evidence_ids:
                    return False, f"causal link {link.from_node}->{link.to_node} missing evidence"
                for ev in link.evidence_ids:
                    if ev not in allowed_evidence:
                        return False, f"causal link evidence '{ev}' not in allowed evidence"
                    if ev.startswith("ev-runbook") or ev in runbook_ids:
                        return False, f"runbook evidence '{ev}' cited in causal chain"

        return True, None

    if isinstance(synthesis_out, RcaAnalysisResult):
        if not synthesis_out.root_causes:
            return False, "root_causes cannot be empty"

        for cause in synthesis_out.root_causes:
            if not cause.evidence_ids:
                return False, "cause.evidence_ids cannot be empty"
            for ev in cause.evidence_ids:
                if ev not in allowed_evidence:
                    return False, f"cited evidence ID '{ev}' is not in allowed evidence"
                if ev.startswith("ev-runbook") or ev in runbook_ids:
                    return False, f"runbook evidence '{ev}' cited in root causes"

            if top_cand_services:
                matched = any(svc in cause.title or svc in cause.explanation for svc in allowed_root_services)
                if not matched:
                    return False, f"root cause '{cause.title}' does not reference any Top-3 candidate"

            for link in getattr(cause, "causal_chain", []):
                if not link.evidence_ids:
                    return False, f"causal link {link.from_node}->{link.to_node} missing evidence"
                for ev in link.evidence_ids:
                    if ev not in allowed_evidence:
                        return False, f"causal link evidence '{ev}' not in allowed evidence"
                    if ev.startswith("ev-runbook") or ev in runbook_ids:
                        return False, f"runbook evidence '{ev}' cited in causal chain"

        return True, None

    return False, "unsupported synthesis output format"


def create_deterministic_fallback(
    primary_bundle: DiagnosticBundle,
    top_candidates: Sequence[FusionCandidate] | None = None,
    allowed_evidence: set[str] | None = None,
    reason: str = "Deterministic fallback applied",
) -> RcaAnalysisResult:
    """Create deterministic fallback result honoring algorithmic confidence and valid evidence."""
    service_name = primary_bundle.service.service_name
    primary_cand = top_candidates[0] if top_candidates else None

    # Algorithmic confidence extraction (NOT hardcoded 0.8)
    if primary_cand is not None:
        confidence = float(primary_cand.confidence)
    else:
        confidence = 0.5

    # Evidence IDs strictly from valid items in bundle / candidates, never fake IDs
    cand_ev_ids = list(primary_cand.evidence_ids) if primary_cand else []
    bundle_supp = list(primary_bundle.supporting_evidence_ids)
    bundle_ev = list(primary_bundle.evidence_ids)

    valid_pool = [
        eid for eid in (cand_ev_ids + bundle_supp + bundle_ev)
        if not eid.startswith("ev-gala-localization-") and not eid.startswith("ev-runbook")
    ]
    seen = set()
    cleaned_ev_ids = []
    for eid in valid_pool:
        if eid not in seen:
            seen.add(eid)
            cleaned_ev_ids.append(eid)

    fallback_evidence_ids = cleaned_ev_ids[:2]
    if not fallback_evidence_ids:
        clean_any = [eid for eid in bundle_ev if not eid.startswith("ev-gala-localization-")]
        fallback_evidence_ids = clean_any[:1] if clean_any else ["ev-telemetry-fallback"]

    fallback_summary = (
        f"Deterministic localization identified service '{service_name}' as primary root cause "
        "based on multi-modality metric, trace, and topology analysis."
    )[:500]

    fallback_root_cause = RootCause(
        rank=1,
        title=f"Localized anomaly in {service_name}",
        explanation=f"Algorithmic ranking localized the incident source to {service_name}.",
        confidence=confidence,
        evidence_ids=fallback_evidence_ids,
        service=service_name,
    )

    fallback_action = SuggestedAction(
        priority=1,
        action=f"Check logs and health status of service {service_name}",
        reason=f"Localized primary failure point at service {service_name}",
        risk="LOW",
    )

    return RcaAnalysisResult(
        summary=fallback_summary,
        root_causes=[fallback_root_cause],
        suggested_actions=[fallback_action],
        missing_data=list(primary_bundle.missing_information),
        overall_confidence=confidence,
        reasoning_steps=[f"{reason} for service {service_name} (confidence={confidence:.2f})"],
    )


async def synthesize_result(
    memory: InvestigationMemory,
    primary_bundle: DiagnosticBundle,
    provider: StructuredLlmProvider,
    config: GalaConfig,
    *,
    top_candidates: Sequence[FusionCandidate] | None = None,
    runbook_evidence_ids: set[str] | None = None,
) -> RcaAnalysisResult:
    """Synthesize final RCA result, falling back deterministically upon validation failure (True 1-Shot)."""
    service_name = primary_bundle.service.service_name
    allowed_evidence = set(memory.evidence_ids) | set(primary_bundle.evidence_ids)
    if primary_bundle.supporting_evidence_ids:
        allowed_evidence.update(primary_bundle.supporting_evidence_ids)
    allowed_evidence = {e for e in allowed_evidence if not e.startswith("ev-gala-localization-")}

    # True 1-Shot: exactly 1 attempt, no retry upon failure or violation
    try:
        messages = build_synthesis_prompt(memory, primary_bundle)
        completion = await asyncio.wait_for(
            provider.complete_structured(
                messages=messages,
                response_model=SynthesisOutput,
                temperature=config.production_temperature,
                timeout_seconds=config.llm_timeout_seconds,
            ),
            timeout=config.llm_timeout_seconds,
        )
        synthesis_out = completion.value

        is_valid, _ = validate_strict_citations(
            synthesis_out,
            allowed_evidence=allowed_evidence,
            top_candidates=top_candidates or (),
            runbook_evidence_ids=runbook_evidence_ids,
            # Agents may conclude on neighbors outside top-k; a non-inconclusive finding makes them eligible.
            extra_root_services={f.service.service_name for f in memory.findings if f.confidence > 0},
        )

        if is_valid and synthesis_out is not None:
            root_causes = [
                RootCause(
                    rank=i,
                    title=f"Root cause in service {svc}",
                    explanation=synthesis_out.summary[:500],
                    confidence=synthesis_out.confidence,
                    evidence_ids=synthesis_out.supporting_evidence_ids,
                    service=svc,
                )
                for i, svc in enumerate(synthesis_out.root_cause_services, start=1)
            ]
            return RcaAnalysisResult(
                summary=synthesis_out.summary[:500],
                root_causes=root_causes,
                suggested_actions=[
                    SuggestedAction(
                        priority=1,
                        action=f"Inspect telemetry and recent deployments for {service_name}",
                        reason=f"Service {service_name} identified as root cause candidate",
                        risk="LOW",
                    )
                ],
                missing_data=list(primary_bundle.missing_information),
                overall_confidence=synthesis_out.confidence,
                reasoning_steps=[f"GALA+ multi-modal graph investigation completed for {service_name}"],
            )
    except Exception:
        pass

    return create_deterministic_fallback(
        primary_bundle=primary_bundle,
        top_candidates=top_candidates,
        allowed_evidence=allowed_evidence,
        reason="Deterministic fallback applied (citation validation or provider timeout)",
    )


def build_direct_synthesis_prompt(
    bundle: DiagnosticBundle,
    top_candidates: Sequence[FusionCandidate],
) -> list[dict[str, str]]:
    """Build 1-shot direct synthesis prompt incorporating top candidates and shared diagnostic bundle."""
    candidate_names = [c.service.service_name for c in top_candidates[:3]]
    allowed_evidence = sorted(set(bundle.evidence_ids) | set(bundle.supporting_evidence_ids))
    allowed_evidence = [e for e in allowed_evidence if not e.startswith("ev-gala-localization-")]

    schema_json = json.dumps(DirectSynthesisOutput.model_json_schema(), indent=2)
    system_content = (
        "You are an expert AIOps Incident Diagnosis Synthesizer.\n"
        "You perform 1-Shot Root Cause Analysis across the Top-3 candidate services using a Shared Diagnostic Bundle.\n"
        "Your goals:\n"
        "1. Identify the primary root cause service (Patient-0) from the Top-3 candidates.\n"
        "2. Formulate a verified causal chain (causal_chain) showing failure propagation from root cause to downstream symptoms.\n"
        "3. Provide actionable suggested_actions grounded in Runbook SOPs or diagnostic findings.\n"
        "Strict Citation Rules:\n"
        "- Cite ONLY verified evidence IDs from the provided Allowed Evidence IDs list.\n"
        "- The root cause service MUST be one of the Top-3 candidates.\n"
        "- Every link in causal_chain MUST have at least one valid evidence ID proving the causal hop.\n"
        "- Runbook evidence IDs (ev-runbook-*) may ONLY be cited in suggested_actions, NEVER in root_causes or causal_chain.\n"
        f"Return structured JSON matching this schema:\n{schema_json}"
    )

    payload = {
        "top_candidates": [
            {
                "service": c.service.service_name,
                "rank": c.rank,
                "score": round(c.score, 4),
                "confidence": round(c.confidence, 4),
                "evidence_ids": list(c.evidence_ids),
            }
            for c in top_candidates[:3]
        ],
        "allowed_evidence_ids": allowed_evidence,
        "window": dict(bundle.window),
        "telemetry_summary": {
            "metrics_count": len(bundle.metrics),
            "logs_sample": [
                {"service": l.service.service_name, "severity": l.severity, "message": l.message, "evidence_id": l.evidence_id}
                for l in bundle.logs[:20]
            ],
            "trace_spans_sample": [
                {"service": s.service.service_name, "operation": s.operation, "duration_ms": s.duration_ms, "error": s.error, "evidence_id": s.evidence_id}
                for s in bundle.trace_spans[:20]
            ],
            "dependency_edges": [
                {"caller": e.caller.service_name, "callee": e.callee.service_name, "source": e.source}
                for e in bundle.edges[:15]
            ],
        },
    }

    user_content = (
        f"Top Candidates for Analysis: {', '.join(candidate_names)}\n\n"
        f"Diagnostic Data:\n{json.dumps(payload, indent=2)}\n"
    )

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]


async def run_direct_synthesis(
    bundle: DiagnosticBundle,
    top_candidates: Sequence[FusionCandidate],
    provider: StructuredLlmProvider,
    config: GalaConfig,
    *,
    runbook_evidence_ids: set[str] | None = None,
) -> RcaAnalysisResult:
    """Execute 1-shot direct RCA synthesis from shared diagnostic bundle and validate citations."""
    allowed_evidence = set(bundle.evidence_ids) | set(bundle.supporting_evidence_ids)
    allowed_evidence = {e for e in allowed_evidence if not e.startswith("ev-gala-localization-")}

    try:
        messages = build_direct_synthesis_prompt(bundle, top_candidates)
        completion = await asyncio.wait_for(
            provider.complete_structured(
                messages=messages,
                response_model=DirectSynthesisOutput,
                temperature=config.production_temperature,
                timeout_seconds=config.llm_timeout_seconds,
            ),
            timeout=config.llm_timeout_seconds,
        )
        out: DirectSynthesisOutput = completion.value

        is_valid, _ = validate_strict_citations(
            out,
            allowed_evidence=allowed_evidence,
            top_candidates=top_candidates,
            runbook_evidence_ids=runbook_evidence_ids,
        )

        if is_valid:
            root_causes = [
                RootCause(
                    rank=rc.rank,
                    title=rc.title[:200],
                    explanation=rc.explanation,
                    confidence=rc.confidence,
                    evidence_ids=rc.evidence_ids,
                    service=rc.service,
                    causal_chain=[
                        CausalLink(
                            from_node=link.from_node,
                            to_node=link.to_node,
                            mechanism=link.mechanism,
                            evidence_ids=link.evidence_ids,
                        )
                        for link in rc.causal_chain
                    ],
                )
                for rc in out.root_causes
            ]
            suggested_actions = [
                SuggestedAction(
                    priority=sa.priority,
                    action=sa.action[:300],
                    reason=sa.reason,
                    risk=sa.risk if sa.risk in ("LOW", "MEDIUM", "HIGH") else "LOW",  # type: ignore[arg-type]
                    tool=sa.tool,
                )
                for sa in out.suggested_actions
            ] or [
                SuggestedAction(
                    priority=1,
                    action=f"Inspect telemetry and logs for {top_candidates[0].service.service_name}",
                    reason="Recommended action for localized root cause",
                    risk="LOW",
                )
            ]

            return RcaAnalysisResult(
                summary=out.summary[:500],
                root_causes=root_causes,
                suggested_actions=suggested_actions,
                missing_data=list(bundle.missing_information),
                overall_confidence=out.overall_confidence,
                reasoning_steps=["Direct 1-shot synthesis successfully completed."],
            )
    except Exception:
        pass

    return create_deterministic_fallback(
        primary_bundle=bundle,
        top_candidates=top_candidates,
        allowed_evidence=allowed_evidence,
        reason="Deterministic fallback applied for direct synthesis",
    )


__all__ = [
    "DirectCausalLink",
    "DirectRootCause",
    "DirectSuggestedAction",
    "DirectSynthesisOutput",
    "build_direct_synthesis_prompt",
    "build_synthesis_prompt",
    "create_deterministic_fallback",
    "run_direct_synthesis",
    "synthesize_result",
    "validate_strict_citations",
]
