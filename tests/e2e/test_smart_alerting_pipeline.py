"""Task 12 end-to-end tests for ITS smart alerting.

Two tiers, not to be confused with each other:

- ``test_*_fixture_pipeline`` (always runs, no infra): drives the full
  synthetic replay pipeline -- real Task 3/4/5 algorithms, real Task 6
  lifecycle, the Task 12 replay harness, and a Task 12 report build -- all
  in-process. This is still *algorithm replay evidence* per the design
  doc's framing, not a claim that the real worker/Prometheus/Alertmanager/
  Postgres/Telegram pipeline was exercised.
- ``test_live_acceptance_against_running_stack`` (skipped by default):
  requires a genuinely running docker compose stack and
  ``ITS_SMART_ALERTING_E2E=1`` plus the ``ITS_BENCH_*`` URL env vars. This
  repo's sandboxed dev environment does not have that stack running
  (checked via ``docker ps`` while writing this suite), so this test is
  expected to SKIP here -- that is reported honestly, not worked around.
"""

from __future__ import annotations

import os

import pytest

from k8s_incident_agent.benchmarks.its.smart_alerting.replay import default_cases, replay_case, replay_worker_restart
from k8s_incident_agent.benchmarks.its.smart_alerting.report import build_report


def test_fixture_pipeline_builds_a_full_replay_report():
    seed = 23
    cases = default_cases(seed)
    results = [replay_case(case, detector, "replay", seed) for case in cases for detector in ("smart", "static")]
    report = build_report(results, cases, mode="replay", seeds=[seed], config_path=None)

    assert report["metadata"]["evidence_level"].startswith("algorithm replay evidence")
    assert "by_detector" in report["summary"]
    assert set(report["summary"]["by_detector"]) == {"smart", "static"}
    for result in results:
        assert result.synthetic is True


def test_fixture_pipeline_worker_restart_scenario_is_pure_and_synthetic():
    result = replay_worker_restart()
    assert result.phase_before_gap == "firing"
    assert result.closed_during_gap is False
    assert result.closed_on_stale_resume_alone is False
    assert result.synthetic is True


@pytest.mark.skipif(
    os.getenv("ITS_SMART_ALERTING_E2E") != "1",
    reason=(
        "Requires a running docker compose stack (worker, Prometheus, Alertmanager, Postgres, "
        "simulator) plus ITS_BENCH_* URL env vars. Set ITS_SMART_ALERTING_E2E=1 to enable. "
        "NOT available in this sandboxed environment (docker ps showed no matching stack when "
        "Task 12 was authored) -- this is reported as not-executed, not worked around."
    ),
)
def test_live_acceptance_against_running_stack():
    pytest.fail(
        "This test intentionally has no fallback implementation: true live acceptance belongs to "
        "scripts/accept-its-smart-alerting.ps1 against a real stack, never a fabricated webhook/"
        "payload substitute. If you are seeing this failure, ITS_SMART_ALERTING_E2E=1 was set "
        "without wiring a real stack driver here -- do not implement a shortcut."
    )
