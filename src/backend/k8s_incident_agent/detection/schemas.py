"""Schemas and data models for FC-ADL anomaly detection."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class FCADLConfig(BaseModel):
    """Configuration for FC-ADL (Functional Connectivity Anomaly Detection and Localisation)."""

    window_size: int = Field(default=360, description="Size of sliding window (time steps)")
    step: int = Field(default=1, description="Step size for sliding window")
    threshold: float = Field(default=0.1, description="Correlation threshold for filtering weak edges")
    window_shape: str = Field(default="tapered", description="Window weighting shape: 'tapered' or 'square'")
    corr_method: str = Field(default="pearsons", description="Correlation method: 'pearsons' or 'spearmans'")
    affinity_eps: float = Field(default=0.01, description="Epsilon parameter for resolvent affinity matrix")
    min_cluster_size: Optional[int] = Field(default=None, description="Minimum cluster size for HDBSCAN")
    min_samples: int = Field(default=5, description="Min samples parameter for HDBSCAN")
    diff_threshold: float = Field(default=1e-3, description="Threshold for zeroing out small noise after diff")
    top_k: int = Field(default=5, description="Number of top anomalous components to report during localization")


@dataclass
class DetectionResult:
    """Result of FC-ADL anomaly detection."""

    has_anomaly: bool
    changepoint_index: Optional[int] = None
    changepoint_timestamp: Optional[str] = None
    labels: List[int] = field(default_factory=list)
    anomaly_sequence: List[int] = field(default_factory=list)
    total_windows: int = 0
    execution_time_seconds: float = 0.0
    top_anomalous_services: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "has_anomaly": self.has_anomaly,
            "changepoint_index": self.changepoint_index,
            "changepoint_timestamp": self.changepoint_timestamp,
            "labels": self.labels,
            "anomaly_sequence": self.anomaly_sequence,
            "total_windows": self.total_windows,
            "execution_time_seconds": round(self.execution_time_seconds, 4),
            "top_anomalous_services": self.top_anomalous_services,
            "metadata": self.metadata,
        }
