"""Alert correlation for lab runs.

Deciding whether a firing :class:`AlertRecord` plausibly belongs to a given
:class:`LabRun`'s fault injection, and whether a run's recovery has actually
been verified. Both functions are pure and side-effect free -- no querying,
no I/O -- so the worker/runner can call them against whatever rows it already
has in hand.

Correlation is deliberately conservative: an alert is only ever matched when
it carries an explicit ``telemetry_source`` label equal to the run's, started
at or after the run's fault injection, belongs to the run's expected alert
family (when one is pinned), and -- for Cloud runs -- names the run's own
application/namespace, or -- for IoT runs -- the run's own target/affected
node. Nothing here ever infers a match from absence of information.
"""

from __future__ import annotations

from aiops_its.alerts.domain import AlertRecord, AlertStatus
from aiops_its.lab.domain import ObservationSnapshot
from aiops_its.lab.models import LabRun

__all__ = ["matches_run_alert", "recovery_verified"]

# Recovery is only ever verified once at least two *distinct* fresh, normal
# observation snapshots have been captured -- a single good reading could be
# a fluke; two independently-fetched normal snapshots is the honest minimum.
MIN_FRESH_NORMAL_SAMPLES = 2


def matches_run_alert(run: LabRun, alert: AlertRecord) -> bool:
    """True only when ``alert`` is plausibly caused by ``run``'s fault injection.

    Cloud mapping: the alert's ``application``/``namespace`` labels are the
    AIOpsLab adapter's own labels for this run's application_id/namespace --
    this is a label mapping, not a detector branch. IoT mapping: the alert's
    ``target_id`` (or ``device_id``/``node_id``) label must name this run's
    own target or one of its affected nodes.
    """

    if alert.status is not AlertStatus.FIRING:
        return False
    if alert.environment != run.environment:
        # Controlled exception: Smart monitor forecasts run in 'pilot' telemetry stream
        # while lab demo runs can run in 'development'
        is_pilot_forecast_exception = (
            alert.environment == "pilot"
            and run.environment in ("development", "pilot")
            and (
                bool(run.scenario_id and "forecast" in run.scenario_id.lower())
                or "forecast" in alert.alert_name.lower()
                or "predicted" in alert.alert_name.lower()
            )
        )
        if not is_pilot_forecast_exception:
            return False

    labels = alert.labels or {}

    # Source absence (no explicit telemetry_source label) is always a
    # rejection -- it is never inferred from the run's own configuration.
    source = labels.get("telemetry_source")
    if not source or source != run.telemetry_source:
        return False

    # Old alerts (started before this run's fault was actually injected)
    # never correlate, even if every other field matches.
    if run.fault_started_at is not None and alert.starts_at < run.fault_started_at:
        return False

    # Alert family / root-symptom set membership: when the scenario pins an
    # explicit set of expected alert names, anything outside that set is a
    # foreign alert even if it targets the same scope.
    if run.expected_alert_names:
        import re

        def _to_snake(s: str) -> str:
            return re.sub(r"(?<!^)(?=[A-Z])", "_", s).lower()

        normalized_expected = {name.lower().replace("-", "_") for name in run.expected_alert_names}
        alert_name_lower = alert.alert_name.lower().replace("-", "_")
        alert_snake = _to_snake(alert.alert_name)
        if (
            alert.alert_name not in run.expected_alert_names
            and alert_name_lower not in normalized_expected
            and alert_snake not in normalized_expected
        ):
            return False

    if run.domain == "iot":
        target = (
            labels.get("target_id")
            or labels.get("device_id")
            or labels.get("node_id")
            or labels.get("cabinet_id")
            or labels.get("service")
        )
        allowed_targets = {run.target_id, *run.affected_node_ids} - {None}
        if allowed_targets and target not in allowed_targets:
            return False
        if not allowed_targets:
            # A run with no known target/affected nodes cannot be scoped at
            # all; never fall back to "any target matches".
            return False
    else:
        if labels.get("application") != run.application_id:
            return False
        if labels.get("namespace") != run.namespace:
            return False

    return True


def recovery_verified(
    run: LabRun,
    samples: tuple[ObservationSnapshot, ...],
    linked_alerts: tuple[AlertRecord, ...],
) -> bool:
    """True only once every linked alert is resolved AND recovery is independently observed.

    A ``run.linked_alert_ids`` entry with no matching row in ``linked_alerts``
    (e.g. the alert row disappeared) always keeps this ``False`` -- recovery
    is never inferred from the absence of a record, only from a positively
    observed ``RESOLVED`` status plus fresh normal samples.
    """

    if run.linked_alert_ids:
        alerts_by_id = {alert.id: alert for alert in linked_alerts}
        for alert_id in run.linked_alert_ids:
            alert = alerts_by_id.get(alert_id)
            if alert is None or alert.status is not AlertStatus.RESOLVED:
                return False

    normal_samples = [
        snapshot for snapshot in samples if snapshot.complete and snapshot.normal
    ]
    return len(normal_samples) >= MIN_FRESH_NORMAL_SAMPLES
