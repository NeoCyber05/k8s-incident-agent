"""Empirical adversarial test suite for Milestone 1.

Covers:
1. Fleet Controller & Lease Gating (suspend mutate, DEGRADED, EXPERIMENT_ACTIVE).
2. Target Isolation under failure (exceptions in observe/reconcile isolated per target).
3. FastAPI Endpoints (/runtime/readiness, /runtime/applications, /runtime/runs).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from k8s_incident_agent.aiopslab_runtime.app import create_app
from k8s_incident_agent.aiopslab_runtime.fleet_controller import (
    ApplicationFleetController,
    LeaseReader,
)
from k8s_incident_agent.aiopslab_runtime.fleet_models import (
    EndpointStatus,
    ObservedTargetState,
    TargetObservation,
    TargetStatus,
    WorkloadStatus,
)
from k8s_incident_agent.lab.application_catalog import ApplicationCatalog, LabApplication

REPO_ROOT = Path(__file__).resolve().parents[3]
APPLICATIONS_PATH = REPO_ROOT / "config" / "lab" / "applications"
TELEMETRY_SOURCES_PATH = REPO_ROOT / "config" / "lab" / "telemetry_sources.yaml"


class ControllableLeaseReader(LeaseReader):
    """Lease reader whose active status can be controlled dynamically per namespace."""

    def __init__(self, default_active: bool = False) -> None:
        self.active_namespaces: set[str] = set()
        self.default_active = default_active
        self.should_raise: Exception | None = None
        self.check_calls: list[str] = []

    def set_active(self, namespace: str, active: bool) -> None:
        if active:
            self.active_namespaces.add(namespace)
        else:
            self.active_namespaces.discard(namespace)

    async def is_lease_active(self, namespace: str) -> bool:
        self.check_calls.append(namespace)
        if self.should_raise:
            raise self.should_raise
        if namespace in self.active_namespaces:
            return True
        return self.default_active


class MockApplicationAdapter:
    """Configurable mock adapter to simulate various failure scenarios."""

    def __init__(self) -> None:
        self.observe_behavior: dict[str, Any] = {}
        self.reconcile_behavior: dict[str, Any] = {}
        self.observe_calls: list[str] = []
        self.reconcile_calls: list[str] = []

    def set_observe_result(
        self,
        application_id: str,
        *,
        is_ready: bool = True,
        telemetry_fresh: bool = True,
        exception: Exception | None = None,
        delay: float = 0.0,
    ) -> None:
        self.observe_behavior[application_id] = {
            "is_ready": is_ready,
            "telemetry_fresh": telemetry_fresh,
            "exception": exception,
            "delay": delay,
        }

    def set_reconcile_result(
        self,
        application_id: str,
        *,
        is_ready: bool = True,
        exception: Exception | None = None,
        delay: float = 0.0,
    ) -> None:
        self.reconcile_behavior[application_id] = {
            "is_ready": is_ready,
            "exception": exception,
            "delay": delay,
        }

    async def observe(self, spec: LabApplication) -> TargetObservation:
        self.observe_calls.append(spec.application_id)
        config = self.observe_behavior.get(spec.application_id, {"is_ready": True, "telemetry_fresh": True, "delay": 0.0})
        if config.get("delay", 0.0) > 0:
            await asyncio.sleep(config["delay"])
        if config.get("exception"):
            raise config["exception"]

        ready = config.get("is_ready", True)
        fresh = config.get("telemetry_fresh", True)
        workloads = tuple(WorkloadStatus(name=w, ready=ready) for w in spec.health.required_workloads)
        endpoints = (EndpointStatus(name=spec.frontend.service, ready=ready),)
        return TargetObservation(
            workloads=workloads,
            endpoints=endpoints,
            telemetry_fresh=fresh,
            telemetry_observed_at=datetime.now(timezone.utc),
            baseline_success_ratio=1.0 if ready else 0.4,
            is_ready=ready and fresh,
            reason_code=None if (ready and fresh) else "WORKLOAD_UNREADY",
        )

    async def reconcile(self, spec: LabApplication, observation: TargetObservation) -> TargetObservation:
        self.reconcile_calls.append(spec.application_id)
        config = self.reconcile_behavior.get(spec.application_id, {"is_ready": True, "delay": 0.0})
        if config.get("delay", 0.0) > 0:
            await asyncio.sleep(config["delay"])
        if config.get("exception"):
            raise config["exception"]

        ready = config.get("is_ready", True)
        workloads = tuple(WorkloadStatus(name=w, ready=ready) for w in spec.health.required_workloads)
        endpoints = (EndpointStatus(name=spec.frontend.service, ready=ready),)
        return TargetObservation(
            workloads=workloads,
            endpoints=endpoints,
            telemetry_fresh=True,
            telemetry_observed_at=datetime.now(timezone.utc),
            baseline_success_ratio=1.0 if ready else 0.2,
            is_ready=ready,
            reason_code=None if ready else "RECONCILE_INCOMPLETE",
        )


@pytest.fixture
def catalog() -> ApplicationCatalog:
    return ApplicationCatalog.from_directory(APPLICATIONS_PATH, TELEMETRY_SOURCES_PATH)


# ======================================================================
# Section 1: Lease Gating Adversarial Tests
# ======================================================================

class TestLeaseGatingAdversarial:
    """Adversarial stress-testing of Fleet Controller under active lease conditions."""

    @pytest.mark.asyncio
    async def test_active_lease_prevents_mutate_when_target_is_unready(self, catalog: ApplicationCatalog) -> None:
        """When target is degraded/unready and lease is active:

        1. Controller MUST NOT invoke adapter.reconcile() (suspend mutate repair).
        2. State MUST be DEGRADED.
        3. Reason MUST be 'EXPERIMENT_ACTIVE'.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result("hotel-reservation", is_ready=False, telemetry_fresh=False)
        lease_reader = ControllableLeaseReader(default_active=False)
        lease_reader.set_active("test-hotel-reservation", True)

        controller = ApplicationFleetController(catalog, adapter, lease_reader=lease_reader)
        status = await controller.reconcile_one("hotel-reservation")

        assert status.state is ObservedTargetState.DEGRADED
        assert status.reason_code == "EXPERIMENT_ACTIVE"
        assert len(adapter.reconcile_calls) == 0, "Mutate was unexpectedly triggered despite active lease!"

    @pytest.mark.asyncio
    async def test_active_lease_on_healthy_target_marks_degraded_experiment_active(
        self, catalog: ApplicationCatalog
    ) -> None:
        """Even if application pods are healthy, active lease means an experiment is running.

        State must be DEGRADED with EXPERIMENT_ACTIVE, and no mutate should happen.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result("social-network", is_ready=True, telemetry_fresh=True)
        lease_reader = ControllableLeaseReader(default_active=False)
        lease_reader.set_active("test-social-network", True)

        controller = ApplicationFleetController(catalog, adapter, lease_reader=lease_reader)
        status = await controller.reconcile_one("social-network")

        assert status.state is ObservedTargetState.DEGRADED
        assert status.reason_code == "EXPERIMENT_ACTIVE"
        assert adapter.reconcile_calls == []

    @pytest.mark.asyncio
    async def test_observe_failure_during_active_lease_handles_gracefully(
        self, catalog: ApplicationCatalog
    ) -> None:
        """If observation raises an unexpected exception while a lease is active,

        controller MUST handle it safely, retain DEGRADED with EXPERIMENT_ACTIVE,
        and not crash.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result(
            "hotel-reservation",
            exception=RuntimeError("Transient K8s API timeout during active scenario"),
        )
        lease_reader = ControllableLeaseReader(default_active=True)

        controller = ApplicationFleetController(catalog, adapter, lease_reader=lease_reader)
        status = await controller.reconcile_one("hotel-reservation")

        assert status.state is ObservedTargetState.DEGRADED
        assert status.reason_code == "EXPERIMENT_ACTIVE"
        assert adapter.reconcile_calls == []

    @pytest.mark.asyncio
    async def test_lease_release_resumes_reconcile_repair(
        self, catalog: ApplicationCatalog
    ) -> None:
        """Dynamic lease lifecycle:

        Phase 1: Lease active -> state DEGRADED (EXPERIMENT_ACTIVE), 0 reconcile calls.
        Phase 2: Lease released -> reconcile is triggered, mutates repair, state becomes READY.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result("social-network", is_ready=False, telemetry_fresh=False)
        lease_reader = ControllableLeaseReader(default_active=True)

        controller = ApplicationFleetController(catalog, adapter, lease_reader=lease_reader)

        # Phase 1
        s1 = await controller.reconcile_one("social-network")
        assert s1.state is ObservedTargetState.DEGRADED
        assert s1.reason_code == "EXPERIMENT_ACTIVE"
        assert len(adapter.reconcile_calls) == 0

        # Phase 2: Lease released, now unready target should be repaired
        lease_reader.set_active("test-social-network", False)
        lease_reader.default_active = False

        s2 = await controller.reconcile_one("social-network")
        assert len(adapter.reconcile_calls) == 1
        assert adapter.reconcile_calls[0] == "social-network"
        assert s2.state is ObservedTargetState.READY
        assert s2.reason_code is None

    @pytest.mark.asyncio
    async def test_lease_reader_exception_fallback(
        self, catalog: ApplicationCatalog
    ) -> None:
        """If lease reader itself raises an exception, controller logs warning and continues

        observe-first without failing completely.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result("hotel-reservation", is_ready=True, telemetry_fresh=True)
        lease_reader = ControllableLeaseReader()
        lease_reader.should_raise = ConnectionResetError("Lease controller API uncontactable")

        controller = ApplicationFleetController(catalog, adapter, lease_reader=lease_reader)
        status = await controller.reconcile_one("hotel-reservation")

        # Fallback continues to observe, finds target ready
        assert status.state is ObservedTargetState.READY
        assert adapter.reconcile_calls == []

    @pytest.mark.asyncio
    async def test_concurrent_reconcile_under_active_lease_stress(
        self, catalog: ApplicationCatalog
    ) -> None:
        """Adversarial stress: 30 concurrent reconcile requests against target with active lease.

        Ensures controller lock prevents race conditions and zero mutating repairs leak through.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result("hotel-reservation", is_ready=False, telemetry_fresh=False)
        lease_reader = ControllableLeaseReader(default_active=True)

        controller = ApplicationFleetController(catalog, adapter, lease_reader=lease_reader)

        tasks = [controller.reconcile_one("hotel-reservation") for _ in range(30)]
        results = await asyncio.gather(*tasks)

        assert len(results) == 30
        assert all(r.state is ObservedTargetState.DEGRADED for r in results)
        assert all(r.reason_code == "EXPERIMENT_ACTIVE" for r in results)
        assert adapter.reconcile_calls == [], "Mutate leaked during concurrent access under active lease!"


# ======================================================================
# Section 2: Target Isolation Adversarial Tests
# ======================================================================

class TestTargetIsolationAdversarial:
    """Adversarial tests ensuring failures in one target never compromise other targets."""

    @pytest.mark.asyncio
    async def test_fatal_observe_exception_in_hotel_isolates_social(
        self, catalog: ApplicationCatalog
    ) -> None:
        """Hotel throws severe unexpected exception during observe.

        Social-network MUST reconcile normally to READY.
        Hotel MUST be captured in UNKNOWN/DEGRADED state with error reason.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result(
            "hotel-reservation",
            exception=ConnectionRefusedError("Fatal K8s API server unreachable for hotel namespace"),
        )
        adapter.set_observe_result("social-network", is_ready=True, telemetry_fresh=True)

        controller = ApplicationFleetController(catalog, adapter)
        statuses = await controller.reconcile_all()
        status_map = {s.application_id: s for s in statuses}

        assert len(status_map) == 2
        hotel_status = status_map["hotel-reservation"]
        social_status = status_map["social-network"]

        assert hotel_status.state in (ObservedTargetState.UNKNOWN, ObservedTargetState.DEGRADED)
        assert hotel_status.reason_code == "OBSERVATION_FAILED"

        assert social_status.state is ObservedTargetState.READY
        assert social_status.reason_code is None

    @pytest.mark.asyncio
    async def test_reconcile_mutate_failure_in_social_isolates_hotel(
        self, catalog: ApplicationCatalog
    ) -> None:
        """Both targets are unready. Social fails during reconcile() mutation.

        Hotel MUST successfully reconcile to READY.
        Social MUST become FAILED with RECONCILE_EXCEPTION.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result("hotel-reservation", is_ready=False)
        adapter.set_reconcile_result("hotel-reservation", is_ready=True)

        adapter.set_observe_result("social-network", is_ready=False)
        adapter.set_reconcile_result(
            "social-network",
            exception=RuntimeError("Failed to patch social-network deployment"),
        )

        controller = ApplicationFleetController(catalog, adapter)
        statuses = await controller.reconcile_all()
        status_map = {s.application_id: s for s in statuses}

        hotel_status = status_map["hotel-reservation"]
        social_status = status_map["social-network"]

        assert hotel_status.state is ObservedTargetState.READY
        assert social_status.state is ObservedTargetState.FAILED
        assert social_status.reason_code == "RECONCILE_EXCEPTION"

    @pytest.mark.asyncio
    async def test_latency_delay_in_one_target_does_not_corrupt_fleet_state(
        self, catalog: ApplicationCatalog
    ) -> None:
        """One target suffers high latency (simulating slow cluster response).

        Ensures status map is consistent and both targets finish cleanly.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result("hotel-reservation", is_ready=True, delay=0.05)
        adapter.set_observe_result("social-network", is_ready=True, delay=0.0)

        controller = ApplicationFleetController(catalog, adapter)
        statuses = await controller.reconcile_all()
        status_map = {s.application_id: s for s in statuses}

        assert status_map["hotel-reservation"].state is ObservedTargetState.READY
        assert status_map["social-network"].state is ObservedTargetState.READY

    @pytest.mark.asyncio
    async def test_unhandled_exception_in_single_target_caught_by_outer_loop(
        self, catalog: ApplicationCatalog
    ) -> None:
        """Simulate an unexpected crash during _reconcile_target itself

        (e.g., unexpected Type/Attribute error inside target reconciliation).
        Outer loop MUST catch it and mark RECONCILIATION_EXCEPTION.
        """
        adapter = MockApplicationAdapter()
        controller = ApplicationFleetController(catalog, adapter)

        original_reconcile_target = controller._reconcile_target

        async def faulty_reconcile(spec: LabApplication) -> TargetStatus:
            if spec.application_id == "hotel-reservation":
                raise ValueError("Unexpected corrupted target schema")
            return await original_reconcile_target(spec)

        controller._reconcile_target = faulty_reconcile  # type: ignore

        statuses = await controller.reconcile_all()
        status_map = {s.application_id: s for s in statuses}

        assert status_map["hotel-reservation"].state is ObservedTargetState.UNKNOWN
        assert status_map["hotel-reservation"].reason_code == "RECONCILIATION_EXCEPTION"
        assert status_map["social-network"].state is ObservedTargetState.READY


# ======================================================================
# Section 3: FastAPI Endpoints Contract & Resilience Tests
# ======================================================================

class TestFastAPIRuntimeEndpointsAdversarial:
    """Stress and edge-case verification for /runtime/readiness, /runtime/applications, and /runtime/runs."""

    @pytest.fixture
    def test_client(self) -> TestClient:
        app = create_app(reconcile_on_startup=False, start_background_loop=False)
        with TestClient(app) as client:
            yield client

    def test_readiness_when_controller_is_none(self) -> None:
        """When controller is uninitialized, readiness returns ready=False with CONTROLLER_UNINITIALIZED."""
        app = create_app(reconcile_on_startup=False, start_background_loop=False)

        with TestClient(app) as client:
            app.state.fleet_controller = None
            response = client.get("/runtime/readiness")
            assert response.status_code == 200
            data = response.json()
            assert data["ready"] is False
            assert data["fleet"] is False
            assert data["code"] == "CONTROLLER_UNINITIALIZED"
            assert data["targets"] == []

    def test_readiness_fleet_degraded_when_any_target_not_ready(self, test_client: TestClient) -> None:
        """If one target is READY and another is DEGRADED, readiness fleet flag must be False

        and code must be FLEET_DEGRADED.
        """
        controller = test_client.app.state.fleet_controller
        now = datetime.now(timezone.utc)
        controller._statuses["hotel-reservation"] = TargetStatus(
            application_id="hotel-reservation",
            cluster="kind-kind",
            namespace="test-hotel-reservation",
            state=ObservedTargetState.READY,
            reason_code=None,
            checked_at=now,
            telemetry_observed_at=now,
            workloads=(),
            endpoints=(),
        )
        controller._statuses["social-network"] = TargetStatus(
            application_id="social-network",
            cluster="kind-kind",
            namespace="test-social-network",
            state=ObservedTargetState.DEGRADED,
            reason_code="EXPERIMENT_ACTIVE",
            checked_at=now,
            telemetry_observed_at=now,
            workloads=(),
            endpoints=(),
        )

        response = test_client.get("/runtime/readiness")
        assert response.status_code == 200
        data = response.json()
        assert data["ready"] is True
        assert data["fleet"] is False
        assert data["code"] == "FLEET_DEGRADED"
        assert len(data["targets"]) == 2

    def test_readiness_reports_observation_down_when_targets_unobservable(self, test_client: TestClient) -> None:
        """When targets cannot be observed, readiness must not claim Kubernetes/observation are healthy."""
        controller = test_client.app.state.fleet_controller
        now = datetime.now(timezone.utc)
        controller._statuses["hotel-reservation"] = TargetStatus(
            application_id="hotel-reservation",
            cluster="kind-kind",
            namespace="test-hotel-reservation",
            state=ObservedTargetState.UNKNOWN,
            reason_code="OBSERVATION_FAILED",
            checked_at=now,
            telemetry_observed_at=None,
            workloads=(),
            endpoints=(),
        )

        data = test_client.get("/runtime/readiness").json()
        assert data["kubernetes"] is False
        assert data["observation"] is False
        assert data["fleet"] is False

    def test_readiness_fleet_ok_when_all_targets_ready(self, test_client: TestClient) -> None:
        """When all targets are READY, readiness fleet flag must be True and code OK."""
        controller = test_client.app.state.fleet_controller
        now = datetime.now(timezone.utc)
        for app_id, ns in [("hotel-reservation", "test-hotel-reservation"), ("social-network", "test-social-network")]:
            controller._statuses[app_id] = TargetStatus(
                application_id=app_id,
                cluster="kind-kind",
                namespace=ns,
                state=ObservedTargetState.READY,
                reason_code=None,
                checked_at=now,
                telemetry_observed_at=now,
                workloads=(),
                endpoints=(),
            )

        response = test_client.get("/runtime/readiness")
        assert response.status_code == 200
        data = response.json()
        assert data["ready"] is True
        assert data["fleet"] is True
        assert data["code"] == "OK"

    def test_applications_contract_and_security(self, test_client: TestClient) -> None:
        """GET /runtime/applications must return bounded schema and not leak secrets."""
        response = test_client.get("/runtime/applications")
        assert response.status_code == 200
        items = response.json()["items"]
        assert len(items) == 2

        for item in items:
            assert "application_id" in item
            assert "state" in item
            assert "checked_at" in item
            assert "endpoints" in item
            assert "workloads" in item

        # Security check: zero sensitive credentials leaked
        text = response.text.lower()
        for forbidden in ["password", "token", "secret", "private_key", "bearer"]:
            assert forbidden not in text

    def test_get_application_unknown_or_malicious_id(self, test_client: TestClient) -> None:
        """Path traversal or non-existent application_id returns 404 cleanly, never 500."""
        malicious_ids = [
            "unknown-app-xyz",
            "../../etc/passwd",
            "..%2F..%2Fetc%2Fpasswd",
            "hotel-reservation;rm -rf",
            "<script>alert(1)</script>",
        ]
        for target in malicious_ids:
            res = test_client.get(f"/runtime/applications/{target}")
            assert res.status_code == 404, f"Expected 404 for target '{target}', got {res.status_code}"

    def test_reconcile_application_unknown_target_returns_404(self, test_client: TestClient) -> None:
        """POST /runtime/applications/{id}/reconcile for non-existent target returns 404."""
        res = test_client.post("/runtime/applications/non-existent/reconcile")
        assert res.status_code == 404

    def test_runs_compat_full_lifecycle_and_validation(self, test_client: TestClient) -> None:
        """Test full scenario session legacy compat endpoints lifecycle and input validation."""
        # 1. Invalid payload: missing problem_id -> 422
        res_invalid = test_client.post("/runtime/runs", json={})
        assert res_invalid.status_code == 422

        # 2. Valid start run
        res_start = test_client.post("/runtime/runs", json={"problem_id": "hotel_reservation_service_error"})
        assert res_start.status_code == 201
        data = res_start.json()
        assert "run_id" in data
        assert data["status"] == "started"
        run_id = data["run_id"]

        # 3. Get existing run
        res_get = test_client.get(f"/runtime/runs/{run_id}")
        assert res_get.status_code == 200
        run_data = res_get.json()
        assert run_data["run_id"] == run_id
        assert run_data["problem_id"] == "hotel_reservation_service_error"
        assert run_data["state"] == "COMPLETED"

        # 4. Get non-existent run -> 404
        res_missing = test_client.get("/runtime/runs/non-existent-run-id")
        assert res_missing.status_code == 404

        # 5. Recover non-existent run -> 404
        assert test_client.post("/runtime/runs/non-existent-run-id/recover").status_code == 404

        # 6. Cancel non-existent run -> 404
        assert test_client.post("/runtime/runs/non-existent-run-id/cancel").status_code == 404

        # 7. Recover existing run
        res_rec = test_client.post(f"/runtime/runs/{run_id}/recover")
        assert res_rec.status_code == 200
        assert res_rec.json()["status"] == "recovered"
        assert test_client.get(f"/runtime/runs/{run_id}").json()["state"] == "RECOVERED"

        # 8. Cancel existing run
        res_can = test_client.post(f"/runtime/runs/{run_id}/cancel")
        assert res_can.status_code == 200
        assert res_can.json()["status"] == "cancelled"
        assert test_client.get(f"/runtime/runs/{run_id}").json()["state"] == "CANCELLED"

    def test_runs_concurrent_stress(self, test_client: TestClient) -> None:
        """Adversarial stress: create 50 runs rapidly, verify all IDs are unique and accessible."""
        run_ids = []
        for i in range(50):
            res = test_client.post("/runtime/runs", json={"problem_id": f"problem_{i}"})
            assert res.status_code == 201
            run_ids.append(res.json()["run_id"])

        # Ensure all run_ids are unique
        assert len(run_ids) == len(set(run_ids))

        # Ensure all can be retrieved
        for run_id in run_ids[:10]:
            res = test_client.get(f"/runtime/runs/{run_id}")
            assert res.status_code == 200

    def test_post_reconcile_endpoint_respects_active_lease(self, test_client: TestClient) -> None:
        """Adversarial test: client explicitly invokes POST /runtime/applications/{id}/reconcile

        on a target that currently holds an active experiment lease.
        The endpoint MUST NOT mutate the application, and MUST return DEGRADED with EXPERIMENT_ACTIVE.
        """
        controller = test_client.app.state.fleet_controller
        mock_adapter = MockApplicationAdapter()
        mock_adapter.set_observe_result("hotel-reservation", is_ready=False, telemetry_fresh=False)
        lease_reader = ControllableLeaseReader(default_active=False)
        lease_reader.set_active("test-hotel-reservation", True)

        controller.adapter = mock_adapter
        controller.lease_reader = lease_reader

        res = test_client.post("/runtime/applications/hotel-reservation/reconcile")
        assert res.status_code == 200
        data = res.json()
        assert data["application_id"] == "hotel-reservation"
        assert data["state"] == "DEGRADED"
        assert data["reason_code"] == "EXPERIMENT_ACTIVE"
        assert len(mock_adapter.reconcile_calls) == 0, "Mutate was executed despite active lease on reconcile API!"


# ======================================================================
# Section 4: Advanced Fleet Dynamics & Lease Reader Empirical Tests
# ======================================================================

class TestAdvancedFleetDynamicsAdversarial:
    """Stress testing mixed fleet states, lease reader implementations, and cross-isolation."""

    @pytest.mark.asyncio
    async def test_mixed_fleet_lease_gating_isolates_active_target_only(
        self, catalog: ApplicationCatalog
    ) -> None:
        """Mixed fleet scenario:

        - Hotel has ACTIVE lease and is unready.
        - Social has NO lease and is unready.
        Outcome:
        - Hotel MUST suspend repair (0 reconcile calls), state DEGRADED (EXPERIMENT_ACTIVE).
        - Social MUST execute repair (1 reconcile call), state READY.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result("hotel-reservation", is_ready=False, telemetry_fresh=False)
        adapter.set_reconcile_result("hotel-reservation", is_ready=True)

        adapter.set_observe_result("social-network", is_ready=False, telemetry_fresh=False)
        adapter.set_reconcile_result("social-network", is_ready=True)

        lease_reader = ControllableLeaseReader(default_active=False)
        lease_reader.set_active("test-hotel-reservation", True)
        lease_reader.set_active("test-social-network", False)

        controller = ApplicationFleetController(catalog, adapter, lease_reader=lease_reader)
        statuses = await controller.reconcile_all()
        status_map = {s.application_id: s for s in statuses}

        # Hotel verification
        hotel = status_map["hotel-reservation"]
        assert hotel.state is ObservedTargetState.DEGRADED
        assert hotel.reason_code == "EXPERIMENT_ACTIVE"
        assert "hotel-reservation" not in adapter.reconcile_calls

        # Social verification
        social = status_map["social-network"]
        assert social.state is ObservedTargetState.READY
        assert social.reason_code is None
        assert "social-network" in adapter.reconcile_calls

    @pytest.mark.asyncio
    async def test_disabled_target_isolation(self, catalog: ApplicationCatalog) -> None:
        """A target configured with enabled=False is immediately marked DEGRADED (DISABLED)

        and never calls observe() or reconcile(), while enabled target reconciles normally.
        """
        # Create a modified spec with social disabled
        app_hotel = catalog.get("hotel-reservation")
        app_social = catalog.get("social-network")
        disabled_social = app_social.model_copy(update={"enabled": False})

        class CustomCatalog:
            def list_applications(self):
                return [app_hotel, disabled_social]
            def get(self, app_id):
                return app_hotel if app_id == "hotel-reservation" else disabled_social

        adapter = MockApplicationAdapter()
        controller = ApplicationFleetController(CustomCatalog(), adapter)

        statuses = await controller.reconcile_all()
        status_map = {s.application_id: s for s in statuses}

        assert status_map["social-network"].state is ObservedTargetState.DEGRADED
        assert status_map["social-network"].reason_code == "DISABLED"
        assert "social-network" not in adapter.observe_calls
        assert "social-network" not in adapter.reconcile_calls

        assert status_map["hotel-reservation"].state is ObservedTargetState.READY
        assert "hotel-reservation" in adapter.observe_calls

    @pytest.mark.asyncio
    async def test_kubernetes_lease_reader_empirical_behavior(self) -> None:
        """Empirically test KubernetesLeaseReader's response parsing with mock kubectl."""
        from k8s_incident_agent.aiopslab_runtime.fleet_controller import KubernetesLeaseReader

        class MockKubectl:
            def __init__(self, response: str = "", raises: Exception | None = None) -> None:
                self.response = response
                self.raises = raises
                self.commands_executed: list[str] = []

            def exec_command(self, cmd: str) -> str:
                self.commands_executed.append(cmd)
                if self.raises:
                    raise self.raises
                return self.response

        # Scenario 1: Active lease returns JSON payload
        active_json = '{"apiVersion":"coordination.k8s.io/v1","kind":"Lease","metadata":{"name":"aiopslab-experiment-lease"}}'
        mock_k8s_active = MockKubectl(response=active_json)
        reader = KubernetesLeaseReader(kubectl=mock_k8s_active)
        assert await reader.is_lease_active("test-ns") is True
        assert "kubectl get lease aiopslab-experiment-lease -n test-ns -o json" in mock_k8s_active.commands_executed[0]

        # Scenario 2: NotFound error output
        not_found = 'Error from server (NotFound): leases.coordination.k8s.io "aiopslab-experiment-lease" not found'
        mock_k8s_nf = MockKubectl(response=not_found)
        reader_nf = KubernetesLeaseReader(kubectl=mock_k8s_nf)
        assert await reader_nf.is_lease_active("test-ns") is False

        # Scenario 3: Dial/Connection error output
        conn_error = 'error: dial tcp 127.0.0.1:6443: connect: connection refused'
        mock_k8s_err = MockKubectl(response=conn_error)
        reader_err = KubernetesLeaseReader(kubectl=mock_k8s_err)
        assert await reader_err.is_lease_active("test-ns") is False

        # Scenario 4: Command raises Python Exception
        mock_k8s_exc = MockKubectl(raises=RuntimeError("Subprocess failed"))
        reader_exc = KubernetesLeaseReader(kubectl=mock_k8s_exc)
        assert await reader_exc.is_lease_active("test-ns") is False

    @pytest.mark.asyncio
    async def test_cascading_failure_isolation_over_repeated_reconciles(
        self, catalog: ApplicationCatalog
    ) -> None:
        """Stress: 10 repeated reconcile cycles where Target A continuously throws fatal exceptions,

        verifying Target B stays healthy and neither memory leaks nor state corruption occurs.
        """
        adapter = MockApplicationAdapter()
        adapter.set_observe_result(
            "hotel-reservation",
            exception=RuntimeError("Persistent PodCrashLoopBackOff"),
        )
        adapter.set_observe_result("social-network", is_ready=True)

        controller = ApplicationFleetController(catalog, adapter)

        for cycle in range(10):
            statuses = await controller.reconcile_all()
            status_map = {s.application_id: s for s in statuses}
            assert status_map["hotel-reservation"].state in (ObservedTargetState.UNKNOWN, ObservedTargetState.DEGRADED)
            assert status_map["social-network"].state is ObservedTargetState.READY

        assert len(adapter.observe_calls) == 20  # 10 cycles * 2 targets
        assert adapter.reconcile_calls == []

