"""Pure durable alarm lifecycle state machine (Task 6).

This module owns persistence-streak counting and phase transitions on top of
the stateless per-tick verdicts produced by Tasks 3-5
(``seasonal.evaluate_anomaly`` / ``forecast.evaluate_forecast`` /
``outlier.evaluate_outliers``). Every function here is pure and
deterministic given its inputs -- no I/O, no wall-clock reads, no hidden
global state -- so Task 7 can call them inside a database transaction (with
lease fencing on ``AlarmState.revision``) and get byte-identical results on
retry.

Phase sequence (design doc section 8): ``NORMAL -> PENDING -> FIRING ->
RECOVERING -> NORMAL``, plus Task 6's ``RETIRED_UNVERIFIED`` side-branch for
an unresolved alarm whose monitor's config/mode changed or whose
monitor/entity was disabled/deleted (see ``AlarmPhase`` docstring).

Observation identity: ``observation_id`` must identify the underlying
*measurement* the result was computed from (Task 2's reader already tracks
this via ``Series.observed_at`` --
see ``service.derive_observation_id``) and must be comparable with Python's
string ``<``/``==`` such that a later measurement's id always compares
greater than an earlier measurement's id for the same (monitor, series).
Re-evaluating the same stale measurement twice (same ``observation_id``,
however many worker ticks apart) is a no-op; a measurement whose id compares
less than the last-applied one is stale/out-of-order and is also a no-op --
neither case may ever advance a streak or change phase.
"""

from __future__ import annotations

from dataclasses import replace

from k8s_incident_agent.detection.smart.models import AlarmPhase, AlarmState, DataStatus, EvaluationResult

__all__ = [
    "DEFAULT_PERSISTENCE_EVALUATIONS",
    "DEFAULT_RECOVERY_EVALUATIONS",
    "new_alarm",
    "advance_alarm",
    "retire_disabled",
    "dispose_retired",
]

#: Consecutive abnormal evaluations needed to reach FIRING from PENDING (or
#: directly from NORMAL, if a monitor configures persistence_evaluations=1).
DEFAULT_PERSISTENCE_EVALUATIONS = 3

#: Consecutive normal evaluations needed to clear RECOVERING back to NORMAL.
DEFAULT_RECOVERY_EVALUATIONS = 5

_UNRESOLVED_PHASES = (AlarmPhase.PENDING, AlarmPhase.FIRING, AlarmPhase.RECOVERING)


def new_alarm(result: EvaluationResult, mode: str) -> AlarmState:
    """Create the first ``AlarmState`` for a (monitor, series) pair.

    Delegates to ``advance_alarm`` against a synthetic NORMAL/zero-streak
    bootstrap state so the very first observation is scored by exactly the
    same rules as every subsequent one (e.g. an immediately-anomalous first
    reading still goes through PENDING unless ``persistence_evaluations``
    is configured to 1).
    """

    bootstrap = AlarmState(
        key=result.key,
        monitor_id=result.monitor_id,
        phase=AlarmPhase.NORMAL,
        anomalous_streak=0,
        normal_streak=0,
        last_evaluated_at=float("-inf"),
        phase_changed_at=result.evaluated_at,
        revision=0,
        mode=mode,
        config_version=result.config_version,
        last_observation_id=None,
        disposed=False,
    )
    return advance_alarm(bootstrap, result, observation_id=f"__init__:{result.evaluated_at!r}", mode=mode)


def advance_alarm(
    state: AlarmState,
    result: EvaluationResult,
    *,
    observation_id: str,
    mode: str,
    persistence_evaluations: int = DEFAULT_PERSISTENCE_EVALUATIONS,
    recovery_evaluations: int = DEFAULT_RECOVERY_EVALUATIONS,
) -> AlarmState:
    """Advance one alarm's durable state by exactly one new observation.

    Dispatch order, each a hard gate before the next:

    1. Config/mode change (``result.config_version``/``mode`` differ from
       ``state``) -- retires an unresolved episode rather than losing it
       (see ``_handle_config_change``).
    2. Exact repeat of the last-applied observation -- no-op.
    3. Stale/out-of-order observation (older than the last-applied one) --
       no-op.
    4. A ``RETIRED_UNVERIFIED`` alarm -- only a disposition or a fresh
       verified-normal observation changes it (``_advance_retired``).
    5. Non-READY data (WARMING_UP/INSUFFICIENT_DATA/STALE/ERROR) -- resets
       only the candidate (PENDING/RECOVERING) streak; FIRING is retained
       untouched (``_advance_missing_data``).
    6. A normal READY verdict -- the real streak/phase transition
       (``_advance_ready``).
    """

    if result.key != state.key or result.monitor_id != state.monitor_id:
        raise ValueError(
            f"advance_alarm: result identity ({result.key!r}, {result.monitor_id!r}) does not "
            f"match state identity ({state.key!r}, {state.monitor_id!r})"
        )

    if result.config_version != state.config_version or mode != state.mode:
        return _handle_config_change(state, result, mode)

    if state.last_observation_id is not None and observation_id == state.last_observation_id:
        return state

    if state.last_observation_id is not None and observation_id < state.last_observation_id:
        return state

    if state.phase == AlarmPhase.RETIRED_UNVERIFIED:
        return _advance_retired(state, result, observation_id)

    if result.data_status != DataStatus.READY:
        return _advance_missing_data(state, result, observation_id)

    return _advance_ready(state, result, observation_id, persistence_evaluations, recovery_evaluations)


def _bump(state: AlarmState, **changes: object) -> AlarmState:
    changes.setdefault("revision", state.revision + 1)
    return replace(state, **changes)


def _advance_ready(
    state: AlarmState,
    result: EvaluationResult,
    observation_id: str,
    persistence_evaluations: int,
    recovery_evaluations: int,
) -> AlarmState:
    if result.anomalous is None:
        raise ValueError(f"{result.monitor_id}: READY result must carry a definite anomalous verdict, got None")
    anomalous = bool(result.anomalous)

    if anomalous:
        anomalous_streak = state.anomalous_streak + 1
        normal_streak = 0
    else:
        anomalous_streak = 0
        normal_streak = state.normal_streak + 1

    phase = state.phase
    if phase == AlarmPhase.NORMAL:
        if anomalous:
            phase = AlarmPhase.FIRING if anomalous_streak >= persistence_evaluations else AlarmPhase.PENDING
    elif phase == AlarmPhase.PENDING:
        if not anomalous:
            phase = AlarmPhase.NORMAL
        elif anomalous_streak >= persistence_evaluations:
            phase = AlarmPhase.FIRING
    elif phase == AlarmPhase.FIRING:
        if not anomalous:
            phase = AlarmPhase.RECOVERING
    elif phase == AlarmPhase.RECOVERING:
        if anomalous:
            phase = AlarmPhase.FIRING
        elif normal_streak >= recovery_evaluations:
            phase = AlarmPhase.NORMAL
    else:  # pragma: no cover - RETIRED_UNVERIFIED is intercepted before this function.
        raise AssertionError(f"unexpected phase {phase!r} reached _advance_ready")

    phase_changed_at = result.evaluated_at if phase != state.phase else state.phase_changed_at

    return _bump(
        state,
        phase=phase,
        anomalous_streak=anomalous_streak,
        normal_streak=normal_streak,
        last_evaluated_at=result.evaluated_at,
        phase_changed_at=phase_changed_at,
        last_observation_id=observation_id,
    )


def _advance_missing_data(state: AlarmState, result: EvaluationResult, observation_id: str) -> AlarmState:
    """Non-READY data: reset only the candidate streak, never resolve FIRING.

    PENDING's abnormal streak and RECOVERING's normal streak are reset to 0
    (a gap in data means the candidate episode/clearance must restart its
    count, not simply stall), but neither phase itself changes -- a gap
    never counts as progress toward firing or toward clearing either. A
    currently FIRING (or NORMAL) alarm is left completely untouched: missing
    data must never silently resolve an active alarm, and must never
    fabricate one either.
    """

    anomalous_streak = state.anomalous_streak
    normal_streak = state.normal_streak
    if state.phase == AlarmPhase.PENDING:
        anomalous_streak = 0
    elif state.phase == AlarmPhase.RECOVERING:
        normal_streak = 0

    return _bump(
        state,
        anomalous_streak=anomalous_streak,
        normal_streak=normal_streak,
        last_evaluated_at=result.evaluated_at,
        last_observation_id=observation_id,
    )


def _advance_retired(state: AlarmState, result: EvaluationResult, observation_id: str) -> AlarmState:
    """A RETIRED_UNVERIFIED alarm clears only via a fresh verified-normal
    observation (still under its recorded mode/config_version); anything
    else (missing data, or a renewed abnormal verdict) leaves it exactly as
    retired. An un-disposed, forgotten RETIRED_UNVERIFIED alarm is
    deliberately never auto-resolved here -- surfacing it to an operator is
    a later runbook's (Task 11) job, not this state machine's.
    """

    if result.data_status == DataStatus.READY and result.anomalous is False:
        return _bump(
            state,
            phase=AlarmPhase.NORMAL,
            anomalous_streak=0,
            normal_streak=0,
            last_evaluated_at=result.evaluated_at,
            phase_changed_at=result.evaluated_at,
            last_observation_id=observation_id,
            disposed=True,
        )
    return _bump(state, last_evaluated_at=result.evaluated_at, last_observation_id=observation_id)


def _handle_config_change(state: AlarmState, result: EvaluationResult, mode: str) -> AlarmState:
    """A config/mode change never silently clears or drops an alarm.

    - Already NORMAL (nothing unresolved): start a clean ``new_alarm`` under
      the new config/mode directly.
    - Already RETIRED_UNVERIFIED: stays retired; only its recorded
      mode/config_version stamps are refreshed so provenance tracks the
      latest config under which it remains unresolved.
    - Unresolved (PENDING/FIRING/RECOVERING): becomes a RETIRED_UNVERIFIED
      record of the *old* episode (old mode/config_version are kept on this
      record for provenance). The caller is responsible for separately
      starting a fresh ``new_alarm`` under the new config for future
      observations -- this function returns only the retirement record.
    """

    if state.phase == AlarmPhase.NORMAL:
        return new_alarm(result, mode)
    if state.phase == AlarmPhase.RETIRED_UNVERIFIED:
        return _bump(state, mode=mode, config_version=result.config_version, last_evaluated_at=result.evaluated_at)
    if state.phase in _UNRESOLVED_PHASES:
        return _bump(
            state,
            phase=AlarmPhase.RETIRED_UNVERIFIED,
            last_evaluated_at=result.evaluated_at,
            phase_changed_at=result.evaluated_at,
        )
    raise AssertionError(f"unexpected phase {state.phase!r} in _handle_config_change")  # pragma: no cover


def retire_disabled(state: AlarmState, *, at: float) -> AlarmState:
    """Retire a disabled/deleted monitor's or entity's alarm without dropping it.

    A resolved (NORMAL) or already-retired alarm is returned unchanged
    (nothing unresolved to preserve); an unresolved one moves to
    RETIRED_UNVERIFIED, exactly like a config change.
    """

    if state.phase not in _UNRESOLVED_PHASES:
        return state
    return _bump(state, phase=AlarmPhase.RETIRED_UNVERIFIED, last_evaluated_at=at, phase_changed_at=at)


def dispose_retired(state: AlarmState, *, at: float) -> AlarmState:
    """Record an explicit operator disposition of a RETIRED_UNVERIFIED alarm.

    Only flips the ``disposed`` flag (full DB archival is Task 7's job);
    raises if the alarm is not actually RETIRED_UNVERIFIED, since disposing
    a live alarm is never a valid action.
    """

    if state.phase != AlarmPhase.RETIRED_UNVERIFIED:
        raise ValueError(f"dispose_retired: alarm is in phase {state.phase!r}, not RETIRED_UNVERIFIED")
    return _bump(state, disposed=True, last_evaluated_at=at)
