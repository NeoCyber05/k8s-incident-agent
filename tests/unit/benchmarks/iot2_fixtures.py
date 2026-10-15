"""Small hand-built iot2 cases over the small topology profile."""

from aiops_its.benchmarks.its.models import BenchmarkCase, ExpectedMitigation, ExpectedRoot
from aiops_its.its.simulator.scenarios import ScenarioStep
from aiops_its.its.topology import Topology

CAM = "CAM-02"
NEIGHBOUR = "CAM-01"


def camera_hang_case(topology: Topology) -> BenchmarkCase:
    return BenchmarkCase(
        "iot2/test/cam", "camera PoE hang", "generated", "device", "medium",
        (ScenarioStep(0.0, "device_fail", CAM, {"mode": "poe_hang"}),),
        roots=(ExpectedRoot(CAM, frozenset({"ITSCameraOffline"}), topology.site_of(CAM),
                            layer="device_hardware", fault_type="HardwareFreeze"),),
        horizon_s=400, min_duration_s=400, seed=11, family="rtsp_hang_ping_ok",
        mitigation=ExpectedMitigation("reset_poe_port", CAM),
    )


def quiet_case() -> BenchmarkCase:
    return BenchmarkCase(
        "iot2/test/quiet", "quiet", "generated", "negative", "easy", (),
        negative_control=True, observation_kind="normal", horizon_s=300, seed=12,
        family="normal_daynight",
    )
