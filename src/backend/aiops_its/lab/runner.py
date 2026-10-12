"""Start configured lab scenarios through the normal alert ingestion path."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
import uuid

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.alerts.service import AlertService
from aiops_its.its.topology import Topology, load_configured_topology
from aiops_its.lab.catalog import LabCatalog
from aiops_its.lab.domain import LabScenario
from aiops_its.lab.application_catalog import (
    ApplicationCatalog,
    load_configured_application_catalog,
)
from aiops_its.lab.drivers import driver_for
from aiops_its.lab.models import DEFAULT_DEMO_HOLD_SECONDS, LabRun
from aiops_its.lab.readiness import resolve_iot_target
from aiops_its.lab.repository import LabRunRepository
from aiops_its.lab.runtime_contracts import LabRuntimeDriver
from aiops_its.lab.log_streamer import LokiLogStreamer
from aiops_its.lab.providers import FixtureLabProvider, TelemetryLabProvider
from aiops_its.platform_kernel.config import settings
from aiops_its.rca.log_profiles import default_log_profiles_path

# The IoT driver observes/correlates through this fixed telemetry source id
# (see lab/observations.py, lab/readiness.py); it is not looked up through
# the Cloud ApplicationCatalog's TelemetrySourceCatalog at all.
IOT_TELEMETRY_SOURCE = "its-devices"

# target_ref kinds resolve_iot_target() can actually resolve to a concrete
# simulator-backed topology node; "collector" is a site-wide fault with no
# single node to pin, so it is never passed to resolve_iot_target().
_IOT_RESOLVABLE_TARGET_KINDS = frozenset({"device", "cabinet", "uplink"})


class LabProviderConfigurationError(ValueError):
    """The runner registry cannot execute every supported scenario mode."""


class LabTargetUnavailableError(ValueError):
    """An IoT scenario's ``target_ref`` could not be resolved against current inventory."""


def default_lab_suites_path() -> Path:
    configured = settings.LAB_SUITES_PATH
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    return Path(__file__).resolve().parents[4] / "config" / "lab" / "suites"


def load_configured_lab_catalog() -> LabCatalog:
    return LabCatalog.from_directory(default_lab_suites_path(), default_log_profiles_path())


@dataclass(frozen=True)
class LabRunReceipt:
    run_id: str
    accepted: int
    execution_mode: str
    message: str


class LabRunner:
    def __init__(
        self,
        providers: dict[str, Any] | None = None,
        log_streamer: LokiLogStreamer | None = None,
        application_catalog: ApplicationCatalog | None = None,
        topology_provider: Callable[[], Topology] | None = None,
    ) -> None:
        if providers is None:
            providers = {
                "fixture": FixtureLabProvider(),
                "telemetry": TelemetryLabProvider(),
            }
        required_modes = {"fixture", "telemetry"}
        missing_modes = required_modes - set(providers)
        if missing_modes:
            raise LabProviderConfigurationError(
                "lab provider registry must include fixture and telemetry adapters; "
                f"missing: {', '.join(sorted(missing_modes))}"
            )
        invalid_modes = sorted(
            mode
            for mode in required_modes
            if not callable(getattr(providers[mode], "build_alertmanager_payload", None))
        )
        if invalid_modes:
            raise LabProviderConfigurationError(
                "lab provider adapters must expose callable build_alertmanager_payload; "
                f"invalid: {', '.join(invalid_modes)}"
            )
        self.providers = dict(providers)
        self.log_streamer = log_streamer or LokiLogStreamer()
        self.application_catalog = application_catalog or load_configured_application_catalog()
        self.topology_provider = topology_provider or load_configured_topology

    async def start(
        self,
        session: AsyncSession | AsyncDatabase,
        scenario: LabScenario,
        environment: str | None = None,
        manual_investigation: bool = False,
        idempotency_key: str | None = None,
        hold_for_demo: bool = False,
        demo_hold_seconds: int | None = None,
    ) -> LabRunReceipt:
        benchmark_run_id = str(uuid.uuid4())
        selected_environment = environment or scenario.public_metadata.environment
        resolved_demo_hold_seconds = (
            demo_hold_seconds if demo_hold_seconds is not None else DEFAULT_DEMO_HOLD_SECONDS
        )

        if scenario.execution_mode == "telemetry" and scenario.domain == "iot":
            return await self._start_iot(
                session,
                scenario,
                selected_environment,
                manual_investigation=manual_investigation,
                idempotency_key=idempotency_key,
                hold_for_demo=hold_for_demo,
                demo_hold_seconds=resolved_demo_hold_seconds,
            )

        if scenario.execution_mode == "telemetry":
            if scenario.application_id is None:
                raise LabProviderConfigurationError(
                    f"telemetry scenario {scenario.scenario_id!r} requires application_id"
                )
            application = self.application_catalog.get(scenario.application_id)
            run = LabRun.create(
                suite_id=scenario.suite_id,
                scenario_id=scenario.scenario_id,
                application_id=application.application_id,
                problem_id=scenario.public_metadata.problem_id,
                namespace=application.namespace,
                telemetry_source=application.telemetry_source,
                environment=selected_environment,
                execution_mode="telemetry",
                baseline_timeout_seconds=scenario.baseline_timeout_seconds,
                alert_timeout_seconds=scenario.alert_timeout_seconds,
                recovery_timeout_seconds=scenario.recovery_timeout_seconds,
                manual_investigation=manual_investigation,
                expected_alert_names=list(scenario.expected_alert_names),
                idempotency_key=idempotency_key,
                hold_for_demo=hold_for_demo,
                demo_hold_seconds=resolved_demo_hold_seconds,
            )
            created = await LabRunRepository(session).create_or_get(run)
            return LabRunReceipt(
                run_id=created.id,
                accepted=1,
                execution_mode="telemetry",
                message=f"Lab scenario {scenario.scenario_id!r} was queued for real telemetry execution.",
            )

        # Stream scenario logs to Loki and local log sink in real-time
        stream_receipt = await self.log_streamer.stream_scenario_logs(
            scenario,
            selected_environment,
            benchmark_run_id,
        )

        provider = self.providers[scenario.execution_mode]
        payload = provider.build_alertmanager_payload(
            scenario,
            benchmark_run_id,
            selected_environment,
        )
        result = await AlertService(session).ingest_alertmanager_payload(payload)
        return LabRunReceipt(
            run_id=benchmark_run_id,
            accepted=result.accepted,
            execution_mode=scenario.execution_mode,
            message=(
                f"Lab scenario {scenario.scenario_id!r} was accepted for RCA analysis. "
                f"Streamed {stream_receipt.streamed_count} log entries to Loki."
            ),
        )

    async def _start_iot(
        self,
        session: AsyncSession | AsyncDatabase,
        scenario: LabScenario,
        environment: str,
        *,
        manual_investigation: bool,
        idempotency_key: str | None,
        hold_for_demo: bool,
        demo_hold_seconds: int,
    ) -> LabRunReceipt:
        """Queue an IoT-domain scenario against the real ITS field simulator.

        Re-resolves ``target_ref`` against the *current* topology on every
        call -- the catalog's ``node_id`` is only a preference, never a
        promise -- and rejects a scenario whose target has since been
        removed or moved rather than silently queuing a run with no target.
        """

        target_ref = scenario.target_ref
        target_kind = target_ref.kind if target_ref is not None else None
        target_id: str | None = None
        if target_ref is not None and target_ref.kind in _IOT_RESOLVABLE_TARGET_KINDS:
            topology = self.topology_provider()
            target_id = resolve_iot_target(scenario, topology)
            if target_id is None:
                raise LabTargetUnavailableError(
                    f"iot scenario {scenario.scenario_id!r} target_ref did not resolve to any "
                    "simulator-backed topology node in the current inventory"
                )

        run = LabRun.create(
            suite_id=scenario.suite_id,
            scenario_id=scenario.scenario_id,
            problem_id=scenario.public_metadata.problem_id,
            telemetry_source=IOT_TELEMETRY_SOURCE,
            environment=environment,
            execution_mode="telemetry",
            domain="iot",
            runtime_kind="its_simulator",
            target_kind=target_kind,
            target_id=target_id,
            expected_alert_names=list(scenario.expected_alert_names),
            baseline_timeout_seconds=scenario.baseline_timeout_seconds,
            alert_timeout_seconds=scenario.alert_timeout_seconds,
            recovery_timeout_seconds=scenario.recovery_timeout_seconds,
            manual_investigation=manual_investigation,
            idempotency_key=idempotency_key,
            hold_for_demo=hold_for_demo,
            demo_hold_seconds=demo_hold_seconds,
        )
        created = await LabRunRepository(session).create_or_get(run)
        return LabRunReceipt(
            run_id=created.id,
            accepted=1,
            execution_mode="telemetry",
            message=f"Lab scenario {scenario.scenario_id!r} was queued for ITS simulator execution.",
        )


def build_lab_driver_registry() -> dict[str, LabRuntimeDriver]:
    """Wire the fixed Cloud/IoT runtime drivers the demo worker path drives runs through.

    Resolved exclusively through ``lab.drivers.driver_for`` -- the single
    closed registry that can ever hand out a Cloud/IoT runtime URL -- so this
    function can never be the place a new unvetted runtime gets introduced.
    """

    return {
        "aiopslab": driver_for("aiopslab"),
        "its_simulator": driver_for("its_simulator"),
    }


def build_configured_lab_worker(
    session_factory: Any = None,
    *,
    db: AsyncDatabase | None = None,
) -> "LabRunWorker":
    """Construct the production ``LabRunWorker``, wired for the Task-5 demo-driver path.

    ``driver_registry`` is always given here (never ``runtime=``), so every
    deployed worker built through this factory drives both Cloud and IoT runs
    through ``LabRuntimeDriver`` -- the legacy ``runtime=`` path stays
    reachable only for tests that construct ``LabRunWorker`` directly.
    """

    from aiops_its.lab.worker import LabRunWorker
    from aiops_its.platform_kernel.mongo import get_mongo_database

    if db is None and isinstance(session_factory, AsyncDatabase):
        db = session_factory
    if db is None and session_factory is None:
        db = get_mongo_database()

    return LabRunWorker(
        session_factory=session_factory if db is None else None,
        driver_registry=build_lab_driver_registry(),
        catalog=load_configured_lab_catalog(),
        db=db,
    )
