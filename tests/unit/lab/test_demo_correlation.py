"""Unit tests for Task 5: alert correlation and recovery verification."""

from datetime import datetime, timedelta, timezone

from aiops_its.alerts.domain import AlertRecord
from aiops_its.lab.correlation import matches_run_alert, recovery_verified
from aiops_its.lab.domain import ObservationSnapshot, ObservedSample
from aiops_its.lab.models import LabRun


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


def make_iot_run(**overrides) -> LabRun:
    values = dict(
        suite_id="iot-demo", scenario_id="camera_stream_hang", application_id=None,
        problem_id="rtsp_hang", namespace=None, telemetry_source="its-devices",
        environment="development", execution_mode="telemetry", domain="iot",
        runtime_kind="its_simulator", target_kind="device", target_id="CAM-05",
        scope_key="its_simulator:global", expected_alert_names=["ItsCameraStreamHang"],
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


def test_matching_iot_alert_by_target_id_is_accepted() -> None:
    run = make_iot_run()
    alert = make_alert(
        alert_name="ItsCameraStreamHang", environment="development",
        labels={"target_id": "CAM-05", "telemetry_source": "its-devices"},
    )
    assert matches_run_alert(run, alert)


def test_iot_alert_for_foreign_target_is_rejected() -> None:
    run = make_iot_run()
    alert = make_alert(
        alert_name="ItsCameraStreamHang", environment="development",
        labels={"target_id": "CAM-09", "telemetry_source": "its-devices"},
    )
    assert not matches_run_alert(run, alert)


def test_iot_alert_matches_via_affected_node_ids() -> None:
    run = make_iot_run(target_id=None, affected_node_ids=["CABINET-3"])
    alert = make_alert(
        alert_name="ItsCameraStreamHang", environment="development",
        labels={"target_id": "CABINET-3", "telemetry_source": "its-devices"},
    )
    assert matches_run_alert(run, alert)


def test_missing_alert_is_not_resolved() -> None:
    run = LabRun.create(
        suite_id="iot-demo", scenario_id="camera_stream_hang", application_id=None,
        problem_id="rtsp_hang", namespace=None, telemetry_source="its-devices",
        environment="development", execution_mode="telemetry", domain="iot",
        runtime_kind="its_simulator", target_kind="device", target_id="CAM-05",
        scope_key="its_simulator:global", linked_alert_ids=["required-alert"],
    )
    assert not recovery_verified(run, samples=(), linked_alerts=())


def _normal_snapshot(captured_at: datetime) -> ObservationSnapshot:
    return ObservationSnapshot(
        captured_at=captured_at,
        samples=(ObservedSample(key="device_up", value=1.0, source="prometheus:its-devices", normal=True),),
        complete=True,
        normal=True,
    )


def _abnormal_snapshot(captured_at: datetime) -> ObservationSnapshot:
    return ObservationSnapshot(
        captured_at=captured_at,
        samples=(ObservedSample(key="device_up", value=0.0, source="prometheus:its-devices", normal=False),),
        complete=True,
        normal=False,
    )


def test_recovery_requires_two_fresh_normal_samples() -> None:
    run = make_iot_run()
    only_one = (_normal_snapshot(NOW),)
    assert not recovery_verified(run, samples=only_one, linked_alerts=())

    two_samples = (_normal_snapshot(NOW), _normal_snapshot(NOW + timedelta(seconds=30)))
    assert recovery_verified(run, samples=two_samples, linked_alerts=())


def test_recovery_rejected_if_any_sample_is_abnormal_padding() -> None:
    run = make_iot_run()
    samples = (_normal_snapshot(NOW), _abnormal_snapshot(NOW + timedelta(seconds=10)))
    assert not recovery_verified(run, samples=samples, linked_alerts=())


def test_recovery_requires_linked_alert_resolved() -> None:
    run = make_iot_run(linked_alert_ids=["alert-1"])
    alert = make_alert(alert_name="ItsCameraStreamHang")
    alert.id = "alert-1"
    two_samples = (_normal_snapshot(NOW), _normal_snapshot(NOW + timedelta(seconds=30)))

    assert not recovery_verified(run, samples=two_samples, linked_alerts=(alert,))

    alert.apply_resolved(NOW + timedelta(seconds=40))
    assert recovery_verified(run, samples=two_samples, linked_alerts=(alert,))
