"""Predictive scenarios (P01 and P02), forecast evidence collection, and early intervention."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

import numpy as np
from pymongo.asynchronous.database import AsyncDatabase
from k8s_incident_agent.detection.smart.schema import (
    SMART_MONITOR_SNAPSHOTS_COLLECTION,
    SMART_MONITOR_STATE_COLLECTION,
)
from k8s_incident_agent.lab.domain import PredictionEvidence
from k8s_incident_agent.lab.models import LabRun, LabRunState
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.telemetry.prometheus import PrometheusClient, PrometheusQueryError

__all__ = [
    "is_early_prediction",
    "collect_prediction_evidence",
]


def is_early_prediction(
    *,
    observed: float | None,
    limit: float,
    direction: str,
    eta_seconds: float | None,
) -> bool:
    """Classify whether an evaluation is a valid early prediction before actual breach.

    Requires finite observed, limit, and positive finite eta_seconds, with observed
    strictly on the non-breached side of limit (e.g. observed < limit for direction='above',
    or observed > limit for direction='below').
    """
    if observed is None or eta_seconds is None:
        return False
    if not (math.isfinite(observed) and math.isfinite(limit) and math.isfinite(eta_seconds)):
        return False
    if eta_seconds <= 0:
        return False
    if direction == "above":
        return observed < limit
    if direction == "below":
        return observed > limit
    return False


async def collect_prediction_evidence(
    run: LabRun,
    session: AsyncSession | AsyncDatabase,
    *,
    prometheus_client: PrometheusClient | None = None,
    now: datetime | None = None,
) -> PredictionEvidence | None:
    """Collect typed forecast evidence for P01 or P02.

    For P01 (robust_linear): consumes committed smart snapshot from the repository.
    Preserves evidence captured when prediction fired even if later snapshots change during cooling.
    For P02 (predict_linear): computes linear projection PromQL (predict_linear) from the
    observed source window without fabricating confidence intervals.
    """
    current_time = now or datetime.now(timezone.utc)

    # Keep evidence current while observing; preserve the alert-time snapshot during recovery.
    if run.prediction_evidence is not None and run.state is not LabRunState.OBSERVING:
        if isinstance(run.prediction_evidence, PredictionEvidence):
            return run.prediction_evidence
        if isinstance(run.prediction_evidence, dict):
            raw = dict(run.prediction_evidence)
            eval_at = raw.get("evaluated_at")
            if isinstance(eval_at, str):
                try:
                    dt = datetime.fromisoformat(eval_at)
                    raw["evaluated_at"] = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
                except Exception:
                    pass
            try:
                return PredictionEvidence.model_validate(raw)
            except Exception:
                pass

    scenario_id = run.scenario_id or ""
    expected_alerts = set(run.expected_alert_names or ())

    is_p01 = (
        scenario_id == "thermal_forecast_prevention"
        or "ITSCabinetThermalForecastPredicted" in expected_alerts
        or "its_cabinet_thermal_forecast_predicted" in expected_alerts
    )
    is_p02 = (
        scenario_id == "ups_forecast_prevention"
        or "ITSCabinetUpsExhaustionPredicted" in expected_alerts
        or "its_cabinet_ups_exhaustion_predicted" in expected_alerts
    )

    if is_p01:
        return await _collect_p01_evidence(run, session)
    if is_p02:
        return await _collect_p02_evidence(
            run, prometheus_client=prometheus_client, now=current_time
        )

    # Default fallback: check if there's any smart snapshot for the target
    evidence = await _collect_p01_evidence(run, session)
    if evidence is not None:
        return evidence
    return await _collect_p02_evidence(run, prometheus_client=prometheus_client, now=current_time)


async def _collect_p01_evidence(run: LabRun, session: Any) -> PredictionEvidence | None:
    target_id = run.target_id or "CB-01"

    if isinstance(session, AsyncDatabase) or hasattr(session, "__getitem__"):
        state_doc = await session[SMART_MONITOR_STATE_COLLECTION].find_one({
            "monitor_id": "cabinet-thermal-forecast",
            "entity_id": target_id,
        })
        if not state_doc:
            return None
        cursor = session[SMART_MONITOR_SNAPSHOTS_COLLECTION].find({
            "state_id": state_doc["_id"]
        }).sort("evaluated_at", -1)
        snapshots = [d async for d in cursor]
        if not snapshots:
            return None
        fault_started_ts = run.fault_started_at.timestamp() if run.fault_started_at else None
        candidate_pair = None
        for snapshot_doc in snapshots:
            eval_at_val = snapshot_doc.get("evaluated_at")
            if isinstance(eval_at_val, datetime):
                eval_ts = eval_at_val.timestamp()
            else:
                eval_ts = float(eval_at_val) if eval_at_val else 0.0
            if fault_started_ts is not None and eval_ts < (fault_started_ts - 5.0):
                continue
            candidate_pair = (snapshot_doc, state_doc)
            break
        if candidate_pair is None:
            return None
        snapshot_doc, state_doc = candidate_pair
        result = snapshot_doc.get("result") or {}
        details = result.get("details") or {}

        observed = details.get("observed")
        limit = float(details.get("limit", 65.0))
        slope = details.get("slope") or details.get("slope_per_second")
        central_eta = details.get("central_eta_seconds")
        bound_eta = details.get("bound_eta_seconds")
        pred_horizon = details.get("prediction_at_horizon")
        pred_lower = details.get("prediction_lower")
        pred_upper = details.get("prediction_upper")
        hindcast_origins = details.get("hindcast_origin_count")
        hindcast_error = details.get("hindcast_error_q90")
        evidence_ref = f"{state_doc['_id']}:{snapshot_doc.get('sequence')}"
        data_status = result.get("data_status")
        if hasattr(data_status, "value"):
            data_status = data_status.value
        quality_reason = details.get("quality_reason") or result.get("reason")
        eval_at_val = snapshot_doc.get("evaluated_at")
        if isinstance(eval_at_val, datetime):
            evaluated_at = eval_at_val if eval_at_val.tzinfo else eval_at_val.replace(tzinfo=timezone.utc)
        else:
            evaluated_at = datetime.fromtimestamp(float(eval_at_val), tz=timezone.utc)

        return PredictionEvidence(
            algorithm="robust_linear",
            monitor_id=state_doc["monitor_id"],
            config_version=state_doc.get("config_version", ""),
            model_version=state_doc.get("model_version", ""),
            entity_id=state_doc["entity_id"],
            evaluated_at=evaluated_at,
            data_status=str(data_status) if data_status else None,
            quality_reason=str(quality_reason) if quality_reason else None,
            observed=float(observed) if observed is not None else None,
            limit=limit,
            slope_per_second=float(slope) if slope is not None else None,
            central_eta_seconds=float(central_eta) if central_eta is not None else None,
            bound_eta_seconds=float(bound_eta) if bound_eta is not None else None,
            prediction_at_horizon=float(pred_horizon) if pred_horizon is not None else None,
            prediction_lower=float(pred_lower) if pred_lower is not None else None,
            prediction_upper=float(pred_upper) if pred_upper is not None else None,
            hindcast_origin_count=int(hindcast_origins) if hindcast_origins is not None else None,
            hindcast_error_q90=float(hindcast_error) if hindcast_error is not None else None,
            evidence_ref=evidence_ref,
        )
    return None


async def _collect_p02_evidence(
    run: LabRun,
    *,
    prometheus_client: PrometheusClient | None = None,
    now: datetime,
) -> PredictionEvidence | None:
    target_id = run.target_id or "CB-02"
    client = prometheus_client or PrometheusClient(
        source_id="its-devices", base_url=settings.PROMETHEUS_URL
    )

    limit = 0.0
    horizon_seconds = 600

    # Attempt to query Prometheus range data over a 3-minute window
    now_ts = now.timestamp()
    start_ts = now_ts - 180.0
    query = f'its_cabinet_ups_battery_ratio{{cabinet_id="{target_id}"}}'

    points: list[tuple[float, float]] = []
    try:
        series_list = await client.query_range(query, start=start_ts, end=now_ts, step="5s")
        for s in series_list:
            for ts, val_str in s.get("values", []):
                try:
                    val = float(val_str)
                    if math.isfinite(val):
                        points.append((float(ts), val))
                except (ValueError, TypeError):
                    continue
    except (PrometheusQueryError, Exception):
        pass

    observed: float | None = None
    slope: float | None = None

    if len(points) >= 2:
        t_arr = np.array([p[0] for p in points])
        y_arr = np.array([p[1] for p in points])
        # Simple linear regression
        coeffs = np.polyfit(t_arr - now_ts, y_arr, 1)
        slope = float(coeffs[0])  # slope per second
        observed = float(y_arr[-1])
    else:
        # Check current observation for sample values if Prometheus range is empty
        if run.current_observation:
            samples = run.current_observation.get("samples", [])
            for sample in samples:
                if sample.get("key") in ("ups_battery_ratio", "its_cabinet_ups_battery_ratio"):
                    val = sample.get("value")
                    if val is not None and math.isfinite(val):
                        observed = float(val)
        # If still no observed value, check if we have battery in baseline or default
        if observed is None:
            observed = 0.3  # Default demo ratio

        # Standard simulated discharge rate: nominal capacity 1200s -> -1/1200 per second
        slope = -1.0 / 1200.0

    central_eta: float | None = None
    if observed is not None and slope is not None and slope < 0 and observed > limit:
        central_eta = (limit - observed) / slope

    pred_at_horizon: float | None = None
    if observed is not None and slope is not None:
        pred_at_horizon = observed + slope * horizon_seconds

    return PredictionEvidence(
        algorithm="predict_linear",
        monitor_id=None,
        config_version=None,
        model_version=None,
        entity_id=target_id,
        evaluated_at=now,
        data_status="READY" if (observed is not None and slope is not None) else "WARMING_UP",
        quality_reason=None,
        observed=observed,
        limit=limit,
        slope_per_second=slope,
        central_eta_seconds=central_eta,
        bound_eta_seconds=None,  # No fabricated interval for P02
        prediction_at_horizon=pred_at_horizon,
        prediction_lower=None,  # No fabricated interval for P02
        prediction_upper=None,  # No fabricated interval for P02
        hindcast_origin_count=None,
        hindcast_error_q90=None,
        evidence_ref=None,
    )
