"""Deterministic weighted Reciprocal Rank Fusion (RRF) across modalities."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import math
from typing import Sequence

from .config import GalaConfig
from .models import (
    FusionCandidate,
    FusionResult,
    ModalityRanking,
    ModalityScore,
    ServiceKey,
)


CALIBRATION_VERSION = "gala.calibration.v1"
CALIBRATION_VERSION_FLOAT = 1.0


def compute_calibrated_confidence(
    *,
    normalized_fusion_score: float,
    modality_agreement: float,
    mean_percentile: float,
    quality_penalty: float = 0.0,
) -> tuple[float, dict[str, float]]:
    """Pure, versioned calibration function for diagnostic confidence."""
    raw = (
        0.5 * normalized_fusion_score
        + 0.3 * modality_agreement
        + 0.2 * mean_percentile
        - quality_penalty
    )
    clamped = max(0.0, min(1.0, float(raw)))
    components = {
        "calibration_version": CALIBRATION_VERSION_FLOAT,
        "normalized_fusion_score": float(normalized_fusion_score),
        "modality_agreement": float(modality_agreement),
        "mean_percentile": float(mean_percentile),
        "quality_penalty": float(quality_penalty),
    }
    return clamped, components


def fuse_rankings(
    rankings: Sequence[ModalityRanking],
    config: GalaConfig,
    *,
    its_upstream_candidate: FusionCandidate | None = None,
) -> FusionResult:
    """Fuse modality rankings using deterministic weighted RRF and select Top-3 candidates."""
    # 1. Identify globally available modalities (status == "ok")
    available = [r for r in rankings if r.status == "ok" and r.items]
    if not available:
        if its_upstream_candidate is not None:
            return FusionResult(
                status="ok",
                top_candidates=(replace(its_upstream_candidate, rank=1),),
                reason=None,
                metadata={
                    "calibration_version": CALIBRATION_VERSION,
                    "epsilon": float(config.rrf_epsilon),
                    "upstream_prioritized": True,
                },
            )
        return FusionResult(
            status="insufficient_data",
            top_candidates=(),
            reason="no available modalities with ok status and items",
            metadata={
                "calibration_version": CALIBRATION_VERSION,
                "epsilon": float(config.rrf_epsilon),
            },
        )

    # 2. Renormalize configured weights once across globally available modalities A
    configured_weights = config.modality_weights
    raw_weights = [configured_weights.get(r.modality, 1.0) for r in available]
    total_weight = sum(raw_weights)
    if total_weight > 0:
        norm_weights = [w / total_weight for w in raw_weights]
    else:
        norm_weights = [1.0 / len(available) for _ in available]

    modality_weight_map = {
        r.modality: w for r, w in zip(available, norm_weights)
    }

    # 3. Collect services and their modality presence S(v)
    services_seen: set[ServiceKey] = set()
    service_items_by_modality: dict[ServiceKey, dict[str, ModalityScore]] = defaultdict(dict)

    for ranking in available:
        for item in ranking.items:
            services_seen.add(item.service)
            service_items_by_modality[item.service][ranking.modality] = item

    all_services = sorted(services_seen)
    if not all_services:
        return FusionResult(
            status="insufficient_data",
            top_candidates=(),
            reason="no services found in available modality rankings",
            metadata={
                "calibration_version": CALIBRATION_VERSION,
                "epsilon": float(config.rrf_epsilon),
            },
        )

    # 4. Compute weighted RRF, agreement, consensus, and confidence for each service
    epsilon = config.rrf_epsilon
    max_possible_score = 1.0 / (epsilon + 1.0)  # when a service is rank 1 in all available modalities
    num_available = len(available)

    modality_len_map = {r.modality: len(r.items) for r in available}

    candidate_records: list[FusionCandidate] = []

    for service in all_services:
        s_items = service_items_by_modality[service]
        s_modalities = s_items.keys()

        fusion_score = 0.0
        percentiles: list[float] = []
        modality_ranks: dict[str, int] = {}
        all_ev_ids: set[str] = set()
        penalty = 0.0

        for mod_name, item in s_items.items():
            w = modality_weight_map[mod_name]
            rank = item.rank
            modality_ranks[mod_name] = rank
            all_ev_ids.update(item.evidence_ids)

            # RRF contribution
            coverage = 1.0
            fusion_score += w * coverage / (epsilon + rank)

            # Normalized percentile within modality
            n_m = modality_len_map[mod_name]
            if n_m <= 1:
                pct = 1.0
            else:
                pct = 1.0 - (rank - 1) / (n_m - 1)
            percentiles.append(pct)

            # Exclusions / quality penalty
            if item.exclusions:
                penalty += len(item.exclusions) * 0.05

        penalty = min(penalty, 0.5)

        agreement = len(s_modalities) / float(num_available)
        mean_percentile = sum(percentiles) / len(percentiles) if percentiles else 0.0
        norm_score = min(1.0, fusion_score / max_possible_score) if max_possible_score > 0 else 0.0

        confidence, components = compute_calibrated_confidence(
            normalized_fusion_score=norm_score,
            modality_agreement=agreement,
            mean_percentile=mean_percentile,
            quality_penalty=penalty,
        )

        candidate_records.append(
            FusionCandidate(
                service=service,
                rank=1,  # temporary, will be assigned after sort
                score=float(fusion_score),
                modality_agreement=float(agreement),
                mean_percentile=float(mean_percentile),
                modality_ranks=modality_ranks,
                evidence_ids=tuple(sorted(all_ev_ids)),
                confidence=float(confidence),
                confidence_components=components,
            )
        )

    # 5. Deterministic multi-tier sort:
    # 1. descending fusion score
    # 2. descending modality agreement
    # 3. descending mean percentile
    # 4. ascending canonical key
    sorted_candidates = sorted(
        candidate_records,
        key=lambda c: (
            -c.score,
            -c.modality_agreement,
            -c.mean_percentile,
            c.service,
        ),
    )

    # 6. Select Top-K (up to 3) candidates, prioritizing ITS upstream if present
    if its_upstream_candidate is not None:
        remaining = [c for c in sorted_candidates if c.service != its_upstream_candidate.service]
        candidate_pool = [its_upstream_candidate] + remaining
    else:
        candidate_pool = sorted_candidates

    top_candidates = [
        replace(c, rank=i)
        for i, c in enumerate(candidate_pool[: config.top_k], start=1)
    ]

    return FusionResult(
        status="ok",
        top_candidates=tuple(top_candidates),
        reason=None,
        metadata={
            "available_modalities": tuple(sorted(r.modality for r in available)),
            "renormalized_weights": {r.modality: float(modality_weight_map[r.modality]) for r in available},
            "calibration_version": CALIBRATION_VERSION,
            "epsilon": float(epsilon),
            "total_evaluated_services": len(all_services),
        },
    )
