"""BARO metric anomaly detection and root cause severity adapter."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from baro.anomaly_detection import bocpd
from baro.root_cause_analysis import robust_scorer

from .config import GalaConfig
from .fcadl import series_column_key
from .models import IncidentSnapshot, ModalityRanking, ModalityScore, ServiceKey

logger = logging.getLogger("k8s_incident_agent.agent.gala.baro")


class BaroAdapter:
    """Adapter for external BARO BOCPD and RobustScorer."""

    def __init__(self, config: GalaConfig | None = None) -> None:
        self.config = config or GalaConfig()

    def rank(
        self,
        snapshot: IncidentSnapshot,
        fcadl_tau: int | float | datetime | None = None,
    ) -> ModalityRanking:
        """Compute metric severity ranking using BARO RobustScorer."""
        if not snapshot.metrics:
            return ModalityRanking(
                modality="baro",
                status="insufficient_data",
                items=(),
                reason="no metric series present in snapshot",
            )

        # Build DataFrame of aligned series
        series_records: dict[str, dict[float, float]] = {}
        col_to_service: dict[str, ServiceKey] = {}
        col_to_evidence: dict[str, list[str]] = {}

        for s in snapshot.metrics:
            col_id = series_column_key(dict(s.labels))
            if col_id not in series_records:
                series_records[col_id] = {}
                col_to_service[col_id] = s.service
                col_to_evidence[col_id] = []
            if s.evidence_id:
                col_to_evidence[col_id].append(s.evidence_id)
            for pt in s.points:
                series_records[col_id][pt.timestamp.timestamp()] = pt.value

        if len(series_records) < 2:
            return ModalityRanking(
                modality="baro",
                status="insufficient_data",
                items=(),
                reason="fewer than 2 metric series available for BARO scoring",
            )

        df = pd.DataFrame.from_dict(series_records).sort_index().ffill().bfill().fillna(0.0)
        if len(df) < 2:
            return ModalityRanking(
                modality="baro",
                status="insufficient_data",
                items=(),
                reason="fewer than 2 time samples available for BARO scoring",
            )

        # Determine anomaly changepoint tau
        tau: int | None = None
        tau_source: str | None = None

        if fcadl_tau is not None:
            if isinstance(fcadl_tau, datetime):
                tau = int(fcadl_tau.timestamp())
            else:
                tau = int(fcadl_tau)
            tau_source = "fcadl"
        elif snapshot.tau is not None:
            tau = int(snapshot.tau.timestamp())
            tau_source = snapshot.tau_source or "fcadl"
        else:
            try:
                anomalies = bocpd(df.assign(time=df.index))
                if anomalies:
                    # Select first detected changepoint
                    first_anomaly = anomalies[0]
                    tau = int(first_anomaly.timestamp()) if isinstance(first_anomaly, datetime) else int(first_anomaly)
                    tau_source = "baro"
            except Exception as exc:
                logger.warning("BARO BOCPD changepoint detection failed: %s", exc)

        # The upstream RobustScorer requires a `time` column and a split point.
        # Use the observation-window midpoint if BOCPD found no changepoint.
        if tau is None or (tau_source == "baro" and not (df.index[0] < tau < df.index[-1])):
            tau = int(df.index[len(df) // 2])
            tau_source = "window_midpoint"

        # Execute RobustScorer
        try:
            score_result = robust_scorer(df.assign(time=df.index), inject_time=tau)
        except Exception as exc:
            logger.warning("BARO robust_scorer failed: %s", exc)
            return ModalityRanking(
                modality="baro",
                status="failed",
                items=(),
                reason=f"BARO robust_scorer error: {exc}",
            )

        # Parse robust_scorer results
        ranks = score_result.get("ranks", []) if isinstance(score_result, Mapping) else []
        raw_scores = score_result.get("scores", []) if isinstance(score_result, Mapping) else []

        col_scores: dict[str, float] = {}
        if isinstance(raw_scores, Mapping):
            for k, v in raw_scores.items():
                try:
                    col_scores[str(k)] = float(v)
                except (TypeError, ValueError):
                    pass
        elif isinstance(raw_scores, (list, tuple)):
            for item in raw_scores:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    try:
                        col_scores[str(item[0])] = float(item[1])
                    except (TypeError, ValueError):
                        pass

        # If scores are not explicitly returned, derive from ranks
        if not col_scores and ranks:
            n_ranks = len(ranks)
            for idx, col in enumerate(ranks):
                col_scores[str(col)] = float(n_ranks - idx)

        # Aggregate series scores to service level (mean of top 3)
        service_series_scores: dict[ServiceKey, list[float]] = {}
        service_evidence: dict[ServiceKey, set[str]] = {}

        for col, score in col_scores.items():
            svc = col_to_service.get(col)
            if svc is None:
                # Try finding service matching prefix
                for c_id, s_key in col_to_service.items():
                    if c_id == col or s_key.service_name == col.split(":")[0]:
                        svc = s_key
                        break
            if svc is None:
                continue

            if svc not in service_series_scores:
                service_series_scores[svc] = []
                service_evidence[svc] = set()
            service_series_scores[svc].append(score)
            service_evidence[svc].update(col_to_evidence.get(col, []))

        # Include any remaining services in snapshot with zero score
        for svc in set(col_to_service.values()):
            if svc not in service_series_scores:
                service_series_scores[svc] = [0.0]
                service_evidence[svc] = set()

        service_final_scores: list[tuple[float, ServiceKey, tuple[str, ...]]] = []
        for svc, scores in service_series_scores.items():
            top3 = sorted(scores, reverse=True)[:3]
            mean_score = float(np.mean(top3)) if top3 else 0.0
            service_final_scores.append((mean_score, svc, tuple(sorted(service_evidence[svc]))))

        # Sort descending by score, then ascending by canonical ServiceKey
        service_final_scores.sort(key=lambda item: (-item[0], item[1]))

        items: list[ModalityScore] = []
        for rank_num, (score, svc, ev_ids) in enumerate(service_final_scores, start=1):
            items.append(
                ModalityScore(
                    service=svc,
                    score=round(score, 8),
                    rank=rank_num,
                    evidence_ids=ev_ids,
                    features={
                        "robust_score": round(score, 8),
                        "series_count": float(len(service_series_scores[svc])),
                    },
                )
            )

        metadata: dict[str, Any] = {}
        if tau is not None:
            metadata["tau"] = tau
        if tau_source is not None:
            metadata["tau_source"] = tau_source

        return ModalityRanking(
            modality="baro",
            status="ok",
            items=tuple(items),
            metadata=metadata,
        )


__all__ = ["BaroAdapter"]
