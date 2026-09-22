"""FC-ADL Anomaly Detection and Localisation module for AIOps-ITS."""

from aiops_its.detection.fc_adl import (
    compute_affinity_matrix,
    detect_fcadl,
    localize_root_causes,
    rolling_window,
    weightedcorrs,
    win_shape,
)
from aiops_its.detection.schemas import DetectionResult, FCADLConfig
from aiops_its.detection.service import FCADLDetector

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
