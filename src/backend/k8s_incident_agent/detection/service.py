"""High-level detector service for FC-ADL."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Union
import numpy as np
import pandas as pd

from k8s_incident_agent.detection.fc_adl import detect_fcadl, localize_root_causes
from k8s_incident_agent.detection.schemas import DetectionResult, FCADLConfig
from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.detection.service")


class FCADLDetector:
    """Service wrapping the FC-ADL anomaly detection and localization pipeline."""

    def __init__(self, default_config: Optional[FCADLConfig] = None) -> None:
        self.config = default_config or FCADLConfig()

    def detect_dataframe(
        self,
        df: pd.DataFrame,
        config: Optional[FCADLConfig] = None,
        timestamps: Optional[List[Any]] = None,
    ) -> DetectionResult:
        """Run FC-ADL detection on a multivariate DataFrame.

        Parameters:
        - df: DataFrame where rows are time steps, columns are metric / service signals.
        - config: Optional override for default config.
        - timestamps: Optional list of timestamps corresponding to DataFrame rows.
        """
        cfg = config or self.config

        # Clean non-numeric columns if any
        numeric_df = df.select_dtypes(include=[np.number])
        if numeric_df.empty or numeric_df.shape[1] < 2:
            logger.warning(
                "FC-ADL requires at least 2 numeric variables, found %d",
                numeric_df.shape[1],
            )
            return DetectionResult(
                has_anomaly=False,
                changepoint_index=None,
                total_windows=0,
                execution_time_seconds=0.0,
            )

        var_map = {idx: col for idx, col in enumerate(numeric_df.columns)}

        anomaly_seq, changepoint, labels, r_dict, exec_time = detect_fcadl(
            numeric_df,
            win=cfg.window_size,
            step=cfg.step,
            thr=cfg.threshold,
            eps=cfg.affinity_eps,
            min_samples=cfg.min_samples,
            min_cluster_size=cfg.min_cluster_size,
            diff_threshold=cfg.diff_threshold,
        )

        has_anomaly = changepoint is not None

        # Localization if anomaly detected
        top_services: List[str] = []
        if has_anomaly and changepoint is not None and r_dict:
            top_services = localize_root_causes(
                r_dict=r_dict,
                labels=labels,
                changepoint=changepoint,
                var_map=var_map,
                top_k=cfg.top_k,
                thr=cfg.threshold,
            )

        # Compute changepoint timestamp if available
        changepoint_ts: Optional[str] = None
        if has_anomaly and changepoint is not None and timestamps:
            # The changepoint window index maps to approx timestamps[changepoint * step]
            ts_idx = min(len(timestamps) - 1, changepoint * cfg.step)
            changepoint_ts = str(timestamps[ts_idx])

        return DetectionResult(
            has_anomaly=has_anomaly,
            changepoint_index=changepoint,
            changepoint_timestamp=changepoint_ts,
            labels=labels,
            anomaly_sequence=anomaly_seq,
            total_windows=len(labels),
            execution_time_seconds=exec_time,
            top_anomalous_services=top_services,
            metadata={
                "variables": list(numeric_df.columns),
                "n_samples": len(numeric_df),
                "window_size": cfg.window_size,
            },
        )

    def detect_prometheus_metrics(
        self,
        metrics_results: List[Dict[str, Any]],
        config: Optional[FCADLConfig] = None,
        service_label_key: str = "service",
    ) -> DetectionResult:
        """Run FC-ADL detection on Prometheus range query results.

        Parameters:
        - metrics_results: list of Prometheus metric results (from /api/v1/query_range).
        - config: Optional override for default config.
        - service_label_key: label key used to identify service / pod (e.g. 'service', 'pod', or '__name__').
        """
        if not metrics_results:
            return DetectionResult(
                has_anomaly=False,
                changepoint_index=None,
                total_windows=0,
                execution_time_seconds=0.0,
            )

        # Parse Prometheus matrix data into DataFrame
        records: Dict[float, Dict[str, float]] = {}
        series_descriptors: Dict[str, Dict[str, Any]] = {}
        seen_names: set[str] = set()

        for idx, item in enumerate(metrics_results):
            metric_meta = item.get("metric", {})
            svc = metric_meta.get(service_label_key) or metric_meta.get("pod") or metric_meta.get("app")
            metric_name = metric_meta.get("__name__")

            if svc and metric_name:
                extra_labels = {
                    str(k): str(v)
                    for k, v in sorted(metric_meta.items())
                    if k not in (service_label_key, "pod", "app", "__name__", "instance")
                }
                if extra_labels:
                    suffix = ",".join(f"{k}={v}" for k, v in extra_labels.items())
                    name = f"{svc}:{metric_name}:{suffix}"
                else:
                    name = f"{svc}:{metric_name}"
            elif svc:
                name = svc
            elif metric_name:
                name = metric_name
            else:
                name = f"metric_{idx}"

            if name in seen_names:
                base_name = name
                count = 1
                while f"{base_name}_{count}" in seen_names:
                    count += 1
                name = f"{base_name}_{count}"
            seen_names.add(name)

            series_descriptors[name] = {
                "service": svc or name,
                "metric_name": metric_name or "",
                "labels": metric_meta,
            }

            values = item.get("values", [])
            for ts, val in values:
                ts_float = float(ts)
                if ts_float not in records:
                    records[ts_float] = {}
                try:
                    records[ts_float][name] = float(val)
                except (ValueError, TypeError):
                    pass

        if not records:
            return DetectionResult(
                has_anomaly=False,
                changepoint_index=None,
                total_windows=0,
                execution_time_seconds=0.0,
            )

        df = pd.DataFrame.from_dict(records, orient="index").sort_index()
        timestamps = [str(ts) for ts in df.index]

        result = self.detect_dataframe(df, config=config, timestamps=timestamps)
        result.metadata["series_descriptors"] = series_descriptors
        return result

    def detect_series_dict(
        self,
        series: Dict[str, List[float]],
        config: Optional[FCADLConfig] = None,
    ) -> DetectionResult:
        """Run FC-ADL detection on a dictionary of metric name -> value list."""
        df = pd.DataFrame(series)
        return self.detect_dataframe(df, config=config)



class StaticSigmaRuleDetector:
    """Baseline: one fixed Prometheus-style deviation rule per series, no clustering or learning.

    Per series: ``abs(x - avg_over_time(x[ref])) > sigma * stddev_over_time(x[ref])`` held for
    ``for_samples`` consecutive scrapes, with the first half of the window as reference.
    """

    def __init__(self, sigma: float = 3.0, for_samples: int = 2) -> None:
        self.sigma = sigma
        self.for_samples = for_samples

    def detect(self, frame: pd.DataFrame) -> DetectionResult:
        started = time.perf_counter()
        numeric = frame.select_dtypes(include=[np.number])
        split = len(numeric) // 2
        reference, window = numeric.iloc[:split], numeric.iloc[split:]
        breach = ((window - reference.mean()).abs() > self.sigma * reference.std(ddof=0)).astype(int)
        sustained = breach.rolling(self.for_samples).sum() >= self.for_samples
        fired = [str(column) for column in numeric.columns if bool(sustained[column].any())]
        return DetectionResult(
            has_anomaly=bool(fired),
            execution_time_seconds=time.perf_counter() - started,
            top_anomalous_services=fired,
            metadata={"rule_type": "static_sigma", "sigma": self.sigma, "for_samples": self.for_samples},
        )
