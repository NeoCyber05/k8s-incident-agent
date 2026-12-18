import sys

import pytest

from k8s_incident_agent.agent.benchmark.runner import run_problem


class RecordingRuntime:
    def __init__(self) -> None:
        self.request = None
        self.recovered_run_id = None

    async def start_experiment(self, request):
        self.request = request
        return {"phase": "FAULT_ACTIVE"}

    async def recover_experiment(self, lab_run_id):
        self.recovered_run_id = lab_run_id
        return {"phase": "RECOVERED"}


@pytest.mark.asyncio
async def test_run_problem_uses_runtime_client_request_contract(monkeypatch) -> None:
    runtime = RecordingRuntime()
    monkeypatch.setitem(sys.modules, "aiopslab.orchestrator", None)

    await run_problem(
        "misconfig_app_hotel_res-detection-1",
        stub=True,
        runtime=runtime,
        lab_run_id="bench-contract",
    )

    assert runtime.request == {
        "lab_run_id": "bench-contract",
        "problem_id": "misconfig_app_hotel_res-detection-1",
        "application_id": "hotel-reservation",
        "target_generation": "gen-1",
    }
    assert runtime.recovered_run_id == "bench-contract"
