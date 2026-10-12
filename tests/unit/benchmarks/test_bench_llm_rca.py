import pytest

from aiops_its.benchmarks.its.catalog import load_benchmark_config, named_cases
from aiops_its.benchmarks.its.llm_rca import LlmRca, LlmRcaError
from aiops_its.benchmarks.its.models import AIOPS, AIOPS_LLM, FiredAlert
from aiops_its.benchmarks.its.offline import OfflineDriver
from aiops_its.benchmarks.its.series import SeriesStore
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.rca.schemas import RcaAnalysisResult

ANSWER = {
    "summary": "Tủ CB-01 mất điện lưới, UPS cạn; CAM-01 và CAM-02 chỉ là triệu chứng.",
    "overall_confidence": 0.9,
    "root_causes": [
        {
            "rank": 1,
            "title": "Mất nguồn lưới tủ CB-01",
            "explanation": "SW-01 mất nguồn theo tủ.",
            "confidence": 0.9,
            "evidence_ids": ["ev-topology-nga-tu-so-CB-01"],
            "causal_chain": [{"from_node": "CB-01", "to_node": "SW-01", "mechanism": "UPS cạn", "evidence_ids": []}],
        }
    ],
}


class MeteredFake:
    def __init__(self, on_usage, answer=ANSWER):
        self.on_usage = on_usage
        self.answer = answer

    async def analyze(self, alert, bundle, feedback=None):
        self.on_usage("fake/model", 900, 150, 0.4)
        if self.answer is None:
            raise RuntimeError("gateway 503")
        return RcaAnalysisResult.model_validate(self.answer)


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile='small')


def rca(answer=ANSWER):
    return LlmRca(model="fake/model", provider_factory=lambda on_usage: MeteredFake(on_usage, answer))


async def test_analyse_ranks_nodes_by_mention(topology):
    alert = FiredAlert("a1", "ITSCabinetPowerFailure", {"cabinet_id": "CB-01", "site": "nga-tu-so", "domain": "its",
                                                         "service": "CB-01", "severity": "critical"},
                       "CB-01", "nga-tu-so", 0.0, 15.0)
    ranking, usage = await rca().analyse(alert, SeriesStore(), topology)
    assert ranking[:2] == ("CB-01", "SW-01")
    assert (usage.input_tokens, usage.output_tokens, usage.calls) == (900, 150, 1)
    assert usage.latency_s > 0


async def test_provider_failure_raises(topology):
    alert = FiredAlert("a1", "ITSCameraOffline", {"device_id": "CAM-01", "site": "nga-tu-so"}, "CAM-01", "nga-tu-so", 0, 30)
    with pytest.raises(LlmRcaError):
        await rca(answer=None).analyse(alert, SeriesStore(), topology)


async def test_offline_driver_adds_llm_verdict(topology):
    config = load_benchmark_config()
    case = next(c for c in named_cases(config, topology) if c.case_id == "power_fail")
    run = await OfflineDriver(config, topology=topology, llm=rca()).run_case(case)
    assert run.status == "valid"
    assert run.verdicts[AIOPS_LLM].ranking["nga-tu-so"][0] == "CB-01"
    assert run.verdicts[AIOPS_LLM].notifications == run.verdicts[AIOPS].notifications
    assert run.llm.calls == 1 and run.llm.model == "fake/model"


async def test_offline_driver_marks_llm_failure_invalid(topology):
    config = load_benchmark_config()
    case = next(c for c in named_cases(config, topology) if c.case_id == "camera_fail")
    run = await OfflineDriver(config, topology=topology, llm=rca(answer=None)).run_case(case)
    assert run.status == "invalid" and run.reason.startswith("llm:")
