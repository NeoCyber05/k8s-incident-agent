"""Hypothesis tree for the investigation canvas.

Engines that track per-hypothesis verdicts (GALA+ agentic investigation) attach
``RcaAnalysisResult.hypotheses`` directly. Every other engine gets a tree derived
from its ranked root causes plus the hypotheses the LLM explicitly ruled out.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Optional

from k8s_incident_agent.rca.schemas import Hypothesis, HypothesisStatus, RcaAnalysisResult

# A root cause at or above this confidence is reported as validated; below it the
# evidence supports the hypothesis without settling it.
VALIDATED_CONFIDENCE = 0.6
# An investigated hypothesis at or below this confidence is treated as ruled out.
INVALIDATED_CONFIDENCE = 0.2

TITLE_LIMIT = 200


def clip_title(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= TITLE_LIMIT else text[: TITLE_LIMIT - 1] + "…"


def classify(
    confidence: float,
    *,
    supporting: int,
    counter: int,
    is_root_cause: bool = False,
) -> HypothesisStatus:
    if is_root_cause:
        return "VALIDATED" if confidence >= VALIDATED_CONFIDENCE else "INCONCLUSIVE"
    if confidence <= INVALIDATED_CONFIDENCE or counter > supporting:
        return "INVALIDATED"
    return "INCONCLUSIVE"


def hypotheses_from_analysis(result: RcaAnalysisResult) -> list[Hypothesis]:
    hypotheses = [
        Hypothesis(
            id=f"hyp-rc-{cause.rank}",
            title=clip_title(cause.title),
            service=cause.service,
            status=classify(
                cause.confidence,
                supporting=len(cause.evidence_ids),
                counter=0,
                is_root_cause=True,
            ),
            confidence=cause.confidence,
            rationale=cause.explanation,
            supporting_evidence_ids=list(dict.fromkeys(cause.cited_evidence_ids())),
            root_cause_rank=cause.rank,
        )
        for cause in sorted(result.root_causes, key=lambda item: item.rank)
    ]
    hypotheses.extend(
        Hypothesis(
            id=f"hyp-rejected-{index}",
            title=clip_title(rejected.title),
            status="INVALIDATED",
            confidence=0.0,
            rationale=rejected.reason,
            counter_evidence_ids=list(dict.fromkeys(rejected.counter_evidence_ids)),
        )
        for index, rejected in enumerate(result.rejected_hypotheses, start=1)
    )
    return hypotheses


def _clean_ids(
    ids: Iterable[str],
    mapping: Mapping[str, str],
    allowed: Optional[set[str]],
) -> list[str]:
    cleaned: list[str] = []
    for evidence_id in ids:
        if allowed is not None and evidence_id not in allowed:
            continue
        mapped = mapping.get(evidence_id, evidence_id)
        if mapped not in cleaned:
            cleaned.append(mapped)
    return cleaned


def finalize_hypotheses(
    result: RcaAnalysisResult,
    *,
    evidence_id_mapping: Mapping[str, str] | None = None,
    allowed_evidence_ids: Optional[set[str]] = None,
) -> list[dict]:
    """Serializable hypothesis tree with evidence IDs remapped to persisted IDs.

    Citations outside ``allowed_evidence_ids`` are dropped instead of failing the
    run: rejected hypotheses are display-only and never gate the RCA result.
    Parents that do not exist in the tree are detached so the canvas never
    renders dangling edges.
    """
    mapping = evidence_id_mapping or {}
    hypotheses = result.hypotheses or hypotheses_from_analysis(result)
    known_ids = {item.id for item in hypotheses}
    return [
        item.model_copy(
            update={
                "parent_id": (
                    item.parent_id
                    if item.parent_id in known_ids and item.parent_id != item.id
                    else None
                ),
                "supporting_evidence_ids": _clean_ids(
                    item.supporting_evidence_ids, mapping, allowed_evidence_ids
                ),
                "counter_evidence_ids": _clean_ids(
                    item.counter_evidence_ids, mapping, allowed_evidence_ids
                ),
            }
        ).model_dump()
        for item in hypotheses
    ]
