import os
import time

import pytest

from aiops_its.benchmarks.its.catalog import load_benchmark_config, named_cases, select_cases
from aiops_its.benchmarks.its.generator import generate_cases
from aiops_its.benchmarks.its.metrics import aggregate, topk
from aiops_its.benchmarks.its.models import AIOPS, BASELINE, RULE_BASED
from aiops_its.benchmarks.its.offline import OfflineDriver
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile='small')


@pytest.fixture(scope="module")
def config():
    return load_benchmark_config()


@pytest.fixture(scope="module")
def named(config, topology):
    return {case.case_id: case for case in named_cases(config, topology)}


@pytest.fixture(scope="module")
def generated(config, topology):
    return {case.case_id: case for case in generate_cases(config, topology).cases}


def driver(config, topology):
    return OfflineDriver(config, topology=topology)


async def test_power_cascade(config, topology, named):
    run = await driver(config, topology).run_case(named["power_fail"])
    assert run.status == "valid"
    aiops, baseline = run.verdicts[AIOPS], run.verdicts[BASELINE]
    assert aiops.ranking["nga-tu-so"][0] == "CB-01"
    assert aiops.notifications == 1 and aiops.symptoms >= 2
    assert baseline.notifications >= 3
    assert 0 < aiops.detected_at - run.fault_at <= 60


async def test_camera_fail_is_remediated_and_verified(config, topology, named):
    run = await driver(config, topology).run_case(named["camera_fail"])
    outcome = run.remediation
    assert outcome.proposed and outcome.recovered and outcome.verdict_correct
    assert 0 <= outcome.verified_at - outcome.approved_at <= 45
    assert any("proposed=reset_poe_port" in line for line in outcome.evidence)


async def test_hardware_fault_is_not_reported_fixed(config, topology, generated):
    case = next(c for c in generated.values() if c.case_id.startswith("gen/device_hardware_fault/"))
    outcome = (await driver(config, topology).run_case(case)).remediation
    assert outcome.proposed and outcome.action == 'work_order'
    assert outcome.approved_at is None and outcome.recovered is None and outcome.verdict_correct is None


async def test_transient_blip_never_fires(config, topology, generated):
    case = next(c for c in generated.values() if c.case_id.startswith("gen/transient_blip/"))
    run = await driver(config, topology).run_case(case)
    assert run.alerts == [] and run.verdicts[AIOPS].incidents == 0


async def test_collector_stall(config, topology, named):
    run = await driver(config, topology).run_case(named["collector_down"])
    assert [alert.name for alert in run.alerts] == ["ITSCollectorDown"]
    assert all(verdict.incidents == 1 for verdict in run.verdicts.values())


async def test_same_site_independent_separates_systems(config, topology, generated):
    case = next(c for c in generated.values() if c.case_id.startswith("gen/same_site_independent/LTE-MD-01"))
    run = await driver(config, topology).run_case(case)
    device = case.roots[1].node
    assert device in run.verdicts[AIOPS].notified_nodes
    assert device not in run.verdicts[RULE_BASED].notified_nodes


async def test_repeats_change_noise_not_outcome(config, topology, named):
    runs = await driver(config, topology).run([named["uplink_cut"]], repeats=2)
    assert [run.repeat for run in runs] == [0, 1]
    assert all(run.verdicts[AIOPS].ranking["nga-tu-so"][0] == "FIBER-NTS-01" for run in runs)


async def test_smoke_suite_is_fast(config, topology):
    selection = select_cases(config, topology, "smoke")
    started = time.perf_counter()
    runs = await driver(config, topology).run(selection.cases, repeats=1)
    # More simulated assets mean more exported series; keep the original per-asset budget.
    assert time.perf_counter() - started < 10 * max(1, len(topology.devices()) / 40)
    assert all(run.status == "valid" for run in runs)


async def test_named_suite_quality_bar(config, topology):
    runs = await driver(config, topology).run(select_cases(config, topology, "named").cases, repeats=1)
    assert all(run.status == "valid" for run in runs), [(r.case.case_id, r.reason) for r in runs]
    for run in runs:
        assert run.verdicts[BASELINE].notifications >= run.verdicts[AIOPS].notifications, run.case.case_id
        if run.case.roots:
            assert topk(run.verdicts[AIOPS], run.case, 1) == 1.0, (run.case.case_id, run.verdicts[AIOPS].ranking)
    overall = aggregate(runs, [BASELINE, AIOPS], {})["overall"]
    assert overall[AIOPS]["noise_reduction"]["value"] > 0


@pytest.mark.skipif(not os.getenv("ITS_BENCH_FULL"), reason="set ITS_BENCH_FULL=1 to run the whole generated suite")
async def test_full_suite_completes(config, topology):
    runs = await driver(config, topology).run(select_cases(config, topology, "full").cases, repeats=1)
    assert not [run for run in runs if run.status == "invalid"]
