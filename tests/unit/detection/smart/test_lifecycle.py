from __future__ import annotations

import pytest

from k8s_incident_agent.detection.smart.lifecycle import (
    DEFAULT_PERSISTENCE_EVALUATIONS,
    DEFAULT_RECOVERY_EVALUATIONS,
    advance_alarm,
    dispose_retired,
    new_alarm,
    retire_disabled,
)
from k8s_incident_agent.detection.smart.models import AlarmPhase, DataStatus
from tests.unit.detection.smart.helpers import ready_result


def obs(ts: float) -> str:
    """Sortable observation id, mirroring service.derive_observation_id's shape."""

    return f"obs:{ts:020.6f}"


def _drive(state, verdicts, *, mode="alert", start=60, step=60, status=DataStatus.READY):
    """Advance ``state`` through a sequence of (anomalous) verdicts, one per tick."""

    at = start
    for anomalous in verdicts:
        result = ready_result(at, anomalous, status=status)
        state = advance_alarm(state, result, observation_id=obs(at), mode=mode)
        at += step
    return state


# --- initial / no-prior-state -----------------------------------------------


def test_new_alarm_starts_normal_on_a_normal_first_observation():
    state = new_alarm(ready_result(60, False), "alert")
    assert state.phase == AlarmPhase.NORMAL
    assert state.anomalous_streak == 0
    assert state.normal_streak == 1


def test_new_alarm_on_an_abnormal_first_observation_goes_to_pending_not_firing():
    state = new_alarm(ready_result(60, True), "alert")
    assert state.phase == AlarmPhase.PENDING
    assert state.anomalous_streak == 1


# --- repeated observation ----------------------------------------------------


def test_repeated_observation_does_not_advance_streak():
    state = new_alarm(ready_result(60, True), "alert")
    state = advance_alarm(state, ready_result(60, True), observation_id=obs(60), mode="alert")
    again = advance_alarm(state, ready_result(120, True), observation_id=obs(60), mode="alert")
    assert again.anomalous_streak == state.anomalous_streak
    assert again.phase == state.phase
    assert again is state  # a pure repeat is a true no-op


# --- out-of-order tick ---------------------------------------------------------


def test_out_of_order_tick_does_not_corrupt_state():
    state = new_alarm(ready_result(60, True), "alert")
    state = advance_alarm(state, ready_result(120, True), observation_id=obs(120), mode="alert")
    assert state.anomalous_streak == 2

    # A stale/older measurement arrives late (e.g. a retried query); it must
    # be ignored outright, not treated as a fresh (normal) observation that
    # would reset the streak.
    stale = advance_alarm(state, ready_result(119, False), observation_id=obs(90), mode="alert")
    assert stale is state
    assert stale.anomalous_streak == 2
    assert stale.phase == AlarmPhase.PENDING


# --- missing data during pending/recovering, and firing retained ------------


def test_missing_data_during_pending_resets_candidate_streak_but_not_phase():
    state = new_alarm(ready_result(60, True), "alert")
    assert state.phase == AlarmPhase.PENDING
    assert state.anomalous_streak == 1

    gapped = advance_alarm(
        state, ready_result(120, None, status=DataStatus.STALE), observation_id=obs(120), mode="alert"
    )
    assert gapped.phase == AlarmPhase.PENDING
    assert gapped.anomalous_streak == 0


def test_missing_data_never_clears_a_firing_alarm():
    state = _drive(new_alarm(ready_result(60, True), "alert"), [True, True], start=120)
    assert state.phase == AlarmPhase.FIRING

    gapped = advance_alarm(
        state, ready_result(300, None, status=DataStatus.INSUFFICIENT_DATA), observation_id=obs(300), mode="alert"
    )
    assert gapped.phase == AlarmPhase.FIRING
    assert gapped.anomalous_streak == state.anomalous_streak


def test_missing_data_during_recovering_resets_normal_streak_but_not_phase():
    state = _drive(new_alarm(ready_result(60, True), "alert"), [True, True], start=120)
    assert state.phase == AlarmPhase.FIRING
    state = advance_alarm(state, ready_result(240, False), observation_id=obs(240), mode="alert")
    assert state.phase == AlarmPhase.RECOVERING
    assert state.normal_streak == 1

    gapped = advance_alarm(
        state, ready_result(300, None, status=DataStatus.WARMING_UP), observation_id=obs(300), mode="alert"
    )
    assert gapped.phase == AlarmPhase.RECOVERING
    assert gapped.normal_streak == 0


def test_missing_data_on_normal_phase_is_a_harmless_no_phase_change():
    state = new_alarm(ready_result(60, False), "alert")
    gapped = advance_alarm(
        state, ready_result(120, None, status=DataStatus.ERROR), observation_id=obs(120), mode="alert"
    )
    assert gapped.phase == AlarmPhase.NORMAL


# --- 3-abnormal / 5-normal threshold transitions -----------------------------


def test_three_consecutive_abnormal_reaches_firing():
    assert DEFAULT_PERSISTENCE_EVALUATIONS == 3
    state = new_alarm(ready_result(60, True), "alert")
    assert state.phase == AlarmPhase.PENDING
    state = _drive(state, [True, True], start=120)
    assert state.phase == AlarmPhase.FIRING
    assert state.anomalous_streak == 3


def test_two_consecutive_abnormal_stays_pending():
    state = new_alarm(ready_result(60, True), "alert")
    state = advance_alarm(state, ready_result(120, True), observation_id=obs(120), mode="alert")
    assert state.phase == AlarmPhase.PENDING
    assert state.anomalous_streak == 2


def test_five_consecutive_normal_clears_recovering_to_normal():
    assert DEFAULT_RECOVERY_EVALUATIONS == 5
    state = _drive(new_alarm(ready_result(60, True), "alert"), [True, True], start=120)
    assert state.phase == AlarmPhase.FIRING
    state = _drive(state, [False, False, False, False, False], start=240)
    assert state.phase == AlarmPhase.NORMAL
    assert state.normal_streak == 5


def test_four_consecutive_normal_stays_recovering():
    state = _drive(new_alarm(ready_result(60, True), "alert"), [True, True], start=120)
    assert state.phase == AlarmPhase.FIRING
    state = _drive(state, [False, False, False, False], start=240)
    assert state.phase == AlarmPhase.RECOVERING
    assert state.normal_streak == 4


def test_abnormal_observation_during_recovering_reverts_to_firing():
    state = _drive(new_alarm(ready_result(60, True), "alert"), [True, True], start=120)
    state = advance_alarm(state, ready_result(240, False), observation_id=obs(240), mode="alert")
    assert state.phase == AlarmPhase.RECOVERING
    state = advance_alarm(state, ready_result(300, True), observation_id=obs(300), mode="alert")
    assert state.phase == AlarmPhase.FIRING


# --- shadow vs alert mode: never externally actionable while shadow ---------


def test_shadow_mode_tracks_firing_but_is_never_actionable():
    state = _drive(new_alarm(ready_result(60, True), "shadow"), [True, True], start=120, mode="shadow")
    assert state.phase == AlarmPhase.FIRING
    assert state.mode == "shadow"
    assert state.is_actionable is False


def test_alert_mode_firing_is_actionable():
    state = _drive(new_alarm(ready_result(60, True), "alert"), [True, True], start=120, mode="alert")
    assert state.phase == AlarmPhase.FIRING
    assert state.is_actionable is True


def test_pending_in_alert_mode_is_not_yet_actionable():
    state = new_alarm(ready_result(60, True), "alert")
    assert state.phase == AlarmPhase.PENDING
    assert state.is_actionable is False


# --- config/mode change: retire unresolved, don't silently clear ------------


def test_config_change_retires_an_unresolved_firing_alarm():
    state = _drive(new_alarm(ready_result(60, True), "alert"), [True, True], start=120)
    assert state.phase == AlarmPhase.FIRING

    changed = ready_result(300, True)
    changed = changed.__class__(
        changed.key, changed.monitor_id, "new-config-version", changed.model_version, changed.evaluated_at,
        changed.data_status, changed.anomalous, changed.reason, changed.details,
    )
    retired = advance_alarm(state, changed, observation_id=obs(300), mode="alert")
    assert retired.phase == AlarmPhase.RETIRED_UNVERIFIED
    assert retired.config_version == "1"  # preserves the OLD config's provenance
    assert retired.disposed is False


def test_config_change_on_a_resolved_normal_alarm_starts_clean():
    state = new_alarm(ready_result(60, False), "alert")
    assert state.phase == AlarmPhase.NORMAL

    changed = ready_result(120, False)
    changed = changed.__class__(
        changed.key, changed.monitor_id, "new-config-version", changed.model_version, changed.evaluated_at,
        changed.data_status, changed.anomalous, changed.reason, changed.details,
    )
    fresh = advance_alarm(state, changed, observation_id=obs(120), mode="alert")
    assert fresh.phase == AlarmPhase.NORMAL
    assert fresh.config_version == "new-config-version"


def test_retired_unverified_clears_only_on_fresh_verified_normal():
    state = _drive(new_alarm(ready_result(60, True), "alert"), [True, True], start=120)
    assert state.phase == AlarmPhase.FIRING
    changed = ready_result(300, True)
    changed = changed.__class__(
        changed.key, changed.monitor_id, "new-config-version", changed.model_version, changed.evaluated_at,
        changed.data_status, changed.anomalous, changed.reason, changed.details,
    )
    retired = advance_alarm(state, changed, observation_id=obs(300), mode="alert")
    assert retired.phase == AlarmPhase.RETIRED_UNVERIFIED

    # Missing data while retired: still retired, unchanged disposition.
    still_retired = advance_alarm(
        retired, ready_result(360, None, status=DataStatus.STALE, ),
        observation_id=obs(360), mode=retired.mode,
    )
    assert still_retired.phase == AlarmPhase.RETIRED_UNVERIFIED
    assert still_retired.disposed is False

    # A renewed abnormal verdict (still under the retired config/mode): stays retired.
    still_abnormal = advance_alarm(
        still_retired, ready_result(420, True), observation_id=obs(420), mode=still_retired.mode
    )
    assert still_abnormal.phase == AlarmPhase.RETIRED_UNVERIFIED

    # A fresh verified-normal observation clears it (and marks it disposed).
    verified_normal = advance_alarm(
        still_abnormal, ready_result(480, False), observation_id=obs(480), mode=still_abnormal.mode
    )
    assert verified_normal.phase == AlarmPhase.NORMAL
    assert verified_normal.disposed is True


def test_retire_disabled_preserves_an_unresolved_alarm():
    state = new_alarm(ready_result(60, True), "alert")
    assert state.phase == AlarmPhase.PENDING
    retired = retire_disabled(state, at=120)
    assert retired.phase == AlarmPhase.RETIRED_UNVERIFIED


def test_retire_disabled_is_a_no_op_for_a_resolved_normal_alarm():
    state = new_alarm(ready_result(60, False), "alert")
    assert state.phase == AlarmPhase.NORMAL
    unchanged = retire_disabled(state, at=120)
    assert unchanged is state


def test_dispose_retired_requires_retired_unverified_phase():
    state = new_alarm(ready_result(60, False), "alert")
    with pytest.raises(ValueError):
        dispose_retired(state, at=120)


def test_dispose_retired_sets_disposed_flag():
    state = new_alarm(ready_result(60, True), "alert")
    retired = retire_disabled(state, at=120)
    disposed = dispose_retired(retired, at=180)
    assert disposed.disposed is True
    assert disposed.phase == AlarmPhase.RETIRED_UNVERIFIED
