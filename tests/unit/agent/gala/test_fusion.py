"""Unit tests for multi-modality fusion and candidate selection."""

from __future__ import annotations

import pytest

from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.fusion import fuse_rankings
from k8s_incident_agent.agent.gala.models import (
    ModalityRanking,
    ModalityScore,
    ServiceKey,
)


def _key(name: str) -> ServiceKey:
    return ServiceKey(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_name=name,
    )


def _ranking(modality: str, ranks: dict[str, int], status: str = "ok") -> ModalityRanking:
    items = [
        ModalityScore(
            service=_key(name),
            score=1.0 / rank,
            rank=rank,
            evidence_ids=(f"ev-{modality}-{name}",),
            features={"raw_rank": float(rank)},
        )
        for name, rank in ranks.items()
    ]
    return ModalityRanking(
        modality=modality,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        items=tuple(items),
    )


def _cfg(**kwargs) -> GalaConfig:
    return GalaConfig(**kwargs)


def test_missing_service_rank_is_never_evaluated() -> None:
    # baro has geo(1), strix has frontend(1)
    result = fuse_rankings([_ranking("baro", {"geo": 1}), _ranking("strix", {"frontend": 1})], _cfg())
    assert result.status == "ok"
    assert result.by_name("geo").modality_agreement == 0.5
    assert result.by_name("frontend").modality_agreement == 0.5


def test_top_three_tie_breaks_by_agreement_consensus_then_key() -> None:
    # 3 services: a, b, c all tied in fusion score and agreement
    # Tie-breaking falls back to canonical key: "a", "b", "c"
    r1 = _ranking("baro", {"a": 1, "b": 1, "c": 1, "d": 1})
    result = fuse_rankings([r1], _cfg(top_k=3))
    assert [item.service.service_name for item in result.top_candidates] == ["a", "b", "c"]


def test_zero_available_modalities_returns_insufficient_data() -> None:
    r_failed = _ranking("baro", {"geo": 1}, status="failed")
    r_empty = _ranking("strix", {}, status="insufficient_data")
    result = fuse_rankings([r_failed, r_empty], _cfg())
    assert result.status == "insufficient_data"
    assert len(result.top_candidates) == 0


def test_calibrated_confidence_bounded_in_0_1() -> None:
    r1 = _ranking("baro", {"geo": 1, "frontend": 2})
    r2 = _ranking("fcadl", {"geo": 1, "search": 2})
    r3 = _ranking("strix", {"geo": 1, "frontend": 3})
    result = fuse_rankings([r1, r2, r3], _cfg())
    assert result.status == "ok"
    geo = result.by_name("geo")
    assert geo.modality_agreement == 1.0
    assert 0.0 <= geo.confidence <= 1.0
    assert "normalized_fusion_score" in geo.confidence_components
    assert "modality_agreement" in geo.confidence_components
    assert "mean_percentile" in geo.confidence_components
