"""FC-ADL Anomaly Detection and Localisation module for K8s Incident Agent."""

from k8s_incident_agent.detection.fc_adl import (
    compute_affinity_matrix,
    detect_fcadl,
    localize_root_causes,
    rolling_window,
    weightedcorrs,
    win_shape,
)
from k8s_incident_agent.detection.schemas import DetectionResult, FCADLConfig
from k8s_incident_agent.detection.service import FCADLDetector

__all__ = [
    "FCADLConfig",
    "DetectionResult",
    "FCADLDetector",
    "detect_fcadl",
    "rolling_window",
    "compute_affinity_matrix",
    "weightedcorrs",
    "win_shape",
    "localize_root_causes",
]
