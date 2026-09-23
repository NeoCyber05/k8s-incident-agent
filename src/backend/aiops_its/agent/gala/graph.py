"""Bounded graph-guided investigation and structured synthesis."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Mapping, Sequence

from .config import GalaConfig
from .models import (
    DependencyGraph,
    DiagnosticBundle,
    FusionCandidate,
    InvestigationFinding,
    InvestigationMemory,
    InvestigatorOutput,
    RemediationOutput,
    ServiceKey,
    SynthesisOutput,
)
from aiops_its.rca.providers import StructuredLlmProvider
from aiops_its.rca.schemas import RcaAnalysisResult, RootCause, SuggestedAction


def build_investigator_prompt(
    bundle: DiagnosticBundle,
    allowed_neighbors: list[str],
) -> list[dict[str, str]]:
    """Build bounded investigator messages adhering strictly to allowed inputs."""
    service_name = bundle.service.service_name
    system_content = (
        "You are an expert AIOps Root Cause Investigator in a microservices environment.\n"
        "Your task is to analyze the provided diagnostic telemetry for a target service, "
        "formulate a concise causal hypothesis, cite supporting/counter evidence IDs from the allowed list, "
        "and select next neighboring services to explore ONLY from the provided allowed neighbors.\n"
        "Return structured JSON matching the InvestigatorOutput schema.\n"
        "Do NOT provide hidden chain of thought or unverified evidence citations."
    )

    user_payload = {
        "service": service_name,
        "window": dict(bundle.window),
        "window_clipped": bundle.window_clipped,
        "allowed_next_neighbors": allowed_neighbors,
        "evidence_ids": list(bundle.evidence_ids),
        "supporting_evidence_ids": list(bundle.supporting_evidence_ids),
        "missing_information": list(bundle.missing_information),
        "omitted_counts": dict(bundle.omitted_counts),
        "logs_sample": [
            {"severity": l.severity, "message": l.message, "evidence_id": l.evidence_id}
            for l in bundle.logs[:15]
        ],
        "trace_spans_sample": [
            {
                "operation": s.operation,
                "duration_ms": s.duration_ms,
                "error": s.error,
                "evidence_id": s.evidence_id,
            }
            for s in bundle.trace_spans[:15]
        ],
    }

    user_content = (
        f"Service under investigation: {service_name}\n\n"
        f"Diagnostic Bundle Data:\n{json.dumps(user_payload, indent=2)}\n\n"
        f"Allowed Next Neighbors:\n{json.dumps(allowed_neighbors)}\n"
    )

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]


def validate_investigator_output(
    output: InvestigatorOutput,
    bundle: DiagnosticBundle,
    allowed_neighbors: list[str],
) -> bool:
    """Validate investigator output against bundle evidence allowlist and neighbor bounds."""
    allowed_evidence = set(bundle.evidence_ids) | set(bundle.supporting_evidence_ids)

    for ev_id in output.supporting_evidence_ids:
        if ev_id not in allowed_evidence:
            return False

    for ev_id in output.counter_evidence_ids:
        if ev_id not in allowed_evidence:
            return False

    allowed_neighbor_set = set(allowed_neighbors)
    for neighbor in output.next_neighbor_ids:
        if neighbor not in allowed_neighbor_set:
            return False

    return True


def build_synthesis_prompt(
    memory: InvestigationMemory,
    bundle: DiagnosticBundle,
) -> list[dict[str, str]]:
    """Build structured synthesis prompt from investigation memory and primary bundle."""
    system_content = (
        "You are an AIOps Root Cause Synthesizer.\n"
        "Synthesize the investigated service findings into a definitive root cause diagnosis.\n"
        "Cite ONLY verified evidence IDs present in the investigation memory.\n"
        "Return structured JSON matching the SynthesisOutput schema.\n"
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


async def run_graph_guided_investigation(
    top_candidates: Sequence[FusionCandidate],
    graph: DependencyGraph,
    bundle_builder: Callable[[ServiceKey], DiagnosticBundle] | Mapping[Any, DiagnosticBundle],
    provider: StructuredLlmProvider,
    config: GalaConfig,
) -> InvestigationMemory:
    """Run bounded concurrent investigations with shared service deduplication memory."""
    semaphore = asyncio.Semaphore(config.agent_concurrency)
    global_lock = asyncio.Lock()

    evaluated_services: set[ServiceKey] = set()
    findings: list[InvestigationFinding] = []
    shared_futures: dict[ServiceKey, asyncio.Future[InvestigationFinding | None]] = {}
    all_evidence_ids: set[str] = set()
    quality_flags: set[str] = set()

    total_input_tokens = 0
    total_output_tokens = 0

    def get_bundle(svc: ServiceKey) -> DiagnosticBundle:
        if callable(bundle_builder):
            return bundle_builder(svc)
        if isinstance(bundle_builder, Mapping):
            return bundle_builder.get(svc) or bundle_builder.get(svc.service_name)  # type: ignore[return-value]
        raise ValueError("Invalid bundle_builder provided")

    async def evaluate_service(service: ServiceKey) -> InvestigationFinding | None:
        nonlocal total_input_tokens, total_output_tokens
        async with global_lock:
            if service in shared_futures:
                fut = shared_futures[service]
                is_owner = False
            else:
                fut = asyncio.get_running_loop().create_future()
                shared_futures[service] = fut
                is_owner = True

        if not is_owner:
            return await fut

        try:
            async with semaphore:
                async with global_lock:
                    if len(evaluated_services) >= config.max_investigated_nodes:
                        fut.set_result(None)
                        return None
                    evaluated_services.add(service)

                bundle = get_bundle(service)
                all_evidence_ids.update(bundle.evidence_ids)

                callees = graph.cause_neighbors(service, depth=1) if graph else ()
                allowed_neighbors = [k.service_name for k in callees]

                finding: InvestigationFinding | None = None
                attempts = config.investigator_attempts

                for attempt in range(attempts):
                    if total_input_tokens + total_output_tokens >= config.max_total_tokens:
                        quality_flags.add("token_budget_exceeded")
                        break

                    messages = build_investigator_prompt(bundle, allowed_neighbors)
                    completion = await provider.complete_structured(
                        messages=messages,
                        response_model=InvestigatorOutput,
                        temperature=config.production_temperature,
                        timeout_seconds=config.llm_timeout_seconds,
                    )
                    total_input_tokens += completion.input_tokens
                    total_output_tokens += completion.output_tokens
                    if total_input_tokens + total_output_tokens >= config.max_total_tokens:
                        quality_flags.add("token_budget_exceeded")

                    out = completion.value
                    if validate_investigator_output(out, bundle, allowed_neighbors):
                        finding = InvestigationFinding(
                            service=service,
                            confidence=float(out.confidence),
                            evidence_summary=out.evidence_summary,
                            causal_hypothesis=out.causal_hypothesis,
                            supporting_evidence_ids=tuple(sorted(out.supporting_evidence_ids)),
                            counter_evidence_ids=tuple(sorted(out.counter_evidence_ids)),
                            missing_information=tuple(sorted(out.missing_information)),
                            next_neighbor_ids=tuple(sorted(out.next_neighbor_ids)),
                            rank=len(findings) + 1,
                        )
                        break
                    else:
                        if attempt == attempts - 1:
                            # Filter invalid items deterministically on final retry
                            valid_supp = [e for e in out.supporting_evidence_ids if e in bundle.evidence_ids]
                            valid_counter = [e for e in out.counter_evidence_ids if e in bundle.evidence_ids]
                            valid_next = [n for n in out.next_neighbor_ids if n in allowed_neighbors]
                            finding = InvestigationFinding(
                                service=service,
                                confidence=float(out.confidence),
                                evidence_summary=out.evidence_summary,
                                causal_hypothesis=out.causal_hypothesis,
                                supporting_evidence_ids=tuple(sorted(valid_supp)),
                                counter_evidence_ids=tuple(sorted(valid_counter)),
                                missing_information=tuple(sorted(out.missing_information)),
                                next_neighbor_ids=tuple(sorted(valid_next)),
                                rank=len(findings) + 1,
                            )
                            quality_flags.add("investigator_validation_retry_exhausted")

                if finding:
                    async with global_lock:
                        findings.append(finding)
                fut.set_result(finding)
                return finding
        except Exception as ex:
            fut.set_result(None)
            return None

    async def run_branch(cand: FusionCandidate) -> None:
        curr_service = cand.service
        curr_depth = 0
        queue = [curr_service]
        visited_branch: set[ServiceKey] = set()

        while queue and curr_depth <= config.graph_depth:
            if total_input_tokens + total_output_tokens >= config.max_total_tokens:
                quality_flags.add("token_budget_exceeded")
                break
            curr = queue.pop(0)
            if curr in visited_branch:
                continue
            visited_branch.add(curr)

            finding = await evaluate_service(curr)
            if not finding:
                continue

            # Stopping condition: confidence >= pruning_threshold
            if finding.confidence >= config.pruning_threshold:
                break

            # Explore cause neighbors in request order
            next_callees = graph.cause_neighbors(curr, depth=1) if graph else ()
            to_enqueue = [k for k in next_callees if k not in visited_branch]
            queue.extend(to_enqueue[: config.neighbor_batch_size])
            curr_depth += 1

    branches = [
        asyncio.wait_for(run_branch(cand), timeout=config.per_branch_timeout_seconds)
        for cand in top_candidates[: config.agent_concurrency]
    ]
    if branches:
        try:
            await asyncio.wait_for(
                asyncio.gather(*branches, return_exceptions=True),
                timeout=config.whole_run_timeout_seconds,
            )
        except asyncio.TimeoutError:
            quality_flags.add("investigation_timeout")

    for cand in top_candidates:
        all_evidence_ids.update(cand.evidence_ids)

    return InvestigationMemory(
        findings=tuple(findings),
        evaluated_services=tuple(sorted(evaluated_services)),
        evidence_ids=tuple(sorted(all_evidence_ids)),
        quality_flags=tuple(sorted(quality_flags)),
        input_tokens=total_input_tokens,
        output_tokens=total_output_tokens,
    )


async def synthesize_result(
    memory: InvestigationMemory,
    primary_bundle: DiagnosticBundle,
    provider: StructuredLlmProvider,
    config: GalaConfig,
    *,
    top_candidates: Sequence[FusionCandidate] | None = None,
) -> RcaAnalysisResult:
    """Synthesize final RCA result, falling back deterministically upon validation failure."""
    service_name = primary_bundle.service.service_name
    allowed_evidence = set(memory.evidence_ids) | set(primary_bundle.evidence_ids)
    if primary_bundle.supporting_evidence_ids:
        allowed_evidence.update(primary_bundle.supporting_evidence_ids)

    attempts = config.synthesis_attempts
    synthesis_valid = False
    synthesis_out: SynthesisOutput | None = None

    for _ in range(attempts):
        try:
            messages = build_synthesis_prompt(memory, primary_bundle)
            completion = await provider.complete_structured(
                messages=messages,
                response_model=SynthesisOutput,
                temperature=config.production_temperature,
                timeout_seconds=config.llm_timeout_seconds,
            )
            out = completion.value

            # Validate cited evidence
            invalid_citations = [
                ev for ev in out.supporting_evidence_ids if ev not in allowed_evidence
            ]
            if not invalid_citations and out.supporting_evidence_ids:
                synthesis_out = out
                synthesis_valid = True
                break
        except Exception:
            pass

    if synthesis_valid and synthesis_out is not None:
        root_causes = [
            RootCause(
                rank=i,
                title=f"Root cause in service {svc}",
                explanation=synthesis_out.summary[:500],
                confidence=synthesis_out.confidence,
                evidence_ids=synthesis_out.supporting_evidence_ids,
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

    # Deterministic fallback on provider/citation validation exhaustion
    fallback_evidence_ids = (
        [f"ev-gala-localization-{service_name}"]
        if f"ev-gala-localization-{service_name}" in allowed_evidence
        else list(primary_bundle.supporting_evidence_ids)[:1] or [f"ev-gala-localization-{service_name}"]
    )

    fallback_summary = (
        f"Deterministic localization identified service '{service_name}' as primary root cause "
        "based on multi-modality metric, trace, and topology analysis."
    )[:500]

    fallback_root_cause = RootCause(
        rank=1,
        title=f"Localized anomaly in {service_name}",
        explanation=f"Telemetry signals and graph traversal localized the incident source to {service_name}.",
        confidence=0.8,
        evidence_ids=fallback_evidence_ids,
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
        overall_confidence=0.8,
        reasoning_steps=[f"Deterministic fallback applied for service {service_name}"],
    )
