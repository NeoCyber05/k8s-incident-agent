"""Unit tests for Task 8's SmartAlertWorker orchestration.

Every collaborator is a fake/spy injected through the constructor -- no real
Prometheus, no real Postgres, no ``time.sleep``; the clock is controlled by
passing an explicit ``now`` to ``tick()``/``hydrate()``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

import pytest

from k8s_incident_agent.detection.smart.exporter import SmartAlarmView
from k8s_incident_agent.detection.smart.lifecycle import new_alarm
from k8s_incident_agent.detection.smart.models import AlarmPhase
from k8s_incident_agent.detection.smart.repository import Claim, CommittedDecision, MonitorIdentity
from k8s_incident_agent.detection.smart.worker import (
    LostClaimError,
    MonitorLoadFailure,
    SmartAlertWorker,
    load_monitors_isolating_failures,
)
from tests.unit.detection.smart.helpers import monitor, ready_result, series

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)


def _spec(**overrides: object):
    return monitor("anomaly", **overrides)


def _identity(spec, entity_id: str = "CAM-01") -> MonitorIdentity:
    return MonitorIdentity(
        source_id=spec.source_id,
        segment=spec.segment,
        environment=spec.environment,
        application_id=spec.application_id,
        monitor_id=spec.monitor_id,
        entity_id=entity_id,
    )


# --- fakes ----------------------------------------------------------------


class FakeReader:
    def __init__(self, series_by_monitor: dict, *, raise_for: Optional[dict] = None):
        self._series_by_monitor = series_by_monitor
        self._raise_for = raise_for or {}
        self.calls: list[str] = []

    async def read(self, spec, ctx):
        self.calls.append(spec.monitor_id)
        if spec.monitor_id in self._raise_for:
            raise self._raise_for[spec.monitor_id]
        return self._series_by_monitor.get(spec.monitor_id, ())


class FakeDetector:
    def __init__(self, result_fn=None, *, raise_for: Optional[dict] = None):
        self._result_fn = result_fn or (lambda spec, one, ctx: ready_result(ctx.evaluated_at, False))
        self._raise_for = raise_for or {}

    def evaluate(self, spec, series_tuple, ctx):
        if spec.monitor_id in self._raise_for:
            raise self._raise_for[spec.monitor_id]
        return tuple(self._result_fn(spec, one, ctx) for one in series_tuple)


@dataclass
class FakeRepository:
    claim_state: object = None
    commit_result: object = "auto"
    claim_result: object = "auto"
    load_exportable_result: tuple = ()
    claim_calls: list = field(default_factory=list)
    commit_calls: list = field(default_factory=list)

    async def claim(self, key, worker_id, now, lease_seconds=120):
        self.claim_calls.append(key)
        if self.claim_result != "auto":
            if isinstance(self.claim_result, Exception):
                raise self.claim_result
            return self.claim_result
        return Claim(
            state_id=f"state-{key.entity_id}",
            identity=key,
            claim_token="tok-1",
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            state=self.claim_state,
            latest_evidence_ref=None,
            latest_evidence_evaluated_at=None,
            next_sequence=1,
        )

    async def commit_evaluation(self, claim, state, result, now, *, periodic_snapshot=False):
        self.commit_calls.append((claim, state, result))
        if self.commit_result != "auto":
            if isinstance(self.commit_result, Exception):
                raise self.commit_result
            return self.commit_result
        return CommittedDecision(
            identity=claim.identity,
            state=state,
            result=result,
            evidence_ref=None,
            latest_evidence_ref=None,
            latest_evidence_evaluated_at=None,
        )

    async def load_exportable(self, now):
        return self.load_exportable_result


class SpyExporter:
    def __init__(self, initial=()):
        self.decisions: list[SmartAlarmView] = list(initial)
        self.ready_history: list[bool] = []
        self.tick_history: list[float] = []

    def update(self, decisions):
        for view in decisions:
            self.decisions.append(view)

    def set_ready(self, ready):
        self.ready_history.append(ready)

    def set_last_tick_completed(self, ts):
        self.tick_history.append(ts)


# --- worker_env fixture -----------------------------------------------------


@pytest.fixture
def worker_env():
    def _make(*, commit_result="auto", claim_result="auto"):
        spec = _spec()
        identity = _identity(spec)
        initial_state = new_alarm(ready_result(NOW.timestamp() - 600, False), spec.mode)
        initial_result = ready_result(NOW.timestamp() - 600, False)
        initial_view = SmartAlarmView(identity=identity, state=initial_state, result=initial_result)
        exporter = SpyExporter(initial=[initial_view])

        input_series = (series([4000, 4100, 4200], start=NOW.timestamp() - 120, step=60),)
        reader = FakeReader({spec.monitor_id: input_series})
        detector = FakeDetector()
        repository = FakeRepository(claim_state=initial_state, commit_result=commit_result, claim_result=claim_result)

        worker = SmartAlertWorker(
            reader=reader,
            detector=detector,
            repository=repository,
            exporter=exporter,
            monitors=(spec,),
            worker_id="worker-test",
            clock=lambda: NOW,
        )
        return SimpleNamespace(
            worker=worker,
            now=NOW,
            exporter=exporter,
            initial_decisions=list(exporter.decisions),
            repository=repository,
            reader=reader,
            detector=detector,
            spec=spec,
        )

    return _make


# --- no publish before commit -----------------------------------------------


@pytest.mark.asyncio
async def test_no_publish_before_database_commit(worker_env):
    env = worker_env(commit_result=None)
    await env.worker.tick(env.now)
    assert env.exporter.decisions == env.initial_decisions


@pytest.mark.asyncio
async def test_successful_commit_publishes_to_exporter(worker_env):
    env = worker_env()
    report = await env.worker.tick(env.now)
    assert report.committed == 1
    assert len(env.exporter.decisions) == len(env.initial_decisions) + 1


# --- lost claim --------------------------------------------------------------


@pytest.mark.asyncio
async def test_lost_claim_recorded_as_failure_without_crashing(worker_env):
    env = worker_env(claim_result=None)
    report = await env.worker.tick(env.now)
    assert report.committed == 0
    assert len(report.failures) == 1
    assert "postgres" in report.failures[0].reason
    # Lost claims are expected contention, not a readiness signal.
    assert report.ready is True


@pytest.mark.asyncio
async def test_lease_lost_before_commit_recorded_as_failure(worker_env):
    env = worker_env(commit_result=None)
    report = await env.worker.tick(env.now)
    assert report.committed == 0
    assert len(report.failures) == 1
    assert report.ready is True


# --- query/db timeout handling -----------------------------------------------


@pytest.mark.asyncio
async def test_prometheus_timeout_isolated_per_monitor(worker_env):
    env = worker_env()
    other_spec = _spec(monitor_id="other-monitor")
    env.worker._monitors[other_spec.monitor_id] = other_spec
    env.reader._raise_for[env.spec.monitor_id] = asyncio.TimeoutError()
    env.reader._series_by_monitor[other_spec.monitor_id] = (
        series([4000, 4100], start=env.now.timestamp() - 60, step=60),
    )

    report = await env.worker.tick(env.now)

    assert any(f.monitor_id == env.spec.monitor_id and "prometheus: timeout" in f.reason for f in report.failures)
    # The other, healthy monitor still got evaluated and committed.
    assert report.committed == 1


@pytest.mark.asyncio
async def test_database_error_during_commit_flips_readiness(worker_env):
    env = worker_env(commit_result=RuntimeError("db exploded"))
    report = await env.worker.tick(env.now)
    assert report.ready is False
    assert env.worker.ready is False
    # Never leak the raw exception string into the recorded reason.
    assert "db exploded" not in report.failures[0].reason
    assert report.failures[0].reason == "postgres: error"


# --- startup hydration --------------------------------------------------------


@pytest.mark.asyncio
async def test_startup_hydration_seeds_exporter_before_readiness(worker_env):
    env = worker_env()
    hydrated_identity = _identity(env.spec, entity_id="CAM-99")
    hydrated_result = ready_result(env.now.timestamp(), True)
    hydrated_state = new_alarm(hydrated_result, "alert")
    hydrated_decision = CommittedDecision(
        identity=hydrated_identity,
        state=hydrated_state,
        result=hydrated_result,
        evidence_ref=None,
        latest_evidence_ref=None,
        latest_evidence_evaluated_at=None,
    )
    env.repository.load_exportable_result = (hydrated_decision,)
    env.exporter.decisions.clear()

    ok = await env.worker.hydrate()

    assert ok is True
    assert env.worker.ready is True
    assert any(view.identity == hydrated_identity for view in env.exporter.decisions)
    assert env.exporter.ready_history[-1] is True


@pytest.mark.asyncio
async def test_hydration_failure_marks_not_ready_without_crashing(worker_env):
    env = worker_env()

    async def _boom(now):
        raise ConnectionError("db down")

    env.repository.load_exportable = _boom  # type: ignore[assignment]

    ok = await env.worker.hydrate()

    assert ok is False
    assert env.worker.ready is False
    assert env.exporter.ready_history[-1] is False


# --- incomplete/broken model isolation ---------------------------------------


def test_broken_monitor_entry_is_isolated_at_load_time(tmp_path):
    import yaml

    from tests.unit.detection.smart.helpers import _FIXTURES_DIR

    good_body = yaml.safe_load((_FIXTURES_DIR / "anomaly.yaml").read_text(encoding="utf-8"))
    bad_body = {"kind": "anomaly", "monitor_id": "broken-monitor"}  # missing required fields

    doc_path = tmp_path / "monitors.yaml"
    doc_path.write_text(yaml.safe_dump({"monitors": [bad_body, good_body]}), encoding="utf-8")

    specs, failures = load_monitors_isolating_failures(doc_path)

    assert len(specs) == 1
    assert specs[0].monitor_id == good_body["monitor_id"]
    assert len(failures) == 1
    assert failures[0].identifier == "broken-monitor"
    assert failures[0].reason == "config: invalid_spec"


@pytest.mark.asyncio
async def test_config_reload_picks_up_isolated_failures_without_crashing(worker_env):
    env = worker_env()
    calls = {"n": 0}

    def _loader():
        calls["n"] += 1
        return (env.spec,), (MonitorLoadFailure("bad-monitor", "config: invalid_spec"),)

    env.worker._monitor_loader = _loader

    report = await env.worker.tick(env.now)

    assert calls["n"] == 1
    assert env.worker.monitor_load_failures == (MonitorLoadFailure("bad-monitor", "config: invalid_spec"),)
    assert report.committed == 1


# --- config reload / retirement semantics ------------------------------------


@pytest.mark.asyncio
async def test_config_reload_retires_removed_monitor(worker_env):
    env = worker_env()
    # Seed an in-memory "known" unresolved alarm for this monitor, as if an
    # earlier tick had already evaluated it.
    pending_result = ready_result(env.now.timestamp() - 60, True)
    pending_state = new_alarm(pending_result, env.spec.mode)  # anomalous_streak=1 -> PENDING
    identity = _identity(env.spec)
    env.worker._known[identity] = pending_state
    env.repository.claim_state = pending_state

    # Next reload no longer declares this monitor at all.
    env.worker._monitor_loader = lambda: ((), ())

    await env.worker.tick(env.now)

    # The retirement commit must have gone through the repository.
    assert any(call_state.phase == AlarmPhase.RETIRED_UNVERIFIED for _, call_state, _ in env.repository.commit_calls)
    retired_views = [view for view in env.exporter.decisions if view.identity == identity]
    assert retired_views
    assert retired_views[-1].state.phase == AlarmPhase.RETIRED_UNVERIFIED


# --- source registry / client factory failure --------------------------------


@pytest.mark.asyncio
async def test_source_registry_failure_isolated_from_other_monitors(worker_env):
    env = worker_env()
    other_spec = _spec(monitor_id="other-monitor-2")
    env.worker._monitors[other_spec.monitor_id] = other_spec
    env.reader._raise_for[env.spec.monitor_id] = KeyError("telemetry source not found")
    env.reader._series_by_monitor[other_spec.monitor_id] = (
        series([1, 2], start=env.now.timestamp() - 60, step=60),
    )

    report = await env.worker.tick(env.now)

    assert any(f.monitor_id == env.spec.monitor_id for f in report.failures)
    assert report.committed == 1


# --- graceful shutdown --------------------------------------------------------


@pytest.mark.asyncio
async def test_stop_marks_worker_not_ready(worker_env):
    env = worker_env()
    await env.worker.tick(env.now)
    assert env.worker.ready is True

    await env.worker.stop()

    assert env.worker.ready is False
    assert env.exporter.ready_history[-1] is False


@pytest.mark.asyncio
async def test_run_forever_stops_cleanly_when_cancelled(worker_env):
    env = worker_env()

    task = asyncio.create_task(env.worker.run_forever(tick_interval_seconds=0.01))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert env.worker.ready is False
