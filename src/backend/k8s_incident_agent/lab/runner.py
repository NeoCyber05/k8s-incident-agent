"""Start configured lab scenarios through the normal alert ingestion path."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import uuid

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.alerts.service import AlertService
from k8s_incident_agent.lab.catalog import LabCatalog
from k8s_incident_agent.lab.domain import LabScenario
from k8s_incident_agent.lab.application_catalog import (
    ApplicationCatalog,
    load_configured_application_catalog,
)
from k8s_incident_agent.lab.drivers import driver_for
from k8s_incident_agent.lab.models import DEFAULT_DEMO_HOLD_SECONDS, LabRun
from k8s_incident_agent.lab.repository import LabRunRepository
from k8s_incident_agent.lab.runtime_contracts import LabRuntimeDriver
from k8s_incident_agent.lab.log_streamer import LokiLogStreamer
from k8s_incident_agent.lab.providers import FixtureLabProvider, TelemetryLabProvider
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.rca.log_profiles import default_log_profiles_path


class LabProviderConfigurationError(ValueError):
    """The runner registry cannot execute every supported scenario mode."""


class LabTargetUnavailableError(ValueError):
    """A scenario's target could not be resolved against the current catalog."""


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


def build_lab_driver_registry() -> dict[str, LabRuntimeDriver]:
    """Wire the fixed Cloud runtime driver the demo worker path drives runs through."""

    return {
        "aiopslab": driver_for("aiopslab"),
    }


def build_configured_lab_worker(
    session_factory: Any = None,
    *,
    db: AsyncDatabase | None = None,
) -> "LabRunWorker":
    """Construct the production ``LabRunWorker``, wired for the Cloud demo-driver path."""

    from k8s_incident_agent.lab.worker import LabRunWorker
    from k8s_incident_agent.platform_kernel.mongo import get_mongo_database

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
