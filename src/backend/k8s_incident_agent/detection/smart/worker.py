"""Smart alerting worker orchestrator (Task 8).

Wires together every previous task into one tick loop, run continuously by
``apps/smart_alert_worker.py``:

    due claims (repository) -> read inputs (Task 2's reader) -> evaluate
    (Task 6's ``SmartDetectionService``) -> transition (Task 6's
    ``lifecycle``) -> commit (Task 7's repository) -> only then publish to
    the exporter (Task 8's ``SmartDecisionCollector``).

Every collaborator (reader/detector/repository/exporter/clock) is injected
through the constructor so this module never touches a real Prometheus or
Postgres connection directly -- that is exactly what lets
``tests/unit/detection/smart/test_worker.py`` exercise the whole orchestration
with fakes and a controllable clock, no ``time.sleep``, no real I/O.

Isolation is monitor- and series-scoped: one monitor's bad config, one
series' lost claim/lease, or one query timeout is caught, classified into a
bounded-cardinality reason string (never a raw exception string -- see
``_classify``) and recorded on the returned ``TickReport``; every other
monitor/series in the same tick still gets evaluated.

The claim -> evaluate -> commit sequence is intentionally short (no
mid-evaluation lease renewal): ``asyncio.to_thread`` keeps the metrics HTTP
server responsive while a monitor's statistical fitting runs, but the lease
itself is only ever extended by acquiring a *fresh* claim for the next tick,
never by blindly renewing past whatever token ``commit_evaluation`` already
fences on.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Protocol

import yaml

from k8s_incident_agent.detection.smart.config import AnomalySpec, ForecastSpec, OutlierSpec, parse_monitor
from k8s_incident_agent.detection.smart.exporter import SmartAlarmView, SmartDecisionCollector
from k8s_incident_agent.detection.smart.lifecycle import advance_alarm, new_alarm, retire_disabled
from k8s_incident_agent.detection.smart.models import (
    AlarmPhase,
    AlarmState,
    DataStatus,
    EvaluationContext,
    EvaluationResult,
    Series,
)
from k8s_incident_agent.detection.smart.repository import (
    DEFAULT_CLAIM_LEASE_SECONDS,
    Claim,
    CommittedDecision,
    MonitorIdentity,
)
from k8s_incident_agent.detection.smart.series import EntityBindingError, SeriesBudgetExceeded, SeriesValidationError, entity_label_kind
from k8s_incident_agent.detection.smart.service import derive_observation_id
from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.detection.smart.worker")

MonitorSpec = AnomalySpec | ForecastSpec | OutlierSpec

__all__ = [
    "SmartAlertWorker",
    "TickReport",
    "MonitorFailure",
    "MonitorLoadFailure",
    "LostClaimError",
    "load_monitors_isolating_failures",
    "DEFAULT_TRAINING_WINDOW_SECONDS",
    "DEFAULT_DIAGNOSTIC_SNAPSHOT_SECONDS",
]

#: Lookback for EvaluationContext.training_cutoff when no explicit window is
#: given; real cutoff semantics (per-monitor retention) live in the
#: algorithm modules themselves -- this is just how far back a *tick's*
#: context looks by default.
DEFAULT_TRAINING_WINDOW_SECONDS = 300.0

#: Cadence for Task 7's periodic diagnostic snapshot, independent of
#: whatever a monitor's own evaluation_interval_seconds is.
DEFAULT_DIAGNOSTIC_SNAPSHOT_SECONDS = 300.0


class SeriesReader(Protocol):
    async def read(self, spec: MonitorSpec, ctx: EvaluationContext) -> tuple[Series, ...]: ...


class Detector(Protocol):
    def evaluate(
        self, spec: MonitorSpec, series: tuple[Series, ...], ctx: EvaluationContext
    ) -> tuple[EvaluationResult, ...]: ...


class Repository(Protocol):
    async def claim(
        self, key: MonitorIdentity, worker_id: str, now: datetime, lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS
    ) -> Optional[Claim]: ...

    async def commit_evaluation(
        self,
        claim: Claim,
        state: AlarmState,
        result: EvaluationResult,
        now: datetime,
        *,
        periodic_snapshot: bool = False,
    ) -> Optional[CommittedDecision]: ...

    async def load_exportable(self, now: datetime) -> tuple[CommittedDecision, ...]: ...


class LostClaimError(RuntimeError):
    """A claim could not be acquired, or was lost before ``commit_evaluation``.

    Raised only internally within one (monitor, entity) evaluation; always
    caught by the tick loop and recorded as a benign/expected contention
    failure -- it must never flip worker-level readiness false the way a
    genuine database-unreachable error does.
    """


@dataclass(frozen=True, slots=True)
class MonitorLoadFailure:
    """One monitor config entry that failed to parse at (re)load time."""

    identifier: str
    reason: str


@dataclass(frozen=True, slots=True)
class MonitorFailure:
    """One (monitor[, entity]) failure recorded during a tick.

    ``reason`` is always a bounded-cardinality ``"<subsystem>: <kind>"``
    string (see ``_classify``) -- never a raw exception message/stack
    trace, which could otherwise leak secrets or blow up metric/label
    cardinality if this were ever exported verbatim.
    """

    monitor_id: str
    entity_id: Optional[str]
    reason: str


@dataclass(frozen=True, slots=True)
class TickReport:
    started_at: datetime
    completed_at: datetime
    evaluated: int
    committed: int
    failures: tuple[MonitorFailure, ...]
    ready: bool


def _classify(stage: str, exc: BaseException) -> str:
    """Map an exception to a short, label-safe ``"stage: reason"`` string."""

    if isinstance(exc, asyncio.TimeoutError):
        reason = "timeout"
    elif isinstance(exc, (SeriesBudgetExceeded, EntityBindingError, SeriesValidationError)):
        reason = "invalid_binding"
    elif isinstance(exc, (ConnectionError, OSError)):
        reason = "unreachable"
    else:
        reason = "error"
    return f"{stage}: {reason}"


def load_monitors_isolating_failures(
    path: "Path | str",
) -> tuple[tuple[MonitorSpec, ...], tuple[MonitorLoadFailure, ...]]:
    """Load every monitor in ``path``, isolating one bad entry from the rest.

    Unlike ``config.load_monitors`` (which raises on the *first* invalid
    entry, aborting the whole file), this is the worker's loader: an
    incomplete/broken monitor spec must never crash the whole worker --
    isolate it, record why, and keep loading everything else.
    """

    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    bodies = raw.get("monitors") if isinstance(raw, Mapping) else raw
    if not isinstance(bodies, list):
        raise ValueError(f"{path}: expected a top-level 'monitors' list")

    specs: list[MonitorSpec] = []
    failures: list[MonitorLoadFailure] = []
    seen_ids: set[str] = set()
    for index, body in enumerate(bodies):
        identifier = (
            str(body.get("monitor_id")) if isinstance(body, Mapping) and body.get("monitor_id") else f"<entry {index}>"
        )
        try:
            spec = parse_monitor(body)
        except Exception:
            logger.warning(f"smart alert worker: skipping invalid monitor config {identifier!r}")
            failures.append(MonitorLoadFailure(identifier, "config: invalid_spec"))
            continue
        if spec.monitor_id in seen_ids:
            failures.append(MonitorLoadFailure(spec.monitor_id, "config: duplicate_monitor_id"))
            continue
        seen_ids.add(spec.monitor_id)
        specs.append(spec)
    return tuple(specs), tuple(failures)


MonitorLoader = Callable[[], tuple[tuple[MonitorSpec, ...], tuple[MonitorLoadFailure, ...]]]


class SmartAlertWorker:
    """Orchestrates one claim -> read -> evaluate -> transition -> commit -> publish tick."""

    def __init__(
        self,
        *,
        reader: SeriesReader,
        detector: Detector,
        repository: Repository,
        exporter: SmartDecisionCollector,
        monitors: Sequence[MonitorSpec] = (),
        monitor_load_failures: Sequence[MonitorLoadFailure] = (),
        monitor_loader: Optional[MonitorLoader] = None,
        worker_id: Optional[str] = None,
        clock: Optional[Callable[[], datetime]] = None,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
        training_window_seconds: float = DEFAULT_TRAINING_WINDOW_SECONDS,
        diagnostic_snapshot_seconds: float = DEFAULT_DIAGNOSTIC_SNAPSHOT_SECONDS,
    ) -> None:
        self._reader = reader
        self._detector = detector
        self._repository = repository
        self._exporter = exporter
        self._monitor_loader = monitor_loader
        self._monitors: dict[str, MonitorSpec] = {spec.monitor_id: spec for spec in monitors if spec.enabled}
        self.monitor_load_failures: tuple[MonitorLoadFailure, ...] = tuple(monitor_load_failures)

        self.worker_id = worker_id or f"smart-alert-{uuid.uuid4().hex[:8]}"
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.lease_seconds = lease_seconds
        self.training_window_seconds = training_window_seconds
        self.diagnostic_snapshot_seconds = diagnostic_snapshot_seconds

        # In-memory cache of the last known durable state per identity. Used
        # only to scope a config-reload retirement sweep to identities this
        # worker process has actually observed -- never invented out of
        # thin air, and never a substitute for the repository's own durable
        # state.
        self._known: dict[MonitorIdentity, AlarmState] = {}
        self._last_diagnostic_snapshot_at: dict[MonitorIdentity, float] = {}

        self.ready = False
        self.last_tick_completed_at: Optional[datetime] = None
        self._stopping = False

    @classmethod
    def from_config(cls, monitors_path: "Path | str", **kwargs: object) -> "SmartAlertWorker":
        path = Path(monitors_path)

        def _loader() -> tuple[tuple[MonitorSpec, ...], tuple[MonitorLoadFailure, ...]]:
            return load_monitors_isolating_failures(path)

        specs, failures = _loader()
        return cls(monitors=specs, monitor_load_failures=failures, monitor_loader=_loader, **kwargs)  # type: ignore[arg-type]

    # ------------------------------------------------------------------
    # clock
    # ------------------------------------------------------------------

    def now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    # ------------------------------------------------------------------
    # startup hydration
    # ------------------------------------------------------------------

    async def hydrate(self) -> bool:
        """Load already-committed actionable alarms before declaring readiness.

        A stale raw-data alarm must remain visibly active while the worker
        is alive but inputs are stale/warming -- this is what makes that
        true even in the window between process start and the first
        completed tick.
        """

        now = self.now()
        try:
            decisions = await self._repository.load_exportable(now)
        except Exception as exc:
            logger.warning(f"smart alert worker: hydrate failed ({_classify('postgres', exc)})")
            self.ready = False
            self._exporter.set_ready(False)
            return False

        views = [self._view(decision.identity, decision.state, decision.result) for decision in decisions]
        self._exporter.update(views)
        for decision in decisions:
            self._known[decision.identity] = decision.state

        self.ready = True
        self._exporter.set_ready(True)
        return True

    # ------------------------------------------------------------------
    # view construction
    # ------------------------------------------------------------------

    def _view(
        self,
        identity: MonitorIdentity,
        state: AlarmState,
        result: EvaluationResult,
        *,
        site: str = "",
    ) -> SmartAlarmView:
        spec = self._monitors.get(identity.monitor_id)
        scope_type = ""
        if spec is not None:
            try:
                scope_type = entity_label_kind(spec.entity_label)
            except EntityBindingError:
                scope_type = ""
        signal_family = getattr(spec, "metric_family", None) or scope_type or "device_health"
        # No dedicated service-catalog lookup is wired at this layer yet
        # (SERVICE_CATALOG_PATH/SIGNAL_FAMILIES_PATH integration is Task 9's
        # bridge work); application_id is the best stable stand-in today.
        service = identity.application_id
        owns_action = bool(spec is not None and spec.enabled and spec.mode == "alert")
        return SmartAlarmView(
            identity=identity,
            state=state,
            result=result,
            site=site,
            scope_type=scope_type,
            service=service,
            signal_family=str(signal_family),
            owns_action=owns_action,
        )

    # ------------------------------------------------------------------
    # tick
    # ------------------------------------------------------------------

    async def tick(self, now: Optional[datetime] = None) -> TickReport:
        started_at = now if now is not None else self.now()
        failures: list[MonitorFailure] = []
        evaluated = 0
        committed = 0
        db_ok = True

        if self._monitor_loader is not None:
            try:
                specs, load_failures = self._monitor_loader()
            except Exception as exc:
                logger.warning(f"smart alert worker: monitor config reload failed: {type(exc).__name__}")
                specs, load_failures = tuple(self._monitors.values()), self.monitor_load_failures
            await self._apply_reload(specs, load_failures, started_at)

        for spec in list(self._monitors.values()):
            ctx = EvaluationContext(
                evaluated_at=started_at.timestamp(),
                training_cutoff=started_at.timestamp() - self.training_window_seconds,
            )
            try:
                series_tuple = await self._reader.read(spec, ctx)
            except Exception as exc:
                failures.append(MonitorFailure(spec.monitor_id, None, _classify("prometheus", exc)))
                continue

            evaluated += 1
            if not series_tuple:
                continue

            try:
                # Statistical fitting (Huber regression, hindcast loops) is
                # CPU-bound; running it off the event loop keeps the
                # metrics HTTP server responsive mid-tick.
                results = await asyncio.to_thread(self._detector.evaluate, spec, series_tuple, ctx)
            except Exception as exc:
                failures.append(MonitorFailure(spec.monitor_id, None, _classify("detector", exc)))
                continue

            for series_item, result in zip(series_tuple, results):
                entity_id = series_item.key.entity_id
                try:
                    view = await self._commit_one(spec, series_item, result, started_at)
                except LostClaimError as exc:
                    # Expected under contention (another worker/instance
                    # mid-overlap) -- never a readiness signal.
                    failures.append(MonitorFailure(spec.monitor_id, entity_id, str(exc)))
                    continue
                except Exception as exc:
                    db_ok = False
                    failures.append(MonitorFailure(spec.monitor_id, entity_id, _classify("postgres", exc)))
                    continue

                if view is not None:
                    committed += 1
                    self._exporter.update([view])

        completed_at = self.now()
        self.last_tick_completed_at = completed_at
        self._exporter.set_last_tick_completed(completed_at.timestamp())
        self.ready = db_ok
        self._exporter.set_ready(db_ok)

        return TickReport(
            started_at=started_at,
            completed_at=completed_at,
            evaluated=evaluated,
            committed=committed,
            failures=tuple(failures),
            ready=db_ok,
        )

    async def _commit_one(
        self,
        spec: MonitorSpec,
        series_item: Series,
        result: EvaluationResult,
        now: datetime,
    ) -> Optional[SmartAlarmView]:
        identity = MonitorIdentity.from_key(result.key, spec.monitor_id)
        claim = await self._repository.claim(identity, self.worker_id, now, lease_seconds=self.lease_seconds)
        if claim is None:
            raise LostClaimError("postgres: lease_held_by_other")

        if claim.state is None:
            state = new_alarm(result, spec.mode)
        else:
            observation_id = derive_observation_id(series_item)
            state = advance_alarm(
                claim.state,
                result,
                observation_id=observation_id,
                mode=spec.mode,
                persistence_evaluations=spec.persistence_evaluations,
                recovery_evaluations=spec.recovery_evaluations,
            )

        periodic = self._due_for_diagnostic_snapshot(identity, now)
        committed = await self._repository.commit_evaluation(claim, state, result, now, periodic_snapshot=periodic)
        if committed is None:
            raise LostClaimError("postgres: lease_expired_before_commit")

        self._known[identity] = committed.state
        if periodic:
            self._last_diagnostic_snapshot_at[identity] = now.timestamp()

        site = ""
        if series_item.metadata:
            site = str(series_item.metadata.get("site", ""))
        return self._view(committed.identity, committed.state, committed.result, site=site)

    def _due_for_diagnostic_snapshot(self, identity: MonitorIdentity, now: datetime) -> bool:
        last = self._last_diagnostic_snapshot_at.get(identity)
        if last is None:
            return True
        return (now.timestamp() - last) >= self.diagnostic_snapshot_seconds

    # ------------------------------------------------------------------
    # config reload / retirement
    # ------------------------------------------------------------------

    async def _apply_reload(
        self,
        specs: Sequence[MonitorSpec],
        load_failures: Sequence[MonitorLoadFailure],
        now: datetime,
    ) -> None:
        self.monitor_load_failures = tuple(load_failures)
        new_by_id = {spec.monitor_id: spec for spec in specs if spec.enabled}
        removed_ids = set(self._monitors) - set(new_by_id)
        for monitor_id in removed_ids:
            await self._retire_monitor(monitor_id, now)
        self._monitors = new_by_id

    async def _retire_monitor(self, monitor_id: str, now: datetime) -> None:
        """Retire every unresolved alarm this worker knows about for ``monitor_id``.

        A disabled/removed monitor must never silently drop an unresolved
        (PENDING/FIRING/RECOVERING) episode -- it becomes RETIRED_UNVERIFIED
        (Task 6's ``lifecycle.retire_disabled``), same as a config change
        caught mid-evaluation.
        """

        identities = [identity for identity in self._known if identity.monitor_id == monitor_id]
        for identity in identities:
            cached_state = self._known.get(identity)
            if cached_state is None or cached_state.phase not in (
                AlarmPhase.PENDING,
                AlarmPhase.FIRING,
                AlarmPhase.RECOVERING,
            ):
                continue
            try:
                claim = await self._repository.claim(identity, self.worker_id, now, lease_seconds=self.lease_seconds)
                if claim is None or claim.state is None:
                    continue
                retired_state = retire_disabled(claim.state, at=now.timestamp())
                synthetic_result = EvaluationResult(
                    key=claim.state.key,
                    monitor_id=monitor_id,
                    config_version=claim.state.config_version,
                    model_version="n/a",
                    evaluated_at=now.timestamp(),
                    data_status=DataStatus.ERROR,
                    anomalous=None,
                    reason="monitor_disabled_or_removed",
                    details={},
                )
                committed = await self._repository.commit_evaluation(claim, retired_state, synthetic_result, now)
                if committed is not None:
                    self._known[identity] = committed.state
                    self._exporter.update([self._view(committed.identity, committed.state, committed.result)])
            except Exception as exc:
                logger.warning(
                    f"smart alert worker: failed to retire monitor {monitor_id!r}: {_classify('postgres', exc)}"
                )

    # ------------------------------------------------------------------
    # run loop / shutdown
    # ------------------------------------------------------------------

    async def run_forever(self, tick_interval_seconds: float = 60.0) -> None:
        logger.info(f"smart alert worker {self.worker_id} starting")
        await self.hydrate()
        try:
            while not self._stopping:
                try:
                    report = await self.tick(self.now())
                    if report.failures:
                        logger.warning(
                            f"smart alert worker tick completed with {len(report.failures)} failure(s): "
                            f"{[f.reason for f in report.failures]}"
                        )
                except Exception:
                    logger.exception("smart alert worker: tick failed unexpectedly")
                    self.ready = False
                    self._exporter.set_ready(False)
                if self._stopping:
                    break
                await asyncio.sleep(tick_interval_seconds)
        except asyncio.CancelledError:
            logger.info(f"smart alert worker {self.worker_id} cancelled")
            raise
        finally:
            await self.stop()

    async def stop(self) -> None:
        """Graceful shutdown: stop claiming new work and mark the process unready."""

        self._stopping = True
        self.ready = False
        self._exporter.set_ready(False)
