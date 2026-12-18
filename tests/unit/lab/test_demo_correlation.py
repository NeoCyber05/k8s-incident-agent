"""Unit tests for Task 5: alert correlation and recovery verification."""

from datetime import datetime, timedelta, timezone

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.lab.correlation import matches_run_alert, recovery_verified
from k8s_incident_agent.lab.domain import ObservationSnapshot, ObservedSample
from k8s_incident_agent.lab.models import LabRun


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_cloud_run(**overrides) -> LabRun:
    values = dict(
        suite_id="aiopslab", scenario_id="hotel", application_id="hotel-reservation",
        problem_id="misconfig_app_hotel_res-detection-1", namespace="test-hotel-reservation",
        telemetry_source="aiopslab-cluster", environment="production", execution_mode="telemetry",
        expected_alert_names=["AIOpsLabHighErrorRatio"],
    )
    values.update(overrides)
    run = LabRun.create(**values)
    run.fault_started_at = NOW
    return run


def make_alert(**overrides) -> AlertRecord:
    values = dict(
        fingerprint="fp-1", alert_name="AIOpsLabHighErrorRatio", service="geo",
        environment="production", severity="critical", starts_at=NOW + timedelta(seconds=5),
        labels={
            "application": "hotel-reservation", "namespace": "test-hotel-reservation",
            "telemetry_source": "aiopslab-cluster",
        },
    )
    values.update(overrides)
    return AlertRecord.raise_alert(**values)


def test_matching_cloud_alert_is_accepted() -> None:
    run = make_cloud_run()
    assert matches_run_alert(run, make_alert())


def test_old_alert_before_fault_injection_is_rejected() -> None:
    run = make_cloud_run()
    alert = make_alert(starts_at=NOW - timedelta(seconds=5))
    assert not matches_run_alert(run, alert)


def test_foreign_application_is_rejected() -> None:
    run = make_cloud_run()
    alert = make_alert(labels={
        "application": "social-network", "namespace": "test-hotel-reservation",
        "telemetry_source": "aiopslab-cluster",
    })
    assert not matches_run_alert(run, alert)


def test_foreign_namespace_is_rejected() -> None:
    run = make_cloud_run()
    alert = make_alert(labels={
        "application": "hotel-reservation", "namespace": "other-namespace",
        "telemetry_source": "aiopslab-cluster",
    })
    assert not matches_run_alert(run, alert)


def test_missing_telemetry_source_label_is_rejected() -> None:
    run = make_cloud_run()
    alert = make_alert(labels={
        "application": "hotel-reservation", "namespace": "test-hotel-reservation",
    })
    assert not matches_run_alert(run, alert)


def test_different_telemetry_source_is_rejected() -> None:
    run = make_cloud_run()
    alert = make_alert(labels={
        "application": "hotel-reservation", "namespace": "test-hotel-reservation",
        "telemetry_source": "some-other-source",
    })
    assert not matches_run_alert(run, alert)


def test_alert_outside_expected_family_is_rejected() -> None:
    run = make_cloud_run()
    alert = make_alert(alert_name="SomeUnrelatedAlert")
    assert not matches_run_alert(run, alert)


def test_resolved_alert_is_rejected() -> None:
    run = make_cloud_run()
    alert = make_alert()
    alert.apply_resolved(NOW + timedelta(seconds=10))
    assert not matches_run_alert(run, alert)


def _normal_snapshot(captured_at: datetime) -> ObservationSnapshot:
    return ObservationSnapshot(
        captured_at=captured_at,
        samples=(ObservedSample(key="http_requests_total", value=120.0, source="prometheus:aiopslab-cluster", normal=True),),
        complete=True,
        normal=True,
    )


def _abnormal_snapshot(captured_at: datetime) -> ObservationSnapshot:
    return ObservationSnapshot(
        captured_at=captured_at,
        samples=(ObservedSample(key="http_errors_total", value=50.0, source="prometheus:aiopslab-cluster", normal=False),),
        complete=True,
        normal=False,
    )


def test_recovery_requires_two_fresh_normal_samples() -> None:
    run = make_cloud_run()
    only_one = (_normal_snapshot(NOW),)
    assert not recovery_verified(run, samples=only_one, linked_alerts=())

    two_samples = (_normal_snapshot(NOW), _normal_snapshot(NOW + timedelta(seconds=30)))
    assert recovery_verified(run, samples=two_samples, linked_alerts=())


def test_recovery_rejected_if_any_sample_is_abnormal_padding() -> None:
    run = make_cloud_run()
    samples = (_normal_snapshot(NOW), _abnormal_snapshot(NOW + timedelta(seconds=10)))
    assert not recovery_verified(run, samples=samples, linked_alerts=())


def test_recovery_requires_linked_alert_resolved() -> None:
    run = make_cloud_run(linked_alert_ids=["alert-1"])
    alert = make_alert()
    alert.id = "alert-1"
    two_samples = (_normal_snapshot(NOW), _normal_snapshot(NOW + timedelta(seconds=30)))

    assert not recovery_verified(run, samples=two_samples, linked_alerts=(alert,))

    alert.apply_resolved(NOW + timedelta(seconds=40))
    assert recovery_verified(run, samples=two_samples, linked_alerts=(alert,))
